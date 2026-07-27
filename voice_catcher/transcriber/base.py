"""Интерфейс движка распознавания.

ТЕОРИЯ. `TranscriptionBackend` — абстрактный базовый класс (ABC). Сам он
не делает ничего полезного, он фиксирует КОНТРАКТ: «любой движок обязан уметь
load() и transcribe()». Это называется программированием на уровне интерфейса.

Зачем это в проекте из одного движка? Затем, что завтра ты захочешь добавить
облачный Groq и сравнить скорость. С интерфейсом это новый файл cloud_groq.py
и одна строчка в create_backend(). Без интерфейса — правки в контроллере,
в UI и в статистике.

Второй бонус: для тестов можно написать FakeBackend, который мгновенно
возвращает заранее заданный текст, и проверять контроллер без микрофона и модели.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

import numpy as np


@dataclass
class TranscriptionResult:
    """Результат одного распознавания — текст плюс метрики для статистики."""

    text: str
    language: str
    audio_sec: float      # длительность исходного аудио
    stt_ms: int           # сколько миллисекунд работала модель
    model: str            # какая модель использовалась (для сравнения в статистике)
    backend: str          # какой бэкенд

    @property
    def rtf(self) -> float:
        """Real-Time Factor = время работы / длительность аудио.

        Стандартная метрика в распознавании речи. RTF = 0.2 значит
        «обработали в 5 раз быстрее реального времени». Чем меньше, тем лучше.
        RTF > 1.0 означает, что модель не успевает за речью.
        """
        if self.audio_sec <= 0:
            return 0.0
        return (self.stt_ms / 1000.0) / self.audio_sec


class TranscriptionBackend(ABC):
    """Базовый класс для любого движка распознавания."""

    #: Короткое имя бэкенда, попадает в статистику
    name: str = "abstract"

    @abstractmethod
    def load(self) -> None:
        """Подготовить движок к работе (загрузить модель, проверить ключ API).

        Вызывается один раз при старте приложения, а не на каждую фразу:
        загрузка модели занимает секунды, и делать это каждый раз — абсурд.
        """

    @abstractmethod
    def transcribe(self, audio: np.ndarray, sample_rate: int) -> TranscriptionResult:
        """Превратить массив сэмплов float32 в текст."""

    def unload(self) -> None:
        """Освободить ресурсы. По умолчанию ничего не делает."""

    @property
    def is_loaded(self) -> bool:
        return True


def create_backend(settings) -> TranscriptionBackend:
    """Фабрика: по строке из конфига вернуть нужную реализацию.

    Это единственное место во всём проекте, которое знает про конкретные классы
    бэкендов. Такая функция называется фабрикой — она прячет выбор реализации.
    """
    from .local_whisper import LocalWhisperBackend

    backends = {
        "local_whisper": LocalWhisperBackend,
        # сюда позже встанет: "cloud_groq": CloudGroqBackend,
    }

    cls = backends.get(settings.backend)
    if cls is None:
        raise ValueError(
            f"Неизвестный backend {settings.backend!r}. "
            f"Доступны: {', '.join(backends)}"
        )
    return cls(settings)
