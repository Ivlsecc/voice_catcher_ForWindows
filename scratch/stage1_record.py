"""ЭТАП 1 — проверка захвата звука.

Запуск:
    python scratch/stage1_record.py

Что делает: показывает список микрофонов, пишет 5 секунд, сохраняет в
scratch/test.wav и печатает статистику.

Что проверяем:
    1. Файл scratch/test.wav открывается проигрывателем и там слышен твой голос.
    2. Длительность файла ~5 секунд, а не 0.03 секунды.
       Если 0.03 — значит в recorder._callback потерялся .copy().
    3. overflow = 0. Если больше нуля, увеличь block_size в config.py до 1024.
"""

import sys
import time
from pathlib import Path

# Добавляем корень проекта в путь импорта, чтобы работал `from voice_catcher import ...`
# при запуске скрипта напрямую. В настоящем приложении это не нужно.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
import soundfile as sf

from voice_catcher.config import Settings
from voice_catcher.recorder import Recorder, list_input_devices

OUT_PATH = Path(__file__).parent / "test.wav"

# Фраза для проверки: в ней есть числа, латиница и слова, на которых
# маленькие модели обычно спотыкаются. Удобно сравнивать модели между собой.
SUGGESTED_PHRASE = (
    "Проверка связи раз два три. "
    "Я пишу транскрибатор на Python для Windows, "
    "модель Whisper работает локально."
)


def main() -> None:
    duration = float(sys.argv[1]) if len(sys.argv) > 1 else 8.0

    print("Доступные устройства записи:")
    for index, name, channels in list_input_devices():
        print(f"  [{index}] {name}  (каналов: {channels})")
    print("  (None = системное по умолчанию)\n")

    settings = Settings()
    recorder = Recorder(settings)

    print("Скажи это (или что угодно своё):")
    print(f"  «{SUGGESTED_PHRASE}»\n")

    # Обратный отсчёт: без него запись стартует раньше, чем успеваешь вдохнуть.
    for i in range(3, 0, -1):
        print(f"\r  старт через {i}...", end="", flush=True)
        time.sleep(1)
    print(f"\r  ГОВОРИ ({duration:.0f} секунд)          ")

    recorder.start()

    # Пока идёт запись, рисуем в консоли уровень громкости.
    # Это заодно проверяет, что level обновляется из аудио-потока.
    start = time.perf_counter()
    while time.perf_counter() - start < duration:
        bars = int(recorder.level * 40)
        print(f"\r  [{'#' * bars}{'.' * (40 - bars)}] {recorder.level:.2f}", end="")
        time.sleep(0.05)
    print()

    audio = recorder.stop()

    recorded = recorder.duration_of(audio)
    peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
    rms = float(np.sqrt(np.mean(audio ** 2))) if len(audio) else 0.0

    print(f"\nСэмплов записано:  {len(audio)}")
    print(f"Длительность:      {recorded:.2f} сек   (ожидалось ~{duration:.0f})")
    print(f"Пик с микрофона:   {recorder.last_raw_peak:.4f}  ← вот это и есть уровень железа")
    print(f"Программное усил.: x{recorder.last_gain:.1f}")
    print(f"Пик после усил.:   {peak:.3f}          (0.0 = тишина, 1.0 = клиппинг)")
    print(f"Средний уровень:   {rms:.4f}")
    print(f"Потеряно блоков:   {recorder.overflow_count}")

    if recorded < duration * 0.8:
        print("\n!! Записалось сильно меньше ожидаемого.")
        print("   Скорее всего в Recorder._callback пропал .copy() — см. комментарий в коде.")

    raw = recorder.last_raw_peak
    if raw < 0.01:
        print("\n!! Тишина. Проверь, что выбран правильный микрофон и он не выключен в Windows.")
    elif raw > 0.99:
        print("\n!! Клиппинг: сигнал упёрся в потолок и обрезался.")
        print("   Убавь усиление микрофона в настройках звука Windows.")
    elif raw < 0.15:
        print(f"\n!! Микрофон отдаёт очень тихо (пик {raw:.3f}, запас x{1/raw:.0f}).")
        print("   Программное усиление это компенсирует, но не вернёт потерянную")
        print("   детализацию: при пике 0.05 из 16 бит реально работают ~11.")
        print("   Подними уровень в настройках Windows — команда:  mmsys.cpl")

    sf.write(OUT_PATH, audio, settings.sample_rate)
    print(f"\nСохранено: {OUT_PATH}")
    print("Открой файл в проигрывателе и убедись, что голос слышен и не хрипит.")


if __name__ == "__main__":
    main()
