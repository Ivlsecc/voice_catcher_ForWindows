"""Дирижёр: конечный автомат, связывающий все остальные модули.

ТЕОРИЯ. Состояний ровно четыре:

    IDLE ──зажали клавишу──▶ RECORDING ──отпустили──▶ TRANSCRIBING ──▶ IDLE
                                  │                          │
                                  └──── ошибка ──────────────┴──▶ ERROR ──▶ IDLE

Почему это оформлено явным Enum, а не тремя флагами (is_recording, is_busy,
is_ready): три булевых флага дают восемь комбинаций, из которых осмысленны
четыре. Рано или поздно код окажется в комбинации «пишу и одновременно
распознаю», и отладка займёт вечер. Явный автомат делает невалидное
состояние непредставимым.

ПРО ПОТОКИ. Здесь сходятся три разных потока, и это главная сложность модуля:

    поток хука клавиатуры  → _on_hotkey_press / _on_hotkey_release
    поток PortAudio        → пишет в recorder (нас не трогает напрямую)
    рабочий поток          → _process_audio, крутит Whisper 1-3 секунды

Смена состояния защищена замком. Тяжёлая работа вынесена в рабочий поток,
чтобы не задерживать хук клавиатуры (иначе тормозил бы ввод во всей системе).

ПРО GIL. Может показаться, что рабочий поток в Python бесполезен: GIL не даёт
двум потокам выполнять байткод одновременно. Но faster-whisper — это C++
(CTranslate2), и он ОСВОБОЖДАЕТ GIL на время вычислений. Пока модель считает,
остальные потоки Python работают свободно, и интерфейс не замирает.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from enum import Enum

import numpy as np

from .config import Settings
from .hotkey import PushToTalkHotkey
from .injector import TextInjector
from .recorder import Recorder
from .stats import StatsStore
from .transcriber import TranscriptionResult, create_backend

log = logging.getLogger(__name__)


class State(Enum):
    IDLE = "idle"
    LOADING = "loading"          # модель ещё грузится, диктовать рано
    RECORDING = "recording"
    TRANSCRIBING = "transcribing"
    ERROR = "error"


def _noop(*_args, **_kwargs) -> None:
    """Заглушка для необязательных колбэков."""


class Controller:
    """Собирает recorder + transcriber + injector + stats в рабочий цикл."""

    def __init__(
        self,
        settings: Settings,
        stats: StatsStore | None = None,
        *,
        recorder=None,
        backend=None,
        injector=None,
    ) -> None:
        """Зависимости можно передать снаружи, а можно дать создать по умолчанию.

        Это называется dependency injection. В обычной работе аргументы
        recorder/backend/injector не передаются — контроллер собирает всё сам.
        Но в тестах на их место подставляются заглушки, и автомат состояний
        можно проверить без микрофона, без модели и без вставки текста
        в реальные окна. Смотри tests/test_controller.py.
        """
        self.settings = settings

        self.recorder = recorder if recorder is not None else Recorder(settings)
        self.backend = backend if backend is not None else create_backend(settings)
        self.injector = injector if injector is not None else TextInjector(settings)
        self.stats = stats

        self._hotkey = PushToTalkHotkey(
            settings.hotkey,
            on_press=self._on_hotkey_press,
            on_release=self._on_hotkey_release,
        )

        self._state = State.IDLE
        self._state_lock = threading.RLock()

        # Момент отпускания клавиши — точка отсчёта для total_ms,
        # то есть для времени, которое пользователь реально ощущает как задержку.
        self._release_time: float = 0.0
        self._max_duration_timer: threading.Timer | None = None

        # --- Колбэки для UI. По умолчанию ничего не делают. ---
        # Вызываются из РАЗНЫХ потоков. Слой Qt подменяет их на emit сигналов,
        # и тогда Qt сам переносит вызов в главный поток.
        self.on_state_changed: Callable[[State], None] = _noop
        self.on_result: Callable[[TranscriptionResult, int, int], None] = _noop
        self.on_error: Callable[[str], None] = _noop
        self.on_notice: Callable[[str], None] = _noop

    # ------------------------------------------------------------------
    # Состояние
    # ------------------------------------------------------------------

    @property
    def state(self) -> State:
        with self._state_lock:
            return self._state

    def _set_state(self, new_state: State) -> None:
        with self._state_lock:
            if self._state is new_state:
                return
            log.debug("Состояние: %s → %s", self._state.value, new_state.value)
            self._state = new_state
        # Колбэк вызываем ВНЕ замка: иначе обработчик, который захочет
        # прочитать state, встанет в самоблокировку.
        self.on_state_changed(new_state)

    # ------------------------------------------------------------------
    # Жизненный цикл
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Загрузить модель в фоне и включить горячую клавишу."""
        self._set_state(State.LOADING)
        threading.Thread(target=self._load_backend, name="model-loader", daemon=True).start()
        self._hotkey.start()

    def _load_backend(self) -> None:
        try:
            self.backend.load()
            self._set_state(State.IDLE)
            self.on_notice("Готов к работе")
        except Exception as exc:
            log.exception("Не удалось загрузить модель")
            self._set_state(State.ERROR)
            self.on_error(f"Не удалось загрузить модель: {exc}")

    def shutdown(self) -> None:
        self._hotkey.stop()
        self._cancel_max_duration_timer()
        if self.recorder.is_recording:
            self.recorder.stop()
        self.backend.unload()
        if self.stats is not None:
            self.stats.close()

    # ------------------------------------------------------------------
    # Обработчики горячей клавиши (поток хука — быть быстрыми!)
    # ------------------------------------------------------------------

    def _on_hotkey_press(self) -> None:
        state = self.state

        if state is State.LOADING:
            self.on_notice("Модель ещё загружается, подожди")
            return
        if state is not State.IDLE and state is not State.ERROR:
            # Зажали клавишу, пока распознаётся предыдущая фраза.
            # Сознательно игнорируем: очередь диктовок усложнила бы автомат,
            # а пользы почти нет — текст всё равно вставится не туда.
            self.on_notice("Занят предыдущей фразой")
            return

        try:
            self.recorder.start()
        except Exception as exc:
            self._set_state(State.ERROR)
            self.on_error(f"Микрофон недоступен: {exc}")
            return

        self._set_state(State.RECORDING)
        self._start_max_duration_timer()

    def _on_hotkey_release(self) -> None:
        if self.state is not State.RECORDING:
            return
        self._release_time = time.perf_counter()
        self._cancel_max_duration_timer()
        self._finish_recording()

    # ------------------------------------------------------------------
    # Предохранитель от залипшей клавиши
    # ------------------------------------------------------------------

    def _start_max_duration_timer(self) -> None:
        self._cancel_max_duration_timer()
        timer = threading.Timer(self.settings.max_duration_sec, self._on_max_duration)
        timer.daemon = True
        timer.start()
        self._max_duration_timer = timer

    def _cancel_max_duration_timer(self) -> None:
        if self._max_duration_timer is not None:
            self._max_duration_timer.cancel()
            self._max_duration_timer = None

    def _on_max_duration(self) -> None:
        """Клавишу держат дольше max_duration_sec — вероятно, она залипла."""
        if self.state is not State.RECORDING:
            return
        log.warning("Достигнут лимит длительности записи")
        self.on_notice("Достигнут лимит длительности, останавливаю запись")
        self._release_time = time.perf_counter()
        self._finish_recording()

    # ------------------------------------------------------------------
    # Обработка записи
    # ------------------------------------------------------------------

    def _finish_recording(self) -> None:
        audio = self.recorder.stop()
        duration = self.recorder.duration_of(audio)

        if self.recorder.overflow_count:
            log.warning("Потеряно аудио-блоков: %d", self.recorder.overflow_count)

        if duration < self.settings.min_duration_sec:
            # Случайное касание клавиши, а не речь. Модель не зовём —
            # это сэкономит секунду и не даст Whisper нагаллюцинировать на шуме.
            self._set_state(State.IDLE)
            self.on_notice(f"Слишком коротко ({duration:.2f} с), пропускаю")
            return

        self._set_state(State.TRANSCRIBING)

        # Тяжёлая работа уходит в отдельный поток. Вернуться из этой функции
        # надо немедленно: мы всё ещё внутри обработчика хука клавиатуры.
        threading.Thread(
            target=self._process_audio,
            args=(audio, duration),
            name="transcribe-worker",
            daemon=True,
        ).start()

    def _process_audio(self, audio: np.ndarray, duration: float) -> None:
        """Рабочий поток: распознать, вставить, записать метрики."""
        try:
            result = self.backend.transcribe(audio, self.settings.sample_rate)

            if not result.text:
                self._set_state(State.IDLE)
                self.on_notice("Речь не распознана")
                self._record_stats(duration, 0, 0, 0, "", ok=False)
                return

            insert_ms = self.injector.insert(result.text)
            total_ms = int((time.perf_counter() - self._release_time) * 1000)

            self._record_stats(
                duration, result.stt_ms, insert_ms, total_ms, result.text, ok=True
            )

            self._set_state(State.IDLE)
            self.on_result(result, insert_ms, total_ms)

        except Exception as exc:
            log.exception("Ошибка при обработке аудио")
            self._record_stats(duration, 0, 0, 0, "", ok=False)
            self._set_state(State.ERROR)
            self.on_error(str(exc))
            # Из ERROR возвращаемся в IDLE сами, чтобы следующее нажатие сработало.
            self._set_state(State.IDLE)

    def _record_stats(
        self,
        duration: float,
        stt_ms: int,
        insert_ms: int,
        total_ms: int,
        text: str,
        *,
        ok: bool,
    ) -> None:
        if self.stats is None:
            return
        try:
            self.stats.record(
                audio_sec=duration,
                stt_ms=stt_ms,
                insert_ms=insert_ms,
                total_ms=total_ms,
                text=text,
                model=self.settings.model_size,
                backend=self.settings.backend,
                ok=ok,
            )
        except Exception:
            # Упавшая статистика не должна ломать основную работу.
            log.exception("Не удалось записать статистику")
