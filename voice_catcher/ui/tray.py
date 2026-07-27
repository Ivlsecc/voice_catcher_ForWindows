"""Иконка в системном трее.

Иконки не лежат файлами, а рисуются кодом в QPixmap. Для проекта это удобно:
нет бинарных ассетов в репозитории, не надо думать про пути при сборке
PyInstaller, а цвет под состояние генерируется на лету.
"""

from __future__ import annotations

import os
from collections.abc import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from .. import autostart
from ..config import app_data_dir
from ..controller import State

# Цвет иконки под каждое состояние.
STATE_COLORS = {
    State.LOADING: QColor(150, 150, 160),
    State.IDLE: QColor(140, 210, 170),
    State.RECORDING: QColor(255, 69, 58),
    State.TRANSCRIBING: QColor(90, 170, 255),
    State.ERROR: QColor(255, 180, 60),
}

STATE_TOOLTIPS = {
    State.LOADING: "Voice Catcher — загружаю модель…",
    State.IDLE: "Voice Catcher — готов",
    State.RECORDING: "Voice Catcher — идёт запись",
    State.TRANSCRIBING: "Voice Catcher — распознаю",
    State.ERROR: "Voice Catcher — ошибка",
}


def make_microphone_icon(color: QColor) -> QIcon:
    """Нарисовать иконку микрофона заданного цвета.

    Размер 64x64 — Windows сам отмасштабирует под нужный размер трея,
    а с запасом по разрешению иконка не будет мыльной на HiDPI-экране.
    """
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(color)

    # Капсула — сам микрофон
    painter.drawRoundedRect(QRectF(24, 10, 16, 28), 8, 8)

    # Дужка и ножка рисуются линиями, а не заливкой, поэтому нужен НОВЫЙ QPen.
    # Взять текущий через painter.pen() нельзя: выше стоит Qt.NoPen, и такой
    # перо ничего не нарисует, сколько ему цвет и толщину ни задавай.
    pen = QPen(color)
    pen.setWidth(4)
    pen.setCapStyle(Qt.RoundCap)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    painter.drawArc(QRectF(18, 26, 28, 24), 180 * 16, 180 * 16)
    # Ножка
    painter.drawLine(QPointF(32, 46), QPointF(32, 54))

    painter.end()
    return QIcon(pixmap)


class Tray(QSystemTrayIcon):
    """Иконка в трее плюс контекстное меню."""

    def __init__(
        self,
        on_show_stats: Callable[[], None],
        on_quit: Callable[[], None],
        parent=None,
    ) -> None:
        super().__init__(parent)

        # Иконки под каждое состояние создаём один раз и переиспользуем:
        # перерисовывать pixmap на каждую смену состояния незачем.
        self._icons = {state: make_microphone_icon(color) for state, color in STATE_COLORS.items()}

        self.setIcon(self._icons[State.LOADING])
        self.setToolTip(STATE_TOOLTIPS[State.LOADING])

        menu = QMenu()

        stats_action = QAction("Статистика", menu)
        stats_action.triggered.connect(on_show_stats)
        menu.addAction(stats_action)

        menu.addSeparator()

        # Галочка автозапуска. setChecked до подключения сигнала —
        # иначе выставление начального состояния само вызовет обработчик
        # и перезапишет реестр при каждом старте приложения.
        self._autostart_action = QAction("Запускать при входе в Windows", menu)
        self._autostart_action.setCheckable(True)
        self._autostart_action.setChecked(autostart.is_enabled())
        self._autostart_action.toggled.connect(self._on_autostart_toggled)
        menu.addAction(self._autostart_action)

        config_action = QAction("Открыть папку настроек", menu)
        config_action.triggered.connect(self._open_config_folder)
        menu.addAction(config_action)

        menu.addSeparator()

        quit_action = QAction("Выход", menu)
        quit_action.triggered.connect(on_quit)
        menu.addAction(quit_action)

        # Меню надо сохранить в атрибуте: Qt не владеет им, и без ссылки
        # сборщик мусора Python его уничтожит, а меню перестанет открываться.
        self._menu = menu
        self.setContextMenu(menu)

        # Двойной клик по иконке — тоже открыть статистику, привычное поведение.
        double_click = QSystemTrayIcon.ActivationReason.DoubleClick
        self.activated.connect(
            lambda reason: on_show_stats() if reason == double_click else None
        )

    def set_state(self, state: State) -> None:
        self.setIcon(self._icons.get(state, self._icons[State.IDLE]))
        self.setToolTip(STATE_TOOLTIPS.get(state, "Voice Catcher"))

    def _on_autostart_toggled(self, enabled: bool) -> None:
        if autostart.set_enabled(enabled):
            return
        # Не смогли записать в реестр — возвращаем галочку в прежнее положение,
        # иначе интерфейс врал бы о состоянии системы.
        # blockSignals, чтобы откат не вызвал этот же обработчик повторно.
        self._autostart_action.blockSignals(True)
        self._autostart_action.setChecked(not enabled)
        self._autostart_action.blockSignals(False)
        self.showMessage(
            "Voice Catcher",
            "Не удалось изменить автозапуск — реестр недоступен.",
            QSystemTrayIcon.MessageIcon.Warning,
            4000,
        )

    @staticmethod
    def _open_config_folder() -> None:
        # os.startfile — эквивалент двойного клика в Проводнике. Только Windows.
        os.startfile(app_data_dir())  # noqa: S606
