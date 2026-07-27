"""ЭТАП 2 — проверка распознавания.

Запуск (сначала выполни stage1_record.py, чтобы появился test.wav):
    python scratch/stage2_transcribe.py
    python scratch/stage2_transcribe.py base     # сравнить другую модель

Первый запуск скачает модель с HuggingFace (~250 МБ для small) — это займёт
несколько минут. Дальше берётся из кэша ~/.cache/huggingface, интернет не нужен.

Что проверяем:
    1. Распознанный текст похож на то, что ты говорил.
    2. RTF заметно меньше 1.0 — значит модель быстрее реального времени.
    3. Сравни модели: `small` против `base` — разница в качестве и скорости
       на русском обычно очень наглядная.
"""

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import soundfile as sf

from voice_catcher.config import Settings
from voice_catcher.recorder import normalize_peak
from voice_catcher.transcriber import create_backend

WAV_PATH = Path(__file__).parent / "test.wav"


def run(backend, audio, sample_rate, label: str) -> None:
    """Прогнать один вариант аудио и напечатать результат."""
    import numpy as np

    peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
    result = backend.transcribe(audio, sample_rate)

    print(f"\n--- {label} (пик {peak:.3f}) ---")
    print(f'  "{result.text or "(пусто — VAD не нашёл речи)"}"')
    print(f"  {result.stt_ms} мс, RTF {result.rtf:.2f}, символов {len(result.text)}")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    if not WAV_PATH.exists():
        print(f"Нет файла {WAV_PATH}. Сначала запусти scratch/stage1_record.py")
        return

    settings = Settings()
    if len(sys.argv) > 1:
        settings.model_size = sys.argv[1]

    # soundfile вернёт float64, а Whisper ждёт float32 — приводим явно.
    audio, sample_rate = sf.read(WAV_PATH, dtype="float32")
    if audio.ndim > 1:
        audio = audio[:, 0]  # берём первый канал, если файл вдруг стерео

    print(f"Файл:      {WAV_PATH.name}")
    print(f"Аудио:     {len(audio) / sample_rate:.2f} сек @ {sample_rate} Гц")
    print(f"Модель:    {settings.model_size} / {settings.device} / {settings.compute_type}")
    print()

    backend = create_backend(settings)
    backend.load()

    print("=" * 64)

    # Сравниваем два прогона одного и того же аудио: без затравки и с ней.
    # Затравка (initial_prompt) смещает вероятности токенов в сторону нужной
    # лексики и лечит термины латиницей внутри русской речи.
    prompt = settings.initial_prompt

    settings.initial_prompt = ""
    run(backend, audio, sample_rate, "без затравки")

    if prompt:
        settings.initial_prompt = prompt
        run(backend, audio, sample_rate, "с затравкой")
        print(f"\nЗатравка: «{prompt}»")

    # Заодно показываем, что громкость на результат не влияет:
    # Whisper нормализует лог-мел-спектрограмму по максимуму, и постоянное
    # усиление в логарифмической шкале превращается в смещение, которое
    # эта нормализация съедает.
    boosted, gain = normalize_peak(audio, settings.target_peak)
    if gain > 1.0:
        run(backend, boosted, sample_rate, f"с затравкой + усиление x{gain:.1f}")

    print("\n" + "=" * 64)
    print("RTF меньше 1.0 = модель быстрее реального времени.")


if __name__ == "__main__":
    main()
