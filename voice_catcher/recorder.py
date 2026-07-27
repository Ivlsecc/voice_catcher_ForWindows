"""Захват звука с микрофона.

Модуль отвечает ровно за одно: превратить то, что говорят в микрофон,
в numpy-массив float32 с частотой 16 кГц. Про Whisper, клавиши и UI он не знает.

ТЕОРИЯ. Звук с микрофона мы не «читаем» в цикле — это была бы гонка с драйвером.
PortAudio работает по callback-модели: он сам вызывает нашу функцию каждые
`block_size` сэмплов и передаёт свежий кусок данных.

Callback выполняется в АУДИО-ПОТОКЕ РЕАЛЬНОГО ВРЕМЕНИ. Внутри нельзя делать
ничего медленного: ни print(), ни записи в файл, ни обращений к UI. Если callback
не успеет вернуться до прихода следующего блока, драйвер этот блок выбросит —
в записи будет щелчок (это называется input overflow).

Поэтому наш callback делает ровно два дешёвых действия:
  1. складывает копию блока в список
  2. считает RMS для индикатора громкости
"""

from __future__ import annotations

import math
import threading

import numpy as np
import sounddevice as sd

from .config import Settings


def normalize_peak(
    audio: np.ndarray, target_peak: float = 0.7, max_gain: float = 20.0
) -> tuple[np.ndarray, float]:
    """Поднять громкость записи до целевого пика. Возвращает (аудио, применённое усиление).

    ТЕОРИЯ. Whisper обучен на аудио нормальной громкости, и его лог-мел-спектрограмма
    чувствительна к уровню сигнала. Запись с пиком 0.05 распознаётся заметно хуже,
    чем та же запись с пиком 0.7.

    ЧЕГО ЭТО НЕ ДЕЛАЕТ. Умножение на число поднимает сигнал И шум одинаково —
    отношение сигнал/шум не меняется ни на децибел. Хуже того: если драйвер отдал
    16-битный звук с пиком 0.05, реально использовано около 1600 уровней из 32768,
    то есть примерно 11 бит вместо 16. Программное усиление растянет эти 11 бит,
    но потерянную детализацию не вернёт.

    Вывод: нормализация — это компенсация, а не решение. Правильно поднять уровень
    в настройках микрофона Windows, и только то, что осталось, добирать здесь.

    max_gain ограничивает усиление, чтобы запись тишины не превратилась
    в оглушительный шип.
    """
    if len(audio) == 0:
        return audio, 1.0

    peak = float(np.max(np.abs(audio)))
    if peak < 1e-4:
        # Практически тишина: усиливать нечего, кроме шума.
        return audio, 1.0

    gain = min(target_peak / peak, max_gain)
    if gain <= 1.0:
        # Уже достаточно громко (или слишком) — не трогаем.
        return audio, 1.0

    return (audio * gain).astype(np.float32), gain


def list_input_devices() -> list[tuple[int, str, int]]:
    """Вернуть доступные устройства записи: (индекс, название, число каналов).

    Пригодится, чтобы выбрать конкретный микрофон, если системный по умолчанию
    оказался не тем (например, веб-камерой вместо гарнитуры).
    """
    devices = []
    for index, info in enumerate(sd.query_devices()):
        if info["max_input_channels"] > 0:
            devices.append((index, info["name"], info["max_input_channels"]))
    return devices


