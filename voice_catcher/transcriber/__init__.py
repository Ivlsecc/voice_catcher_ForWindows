"""Слой распознавания речи.

Здесь живёт интерфейс `TranscriptionBackend` и его реализации.
Остальное приложение работает только с интерфейсом и не знает,
что внутри — локальный Whisper, облачный API или заглушка для тестов.
"""

from .base import TranscriptionBackend, TranscriptionResult, create_backend

__all__ = ["TranscriptionBackend", "TranscriptionResult", "create_backend"]
