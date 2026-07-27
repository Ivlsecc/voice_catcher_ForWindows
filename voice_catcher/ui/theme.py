"""Палитра и стили интерфейса.

Ориентир — тёмный режим системных приложений macOS: графитовый фон,
карточки чуть светлее фона, границы почти незаметные, много воздуха,
крупные цифры и мелкие серые подписи. Ровно один акцентный цвет.

Ключевое отличие графита от «просто тёмно-серого»: цвета не нейтральные,
а слегка холодные (в синеву). Чистый серый #2C2C2C рядом с белым текстом
выглядит грязным, поэтому у Apple во всех уровнях есть синий подмес.

Почему палитра вынесена в отдельный модуль: цвет карточки встречается
в четырёх местах, и когда он захардкожен в каждом, поменять тему невозможно.
"""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication

# На macOS системный шрифт — SF Pro. Ближайший по духу на Windows
# (геометричный гротеск с высоким x-height) — Segoe UI Variable.
# Перечисляем с запасными вариантами: нет первого — Qt возьмёт следующий.
FONT_STACK = '"Segoe UI Variable Display", "Segoe UI", system-ui, sans-serif'

# Графит. Уровни идут от тёмного к светлому: фон окна → карточка → граница.
GRAPHITE = {
    "page": "#1C1C1E",        # фон окна
    "card": "#262629",        # карточка: светлее фона, но едва — разделяет контраст, а не рамка
    "card_alt": "#2E2E31",    # подсветка строки под курсором
    "border": "#3A3A3D",      # граница на грани различимости, как hairline в macOS
    "text": "#F2F2F7",        # не чистый белый: он режет глаз на тёмном
    "muted": "#8E8E93",       # системный secondaryLabel из macOS
    "accent": "#0A84FF",      # системный синий тёмного режима
    "selection": "#0A84FF33", # акцент с прозрачностью 20%
}

LIGHT = {
    "page": "#F5F5F7",
    "card": "#FFFFFF",
    "card_alt": "#F0F0F2",
    "border": "#E3E3E6",
    "text": "#1D1D1F",
    "muted": "#86868B",
    "accent": "#0071E3",
    "selection": "#0071E31A",
}

_forced: str | None = None


def set_theme(name: str) -> None:
    """Задать тему: 'dark', 'light' или 'auto'."""
    global _forced
    _forced = None if name == "auto" else name


def is_dark() -> bool:
    if _forced is not None:
        return _forced == "dark"
    # auto: смотрим на яркость фона из палитры Qt. Способ грубый,
    # но не требует лезть в реестр Windows и работает на всех платформах.
    app = QApplication.instance()
    if app is None:
        return True
    return app.palette().color(QPalette.ColorRole.Window).lightness() < 128


def colors() -> dict[str, str]:
    return GRAPHITE if is_dark() else LIGHT


def apply_dark_titlebar(widget) -> None:
    """Перекрасить заголовок окна Windows в тёмный.

    Без этого графитовое окно получает белую системную шапку и выглядит
    сломанным. Qt такого не умеет — нужно дёрнуть DWM напрямую.

    Атрибут DWMWA_USE_IMMERSIVE_DARK_MODE в ранних сборках Windows 10 имел
    номер 19, начиная с 20H1 — 20. Пробуем оба: лишний вызов безвреден,
    неизвестный атрибут DWM просто вернёт ошибку.
    """
    if sys.platform != "win32" or not is_dark():
        return
    try:
        hwnd = int(widget.winId())
        value = ctypes.c_int(1)
        for attribute in (20, 19):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)
            )
    except Exception:
        # Косметика. Не работает — окно просто останется со светлой шапкой.
        pass


def stylesheet() -> str:
    """QSS для окна статистики.

    QSS — подмножество CSS для виджетов Qt: свойств меньше (нет flexbox,
    нет transition), но цвета, отступы, границы и скругления работают.
    Расположение элементов задаётся layout-ами в коде.
    """
    c = colors()
    return f"""
    QWidget#page {{
        background: {c["page"]};
        font-family: {FONT_STACK};
        color: {c["text"]};
    }}

    /* Карточка отделяется от фона контрастом, а не тенью:
       в оформлении Apple теней почти нет. */
    QFrame#card {{
        background: {c["card"]};
        border: 1px solid {c["border"]};
        border-radius: 12px;
    }}

    QLabel#sectionTitle {{
        color: {c["muted"]};
        font-size: 11px;
        font-weight: 600;
    }}

    QLabel#cardLabel {{
        color: {c["muted"]};
        font-size: 11px;
        font-weight: 500;
    }}

    /* Вес 600, а не 700: жирнее выглядит тяжеловесно при таком кегле. */
    QLabel#cardValue {{
        color: {c["text"]};
        font-size: 30px;
        font-weight: 600;
    }}

    QLabel#cardUnit {{
        color: {c["muted"]};
        font-size: 13px;
        font-weight: 500;
    }}

    QLabel#emptyState {{
        color: {c["muted"]};
        font-size: 13px;
    }}

    /* Таблица без сетки: строки разделяет только тонкая линия снизу.
       Полноценная сетка превращает её в Excel. */
    QTableWidget {{
        background: transparent;
        border: none;
        gridline-color: transparent;
        font-size: 13px;
        color: {c["text"]};
        selection-background-color: {c["selection"]};
    }}
    QTableWidget::item {{
        padding: 9px 12px;
        border: none;
        border-bottom: 1px solid {c["border"]};
    }}
    QTableWidget::item:selected {{
        background: {c["selection"]};
        color: {c["text"]};
    }}
    QHeaderView {{
        background: transparent;
        border: none;
    }}
    QHeaderView::section {{
        background: transparent;
        border: none;
        border-bottom: 1px solid {c["border"]};
        padding: 6px 12px;
        color: {c["muted"]};
        font-size: 11px;
        font-weight: 600;
    }}

    QScrollBar:vertical {{
        background: transparent;
        width: 10px;
        margin: 4px 2px 4px 0;
    }}
    QScrollBar::handle:vertical {{
        background: {c["border"]};
        border-radius: 4px;
        min-height: 30px;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}

    /* Второстепенное действие — акцентный текст, а не объёмная кнопка. */
    QPushButton#linkButton {{
        background: transparent;
        border: none;
        color: {c["accent"]};
        font-size: 13px;
        font-weight: 500;
        padding: 6px 10px;
    }}
    QPushButton#linkButton:hover {{
        color: {c["text"]};
    }}
    """
