"""Поиск файлов ресурсов — одинаково в исходниках и в собранном .exe.

ТЕОРИЯ. Пока проект запускается как `python main.py`, файлы лежат рядом
с кодом, и путь до них строится от __file__. После сборки PyInstaller
всё иначе: содержимое распаковывается во временную папку, путь к которой
лежит в sys._MEIPASS, а __file__ указывает внутрь архива и никуда не ведёт.

Атрибут sys._MEIPASS существует только в собранном приложении — по его
наличию и определяют, что программа «заморожена». Отсюда getattr
с запасным значением вместо прямого обращения.
"""

from __future__ import annotations

import sys
from pathlib import Path

# В обычном запуске корень проекта — папка на уровень выше пакета.
_SOURCE_ROOT = Path(__file__).resolve().parent.parent


def resource_path(relative: str) -> Path:
    """Абсолютный путь к файлу ресурсов.

    >>> resource_path("assets/icon.ico")
    """
    base = getattr(sys, "_MEIPASS", None)
    root = Path(base) if base else _SOURCE_ROOT
    return root / relative


def app_icon_path() -> Path:
    return resource_path("assets/icon.ico")
