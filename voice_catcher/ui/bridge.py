"""Мост между ядром (обычный Python) и Qt.

ТЕОРИЯ. Железное правило Qt: виджеты можно трогать ТОЛЬКО из главного потока.
Нарушение не даёт понятной ошибки — приложение просто падает в случайный
момент, иногда через полчаса работы. Отладить такое очень тяжело.

Контроллер же зовёт свои колбэки из рабочего потока (там крутится Whisper)
и из потока хука клавиатуры. Напрямую менять из них виджеты нельзя.

Решение — сигналы Qt. Когда сигнал испускается из потока А, а объект-получатель
живёт в потоке Б, Qt автоматически выбирает Queued-соединение: вызов слота
кладётся в очередь событий потока Б и выполняется там. Это встроенная
потокобезопасная передача сообщений, и писать её руками не надо.

Отсюда роль этого модуля: превратить колбэки контроллера в сигналы.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from ..controller import Controller


class ControllerBridge(QObject):
    """QObject-обёртка: колбэки контроллера → сигналы Qt.

    Signal(object) вместо конкретных типов, потому что мы передаём
    собственные Python-объекты (State, TranscriptionResult), а не типы Qt.
    """

    state_changed = Signal(object)              # State
    result_ready = Signal(object, int, int)     # TranscriptionResult, insert_ms, total_ms
    error_raised = Signal(str)
    notice_raised = Signal(str)

    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.controller = controller

        # Подменяем колбэки на emit. Сам emit потокобезопасен и может
        # вызываться откуда угодно — в этом весь смысл конструкции.
        controller.on_state_changed = self.state_changed.emit
        controller.on_result = self.result_ready.emit
        controller.on_error = self.error_raised.emit
        controller.on_notice = self.notice_raised.emit
