"""Сравнение моделей и параметров на ТВОЕЙ записи и ТВОЁМ железе.

Запуск:
    python scratch/benchmark.py                     # только small (уже скачана)
    python scratch/benchmark.py small medium        # добавить medium (~1.5 ГБ)
    python scratch/benchmark.py small turbo         # large-v3-turbo (~1.6 ГБ)

Смысл: не гадать «medium наверное точнее», а измерить. Универсально лучшей
модели нет — есть компромисс между качеством и задержкой, и где он проходит
для тебя, зависит от твоего голоса, микрофона и терпения.

Размеры загрузки (один раз, потом из кэша ~/.cache/huggingface):
    small   ~0.5 ГБ   уже скачана
    medium  ~1.5 ГБ
    turbo   ~1.6 ГБ   large-v3 с укороченным декодером
    large-v3 ~3 ГБ    на CPU для диктовки слишком медленно
"""

from __future__ import annotations

import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import soundfile as sf

from voice_catcher.config import Settings
from voice_catcher.transcriber.local_whisper import LocalWhisperBackend

WAV_PATH = Path(__file__).parent / "test.wav"

# Что перебираем. beam_size=1 — жадный поиск, 5 — лучевой:
# декодер держит 5 гипотез и выбирает лучшую по суммарной вероятности.
# Точнее, но во столько же раз больше работы декодеру.
BEAM_SIZES = (1, 5)


def main() -> None:
    # Глушим болтовню faster-whisper, чтобы таблица не тонула в логах.
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger("faster_whisper").setLevel(logging.ERROR)

    if not WAV_PATH.exists():
        print(f"Нет файла {WAV_PATH}. Сначала запусти scratch/stage1_record.py")
        return

    models = sys.argv[1:] or ["small"]

    audio, sample_rate = sf.read(WAV_PATH, dtype="float32")
    if audio.ndim > 1:
        audio = audio[:, 0]
    audio_sec = len(audio) / sample_rate

    print(f"Запись: {WAV_PATH.name}, {audio_sec:.2f} сек")
    print(f"Модели: {', '.join(models)}")
    print(f"Затравка: {'да' if Settings().initial_prompt else 'нет'}")

    rows = []

    for model_name in models:
        settings = Settings()
        settings.model_size = model_name

        print(f"\n{'=' * 70}")
        print(f"Загружаю {model_name}... (первый раз — скачивание, это долго)")

        backend = LocalWhisperBackend(settings)
        t0 = time.perf_counter()
        try:
            backend.load()
        except Exception as exc:
            print(f"  не удалось загрузить: {exc}")
            continue
        load_sec = time.perf_counter() - t0
        print(f"Загружено за {load_sec:.1f} сек")

        for beam in BEAM_SIZES:
            settings.beam_size = beam
            result = backend.transcribe(audio, sample_rate)
            rows.append((model_name, beam, result.stt_ms, result.rtf, result.text))
            print(f"\n  beam={beam}  {result.stt_ms} мс  RTF {result.rtf:.2f}")
            print(f'  "{result.text}"')

        # Освобождаем память перед следующей моделью: medium и turbo
        # вместе в оперативке держать незачем.
        backend.unload()

    print(f"\n{'=' * 70}")
    print(f"{'модель':<16}{'beam':>5}{'мс':>8}{'RTF':>7}   текст")
    print("-" * 70)
    for model_name, beam, stt_ms, rtf, text in rows:
        preview = text[:44] + "…" if len(text) > 45 else text
        print(f"{model_name:<16}{beam:>5}{stt_ms:>8}{rtf:>7.2f}   {preview}")

    print("\nRTF — во сколько раз обработка медленнее реального времени.")
    print("Для диктовки комфортно, пока «мс» не превышает примерно 3000.")


if __name__ == "__main__":
    main()
