"""ЭТАП 4 — рабочий транскрибатор без графического интерфейса.

Запуск:
    python run_console.py

Как пользоваться: не закрывая это окно, переключись в Блокнот (или куда угодно),
зажми ПРАВЫЙ CTRL, скажи фразу, отпусти. Текст вставится сам, а сюда придут тайминги.
Выход — Ctrl+C в этом окне.

На этом этапе приложение уже полностью функционально. Всё, что дальше
(статистика в окне, трей, оверлей) — это обвязка вокруг того же ядра.
"""

from __future__ import annotations

import logging
import threading

from voice_catcher.config import Settings
from voice_catcher.controller import Controller, State
from voice_catcher.stats import StatsStore
from voice_catcher.transcriber import TranscriptionResult

# Событие, на котором засыпает главный поток. Вся работа идёт в фоновых потоках:
# хук клавиатуры, аудио, распознавание. Главному потоку остаётся только ждать.
# Именно поэтому здесь нет `while True: pass` — это жгло бы ядро процессора впустую.
_stop_event = threading.Event()


def on_state_changed(state: State) -> None:
    labels = {
        State.LOADING: "загружаю модель...",
        State.IDLE: "готов — зажми правый Ctrl",
        State.RECORDING: "● ЗАПИСЬ",
        State.TRANSCRIBING: "... распознаю",
        State.ERROR: "ОШИБКА",
    }
    print(f"[{labels.get(state, state.value)}]")


def on_result(result: TranscriptionResult, insert_ms: int, total_ms: int) -> None:
    print(f'  Текст: "{result.text}"')
    print(
        f"  Аудио {result.audio_sec:.1f} с | "
        f"модель {result.stt_ms} мс | "
        f"вставка {insert_ms} мс | "
        f"итого {total_ms} мс | "
        f"RTF {result.rtf:.2f}"
    )


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    settings = Settings.load()
    stats = StatsStore()
    controller = Controller(settings, stats=stats)

    controller.on_state_changed = on_state_changed
    controller.on_result = on_result
    controller.on_error = lambda msg: print(f"  !! {msg}")
    controller.on_notice = lambda msg: print(f"  ~ {msg}")

    print("=" * 60)
    print("Voice Catcher — консольный режим")
    print(f"Горячая клавиша: {settings.hotkey} (держать)")
    print(f"Модель:          {settings.model_size} / {settings.device} / {settings.compute_type}")
    print("Выход:           Ctrl+C")
    print("=" * 60)

    controller.start()

    try:
        # Ждём в цикле с таймаутом, а не просто _stop_event.wait().
        # На Windows ожидание без таймаута уходит в системный вызов, из которого
        # Ctrl+C не всегда вытаскивает главный поток — приложение пришлось бы
        # закрывать через диспетчер задач. Пробуждение раз в 200 мс возвращает
        # управление интерпретатору, и KeyboardInterrupt успевает сработать.
        while not _stop_event.wait(0.2):
            pass
    except KeyboardInterrupt:
        print("\nЗавершаю...")
    finally:
        controller.shutdown()

        # Небольшая сводка на прощание — приятно видеть, что накопилось.
        today = stats.today()
        if today.count:
            print(
                f"\nСегодня: {today.count} диктовок, "
                f"{today.audio_minutes:.1f} мин аудио, "
                f"{today.words} слов, средний RTF {today.avg_rtf:.2f}"
            )


if __name__ == "__main__":
    main()
