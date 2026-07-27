"""Оверлей-«пилюля»: маленькое окно поверх всех окон с индикатором записи.

ТЕОРИЯ. Главная сложность тут не в рисовании, а в том, чтобы окно НЕ ЗАБИРАЛО
ФОКУС. Если оверлей станет активным окном, курсор уйдёт из Блокнота, и Ctrl+V
вставит текст в пустоту (или в наш же оверлей). Поэтому:

    Qt.Tool                     — окно-утилита: нет кнопки на панели задач и в Alt+Tab
    Qt.WindowStaysOnTopHint     — поверх остальных окон
    Qt.FramelessWindowHint      — без рамки и заголовка
    Qt.WindowDoesNotAcceptFocus — система не отдаёт окну фокус ввода
    WA_ShowWithoutActivating    — show() не делает окно активным
    setFocusPolicy(Qt.NoFocus)  — виджет не претендует на фокус клавиатуры

Первые четыре — флаги окна на уровне ОС, последние два — поведение Qt.
Нужны все шесть: убери любой, и на каком-нибудь сочетании версий Windows
фокус всё-таки уедет.

WA_TranslucentBackground делает фон окна прозрачным, чтобы скруглённые углы
не оказались на сером прямоугольнике. Рисуем мы всё сами в paintEvent.
"""

from __future__ import annotations

from collections import deque

import math

from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QTimer,
)
from PySide6.QtGui import QBrush, QColor, QCursor, QGuiApplication, QPainter, QPainterPath
from PySide6.QtWidgets import QWidget

from ..controller import State

# Во время записи нужна ширина под полоски громкости, во время распознавания —
# только под три точки. Пилюля меняет размер при смене состояния.
WIDTH = 240
WIDTH_COMPACT = 116
HEIGHT = 58
BAR_COUNT = 18
FPS = 30


class Overlay(QWidget):
    """Индикатор состояния записи поверх всех окон."""

    def __init__(self, settings, recorder) -> None:
        super().__init__(None)
        self._settings = settings
        self._recorder = recorder
        self._state = State.IDLE

        # История уровней громкости: рисуем не одну полоску, а бегущую волну.
        # deque с maxlen сам выталкивает старые значения — удобнее списка.
        self._levels: deque[float] = deque([0.0] * BAR_COUNT, maxlen=BAR_COUNT)
        self._phase = 0.0  # для анимации в состоянии «распознаю»

        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.NoFocus)
        self.resize(WIDTH, HEIGHT)

        # Таймер перерисовки. Работает только пока оверлей виден,
        # чтобы не жечь процессор в простое.
        self._timer = QTimer(self)
        self._timer.setInterval(1000 // FPS)
        self._timer.timeout.connect(self._tick)

        # Плавное изменение размера при переходе «запись → распознавание».
        # Резкий скачок ширины выглядит как сбой; 180 мс с замедлением
        # к концу (OutCubic) читаются как одно движение.
        self._resize_animation = QPropertyAnimation(self, b"geometry", self)
        self._resize_animation.setDuration(180)
        self._resize_animation.setEasingCurve(QEasingCurve.Type.OutCubic)

    # ------------------------------------------------------------------

    def _target_geometry(self, width: int) -> QRect:
        """Куда и какого размера поставить пилюлю.

        По центру внизу того экрана, где сейчас курсор: при двух мониторах
        оверлей должен появляться там, где человек работает, а не на главном.
        availableGeometry исключает панель задач.
        """
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        geo = screen.availableGeometry()
        x = geo.center().x() - width // 2
        y = geo.bottom() - HEIGHT - self._settings.overlay_bottom_margin
        return QRect(x, y, width, HEIGHT)

    def set_state(self, state: State) -> None:
        previous, self._state = self._state, state

        if state not in (State.RECORDING, State.TRANSCRIBING):
            self._timer.stop()
            self._resize_animation.stop()
            self.hide()
            return

        width = WIDTH if state is State.RECORDING else WIDTH_COMPACT
        target = self._target_geometry(width)

        if not self.isVisible():
            self._levels.extend([0.0] * BAR_COUNT)
            self.setGeometry(target)
            self.show()
            self._timer.start()
            return

        if previous is not state:
            # Уже на экране и меняем состояние — переезжаем плавно.
            self._resize_animation.stop()
            self._resize_animation.setStartValue(self.geometry())
            self._resize_animation.setEndValue(target)
            self._resize_animation.start()

    def _tick(self) -> None:
        if self._state is State.RECORDING:
            self._levels.append(self._recorder.level)
        else:
            self._phase += 0.12
        self.update()  # ставит перерисовку в очередь, не рисует прямо сейчас

    # ------------------------------------------------------------------

    def paintEvent(self, event) -> None:  # noqa: N802  (имя задано Qt)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        rect = QRectF(0, 0, self.width(), self.height())

        # Фон-«пилюля»: скруглённый прямоугольник с радиусом в половину высоты.
        path = QPainterPath()
        path.addRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        painter.fillPath(path, QBrush(QColor(22, 22, 26, 235)))

        if self._state is State.RECORDING:
            self._paint_recording(painter, rect)
        else:
            self._paint_transcribing(painter, rect)

    def _paint_recording(self, painter: QPainter, rect: QRectF) -> None:
        # Красная точка слева — универсальный знак «идёт запись».
        painter.setBrush(QColor(255, 69, 58))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QPointF(24, rect.height() / 2), 6, 6)

        # Полоски громкости.
        area_left = 44.0
        area_right = rect.width() - 20.0
        available = area_right - area_left
        bar_width = 3.0
        gap = (available - BAR_COUNT * bar_width) / (BAR_COUNT - 1)
        centre_y = rect.height() / 2
        max_half = rect.height() / 2 - 14

        painter.setBrush(QColor(120, 220, 160))
        for i, level in enumerate(self._levels):
            # Минимальная высота 2 пикселя, чтобы в тишине была видна линия,
            # а не пустота — так понятно, что приложение живо.
            half = max(1.5, level * max_half)
            x = area_left + i * (bar_width + gap)
            painter.drawRoundedRect(
                QRectF(x, centre_y - half, bar_width, half * 2), 1.5, 1.5
            )

    def _paint_transcribing(self, painter: QPainter, rect: QRectF) -> None:
        """Три пульсирующие точки по центру — без подписи.

        Текст «распознаю…» убран сознательно: состояние читается по самой
        анимации, а слово требует прочитать его и занимает место. Так же
        устроены индикаторы набора сообщения в мессенджерах.

        Пульсирует и размер, и прозрачность. Сдвиг фазы между точками
        превращает синхронное мигание в бегущую волну.
        """
        painter.setPen(Qt.NoPen)

        spacing = 16.0
        centre_x = rect.width() / 2
        centre_y = rect.height() / 2

        for i in range(3):
            # sin даёт -1..1, приводим к 0..1
            wave = 0.5 + 0.5 * math.sin(self._phase - i * 0.8)
            radius = 3.0 + 2.0 * wave          # от 3 до 5 пикселей
            alpha = int((0.35 + 0.65 * wave) * 255)

            painter.setBrush(QColor(150, 200, 255, alpha))
            x = centre_x + (i - 1) * spacing
            painter.drawEllipse(QPointF(x, centre_y), radius, radius)
