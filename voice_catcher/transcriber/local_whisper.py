"""Локальный Whisper через faster-whisper (CTranslate2).

ТЕОРИЯ. Whisper — seq2seq трансформер от OpenAI, обученный на 680 000 часов аудио.
Внутри три шага:
  1. аудио превращается в лог-мел-спектрограмму — «картинку» 80x3000, где по
     горизонтали время, по вертикали частота, яркость — энергия;
  2. энкодер сжимает её в последовательность векторов-смыслов;
  3. декодер авторегрессивно генерирует токены текста: предсказал токен,
     дописал ко входу, предсказал следующий.

Из-за третьего шага время работы зависит не только от длины аудио,
но и от длины полученного текста.

Практические следствия, заложенные в код ниже:

* Whisper всегда обрабатывает окно ровно 30 секунд, короткое аудио дополняется
  тишиной. Поэтому 2-секундная фраза считается почти столько же, сколько
  25-секундная — оптимизировать длину коротких фраз бессмысленно.

* На тишине и шуме Whisper галлюцинирует: выдаёт «Продолжение следует...»,
  «Субтитры сделал DimaTorzok» и прочий мусор из обучающих данных YouTube.
  Лечится VAD — маленькая нейросеть Silero размечает, где есть речь,
  и вырезает тишину ДО подачи в Whisper.

* faster-whisper это тот же Whisper, переписанный на CTranslate2 (C++).
  Примерно в 4 раза быстрее оригинала и ест меньше памяти. Важно, что
  вычисления идут в C++ и на это время ОСВОБОЖДАЕТСЯ GIL — поэтому
  интерфейс на Python не замирает, пока модель считает.
"""

from __future__ import annotations

import logging
import os
import time

import numpy as np

from ..postprocess import apply_replacements, tidy
from .base import TranscriptionBackend, TranscriptionResult

log = logging.getLogger(__name__)


class LocalWhisperBackend(TranscriptionBackend):
    """Распознавание на локальной модели Whisper, без интернета."""

    name = "local_whisper"

    def __init__(self, settings) -> None:
        self._settings = settings
        self._model = None  # тип WhisperModel, но импорт откладываем

    @property
    def is_loaded(self) -> bool:
        return self._model is not None

    # ------------------------------------------------------------------

    def load(self) -> None:
        """Загрузить модель в память.

        Первый запуск скачает веса с HuggingFace в ~/.cache/huggingface
        (для small это ~250 МБ). Дальше берётся из кэша, интернет не нужен.
        """
        if self._model is not None:
            return

        # Импорт внутри метода, а не наверху файла: faster_whisper тянет
        # тяжёлые зависимости и грузится ~1 секунду. Незачем платить за это,
        # если пользователь переключился на облачный бэкенд.
        from faster_whisper import WhisperModel

        s = self._settings

        # cpu_threads = 0 у нас означает «все логические процессоры».
        # Если передать 0 напрямую, CTranslate2 считает по ФИЗИЧЕСКИМ ядрам
        # и игнорирует гиперпоточность. Замер на Ryzen 5 7640HS (6 ядер / 12 потоков):
        #   small   2169 → 1794 мс  (-17%)
        #   medium  6159 → 5019 мс  (-18%)
        #   turbo   7534 → 5350 мс  (-29%)
        # Матричные операции в int8 упираются в исполнительные устройства,
        # и второй поток на ядро успевает заполнять простои.
        threads = s.cpu_threads or (os.cpu_count() or 4)

        log.info(
            "Загружаю модель %s (%s / %s, потоков %d)...",
            s.model_size, s.device, s.compute_type, threads,
        )
        t0 = time.perf_counter()

        self._model = WhisperModel(
            s.model_size,
            device=s.device,
            # int8 — квантизация: веса пересчитаны из float32 (4 байта на число)
            # в int8 (1 байт). Модель в 4 раза меньше, целочисленная арифметика
            # быстрее, точность падает на доли процента. Для CPU почти всегда
            # правильный выбор.
            compute_type=s.compute_type,
            cpu_threads=threads,
        )

        log.info("Модель загружена за %.1f сек", time.perf_counter() - t0)
        self._warmup()

    def _warmup(self) -> None:
        """Прогнать через модель полсекунды тишины.

        Первый вызов transcribe() всегда медленнее остальных: аллоцируются
        буферы, прогреваются кэши процессора, подгружается VAD-модель.
        Лучше заплатить эту цену на старте приложения, чем на первой фразе
        пользователя, когда он уже ждёт результат.
        """
        try:
            silence = np.zeros(self._settings.sample_rate // 2, dtype=np.float32)
            segments, _ = self._model.transcribe(
                silence,
                language=self._settings.language,
                beam_size=1,
                vad_filter=False,  # на тишине VAD вернул бы пусто, прогрева не вышло бы
            )
            list(segments)  # segments — генератор, без list() работа не выполнится
            log.info("Прогрев модели завершён")
        except Exception as exc:
            log.warning("Прогрев не удался (не критично): %s", exc)

    def unload(self) -> None:
        self._model = None

    # ------------------------------------------------------------------

    def transcribe(self, audio: np.ndarray, sample_rate: int) -> TranscriptionResult:
        if self._model is None:
            self.load()

        s = self._settings
        audio_sec = len(audio) / float(sample_rate)

        # perf_counter, а не time.time(): это монотонные часы высокого разрешения.
        # time.time() может прыгнуть назад при синхронизации системного времени,
        # и тогда замер даст отрицательное число.
        t0 = time.perf_counter()

        segments, info = self._model.transcribe(
            audio,
            language=s.language,          # фиксированный язык экономит проход детекции
            beam_size=s.beam_size,        # 1 = жадный поиск: берём самый вероятный токен
            vad_filter=s.vad_filter,      # вырезать тишину — лечит галлюцинации
            # Затравка попадает в контекст декодера как «уже сказанный» текст.
            # Токены из неё становятся вероятнее, и модель охотнее пишет
            # «Python», а не «питом». В сам результат затравка не попадает.
            initial_prompt=s.initial_prompt or None,
            vad_parameters={
                # Паузу короче 300 мс не считаем границей фразы,
                # иначе Whisper порежет речь на обрывки посреди слова.
                "min_silence_duration_ms": 300,
                # Подушка вокруг речи: без неё VAD срезает тихие согласные
                # в конце слова, и модель угадывает окончание неправильно.
                "speech_pad_ms": s.vad_speech_pad_ms,
            },
            # Отключаем таймкоды по словам — нам они не нужны, а считаются небыстро.
            word_timestamps=False,
            # Whisper склонен повторять одну фразу по кругу, если застрял.
            # Этот порог обрывает такие циклы.
            condition_on_previous_text=False,
        )

        # transcribe() возвращает ГЕНЕРАТОР сегментов — сама работа начинается
        # только при итерации. Без этой строки замер времени показал бы 0 мс.
        text = " ".join(segment.text.strip() for segment in segments).strip()

        # Постобработка: чиним термины, которые модель стабильно слышит неверно.
        # Входит в замер времени, потому что пользователь ждёт итоговый текст,
        # а не промежуточный. Стоит доли миллисекунды.
        text = tidy(apply_replacements(text, s.replacements))

        stt_ms = int((time.perf_counter() - t0) * 1000)

        return TranscriptionResult(
            text=text,
            language=getattr(info, "language", s.language),
            audio_sec=audio_sec,
            stt_ms=stt_ms,
            model=s.model_size,
            backend=self.name,
        )