class Recorder:
    """Накапливает звук с микрофона между start() и stop()."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._stream: sd.InputStream | None = None

        # Список кусков аудио. list.append атомарен относительно GIL,
        # но stop() читает список целиком, поэтому подстрахуемся блокировкой.
        self._chunks: list[np.ndarray] = []
        self._lock = threading.Lock()

        # Текущий уровень громкости 0.0..1.0 — читается из UI-потока.
        # Присваивание float атомарно, отдельная блокировка не нужна.
        self._level: float = 0.0

        # Счётчик пропущенных блоков. Если после записи он > 0 — система не успевала,
        # стоит увеличить block_size.
        self.overflow_count: int = 0

        # Диагностика: во сколько раз последняя запись была усилена.
        self.last_gain: float = 1.0
        self.last_raw_peak: float = 0.0

        self._error: str | None = None

    # ------------------------------------------------------------------
    # Свойства для чтения снаружи
    # ------------------------------------------------------------------

    @property
    def is_recording(self) -> bool:
        return self._stream is not None

    @property
    def level(self) -> float:
        """Громкость 0.0..1.0 для индикатора в оверлее."""
        return self._level

    @property
    def error(self) -> str | None:
        """Текст ошибки, если поток аудио развалился по ходу записи."""
        return self._error

    # ------------------------------------------------------------------
    # Callback — вызывается PortAudio из аудио-потока
    # ------------------------------------------------------------------

    def _callback(self, indata: np.ndarray, frames: int, time_info, status) -> None:
        if status:
            # status — битовая маска предупреждений PortAudio.
            # input_overflow означает «не успели забрать данные, блок потерян».
            if status.input_overflow:
                self.overflow_count += 1

        # ВАЖНО: .copy() обязателен!
        # PortAudio переиспользует один и тот же участок памяти для всех блоков.
        # Без копии в списке окажется N ссылок на один буфер, и после остановки
        # записи вся «минутная» запись превратится в 32 миллисекунды шума.
        # Это самая частая ошибка в таком коде.
        with self._lock:
            self._chunks.append(indata.copy())

        # RMS = root mean square, средний квадратичный уровень.
        # Обычное среднее не годится: у звуковой волны оно около нуля,
        # потому что положительные и отрицательные полуволны компенсируются.
        # Возведение в квадрат убирает знак.
        rms = float(np.sqrt(np.mean(indata.astype(np.float32) ** 2)))
        self._level = self._rms_to_level(rms)

    @staticmethod
    def _rms_to_level(rms: float) -> float:
        """Перевести RMS в 0..1 для полоски индикатора.

        Слух логарифмический: разница между 0.001 и 0.01 воспринимается так же,
        как между 0.01 и 0.1. Если рисовать полоску прямо по RMS, она будет
        лежать на нуле и дёргаться только на самых громких звуках.
        Поэтому переводим в децибелы и растягиваем диапазон -60..0 дБ на 0..1.
        """
        if rms <= 1e-8:
            return 0.0
        db = 20.0 * math.log10(rms)
        level = (db + 60.0) / 60.0
        return max(0.0, min(1.0, level))

    # ------------------------------------------------------------------
    # Управление записью
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Открыть поток и начать накапливать звук."""
        if self._stream is not None:
            return  # уже пишем, повторный вызов игнорируем

        with self._lock:
            self._chunks.clear()
        self._level = 0.0
        self.overflow_count = 0
        self._error = None

        try:
            self._stream = sd.InputStream(
                samplerate=self._settings.sample_rate,
                blocksize=self._settings.block_size,
                device=self._settings.input_device,
                channels=1,          # моно: для распознавания стерео бесполезно
                dtype="float32",     # Whisper хочет float32 в диапазоне -1..+1
                callback=self._callback,
            )
            self._stream.start()
        except Exception as exc:  # микрофон занят, отключён, нет прав
            self._stream = None
            self._error = str(exc)
            raise

    def stop(self) -> np.ndarray:
        """Остановить запись и вернуть всё накопленное одним массивом.

        Возвращает одномерный float32 массив. Если записать ничего не успели —
        пустой массив (нулевой длины), это валидный результат, не ошибка.
        """
        if self._stream is None:
            return np.zeros(0, dtype=np.float32)

        try:
            self._stream.stop()
            self._stream.close()
        finally:
            self._stream = None
            self._level = 0.0

        with self._lock:
            chunks = self._chunks
            self._chunks = []

        if not chunks:
            return np.zeros(0, dtype=np.float32)

        # Каждый блок имеет форму (frames, 1) — второе измерение это каналы.
        # concatenate склеивает по времени, ravel() убирает лишнюю размерность.
        audio = np.concatenate(chunks, axis=0).ravel().astype(np.float32, copy=False)

        self.last_raw_peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
        self.last_gain = 1.0

        if self._settings.auto_gain:
            audio, self.last_gain = normalize_peak(audio, self._settings.target_peak)

        return audio

    def duration_of(self, audio: np.ndarray) -> float:
        """Длительность массива в секундах."""
        return len(audio) / float(self._settings.sample_rate)
