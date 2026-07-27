"""Тесты конечного автомата — без микрофона, модели и вставки текста.

Запуск (из активированного venv):
    pip install pytest
    pytest -v

ТЕОРИЯ. Тестировать имеет смысл то, что можно проверить детерминированно.
Аудио с микрофона и SendInput в чужое окно юнит-тестами не покрываются:
результат зависит от железа и от того, какое окно сейчас активно.

А вот логика переходов между состояниями — чистая, и её стоит проверить.
Именно в ней прячутся ошибки, которые в ручном тестировании ловятся раз в неделю:
«зажал клавишу во время распознавания», «отпустил через 100 мс», «клавиша залипла».

Заглушки (их называют fake или stub) подставляются в контроллер через
конструктор — ради этого он и принимает recorder/backend/injector.
"""

from __future__ import annotations

import time

import numpy as np
import pytest

from voice_catcher.config import Settings
from voice_catcher.controller import Controller, State
from voice_catcher.transcriber.base import TranscriptionResult


class FakeRecorder:
    """Вместо микрофона выдаёт заранее заданный кусок «аудио»."""

    def __init__(self, audio_seconds: float = 3.0, sample_rate: int = 16_000) -> None:
        self._audio = np.zeros(int(audio_seconds * sample_rate), dtype=np.float32)
        self._sample_rate = sample_rate
        self.is_recording = False
        self.level = 0.0
        self.overflow_count = 0
        self.start_calls = 0
        self.fail_on_start = False

    def start(self) -> None:
        if self.fail_on_start:
            raise RuntimeError("микрофон занят")
        self.start_calls += 1
        self.is_recording = True

    def stop(self) -> np.ndarray:
        self.is_recording = False
        return self._audio

    def duration_of(self, audio: np.ndarray) -> float:
        return len(audio) / float(self._sample_rate)


class FakeBackend:
    """Вместо Whisper мгновенно возвращает заданный текст."""

    name = "fake"

    def __init__(self, text: str = "тестовая фраза") -> None:
        self.text = text
        self.load_calls = 0
        self.transcribe_calls = 0
        self.raise_on_transcribe = False

    def load(self) -> None:
        self.load_calls += 1

    def unload(self) -> None:
        pass

    def transcribe(self, audio: np.ndarray, sample_rate: int) -> TranscriptionResult:
        self.transcribe_calls += 1
        if self.raise_on_transcribe:
            raise RuntimeError("модель упала")
        return TranscriptionResult(
            text=self.text,
            language="ru",
            audio_sec=len(audio) / sample_rate,
            stt_ms=42,
            model="fake",
            backend=self.name,
        )


class FakeInjector:
    """Вместо SendInput просто запоминает, что «вставили»."""

    def __init__(self) -> None:
        self.inserted: list[str] = []

    def insert(self, text: str) -> int:
        self.inserted.append(text)
        return 7


def make_controller(**kwargs):
    """Собрать контроллер с заглушками. Общая часть всех тестов."""
    settings = Settings()
    recorder = kwargs.pop("recorder", None) or FakeRecorder()
    backend = kwargs.pop("backend", None) or FakeBackend()
    injector = kwargs.pop("injector", None) or FakeInjector()
    controller = Controller(
        settings, stats=None, recorder=recorder, backend=backend, injector=injector
    )
    return controller, recorder, backend, injector


def wait_until_idle(controller: Controller, timeout: float = 3.0) -> None:
    """Дождаться, пока рабочий поток закончит.

    Обработка идёт в отдельном потоке, поэтому сразу после _on_hotkey_release
    состояние ещё TRANSCRIBING. Опрос в цикле — простой и надёжный способ
    синхронизации в тестах.
    """
    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        if controller.state is State.IDLE:
            return
        time.sleep(0.01)
    pytest.fail(f"Контроллер застрял в состоянии {controller.state}")


# ----------------------------------------------------------------------


def test_happy_path():
    """Обычный сценарий: зажал, отпустил, текст вставлен."""
    controller, recorder, backend, injector = make_controller()
    controller._set_state(State.IDLE)  # пропускаем LOADING, модель у нас фейковая

    controller._on_hotkey_press()
    assert controller.state is State.RECORDING
    assert recorder.start_calls == 1

    controller._on_hotkey_release()
    wait_until_idle(controller)

    assert backend.transcribe_calls == 1
    assert injector.inserted == ["тестовая фраза"]


def test_too_short_recording_skips_model():
    """Короткое касание клавиши не должно будить модель.

    Это экономит секунду и не даёт Whisper нагаллюцинировать на шуме.
    """
    recorder = FakeRecorder(audio_seconds=0.1)  # меньше min_duration_sec = 0.35
    controller, _, backend, injector = make_controller(recorder=recorder)
    controller._set_state(State.IDLE)

    controller._on_hotkey_press()
    controller._on_hotkey_release()

    assert controller.state is State.IDLE
    assert backend.transcribe_calls == 0
    assert injector.inserted == []


def test_autorepeat_does_not_restart_recording():
    """Повторный press без release игнорируется.

    Windows шлёт on_press многократно, пока клавиша зажата. Защита живёт
    в hotkey.py, но и контроллер не должен ломаться, если press придёт дважды.
    """
    controller, recorder, _, _ = make_controller()
    controller._set_state(State.IDLE)

    controller._on_hotkey_press()
    controller._on_hotkey_press()

    assert recorder.start_calls == 1
    assert controller.state is State.RECORDING


def test_press_while_transcribing_is_ignored():
    """Зажали клавишу, пока распознаётся предыдущая фраза — новую запись не начинаем."""
    controller, recorder, _, _ = make_controller()
    controller._set_state(State.TRANSCRIBING)

    notices: list[str] = []
    controller.on_notice = notices.append

    controller._on_hotkey_press()

    assert recorder.start_calls == 0
    assert controller.state is State.TRANSCRIBING
    assert notices  # пользователю сказали, почему ничего не произошло


def test_microphone_failure_goes_to_error():
    """Недоступный микрофон переводит автомат в ERROR, а не роняет приложение."""
    recorder = FakeRecorder()
    recorder.fail_on_start = True
    controller, _, _, _ = make_controller(recorder=recorder)
    controller._set_state(State.IDLE)

    errors: list[str] = []
    controller.on_error = errors.append

    controller._on_hotkey_press()

    assert controller.state is State.ERROR
    assert len(errors) == 1


def test_transcription_failure_returns_to_idle():
    """Упавшая модель не должна оставить автомат в подвешенном состоянии.

    Иначе следующее нажатие клавиши уже ничего не сделает, и приложение
    придётся перезапускать.
    """
    backend = FakeBackend()
    backend.raise_on_transcribe = True
    controller, _, _, injector = make_controller(backend=backend)
    controller._set_state(State.IDLE)

    errors: list[str] = []
    controller.on_error = errors.append

    controller._on_hotkey_press()
    controller._on_hotkey_release()
    wait_until_idle(controller)

    assert errors
    assert injector.inserted == []


def test_empty_transcription_is_not_inserted():
    """VAD вырезал всю тишину, текста нет — вставлять нечего."""
    controller, _, _, injector = make_controller(backend=FakeBackend(text=""))
    controller._set_state(State.IDLE)

    controller._on_hotkey_press()
    controller._on_hotkey_release()
    wait_until_idle(controller)

    assert injector.inserted == []
