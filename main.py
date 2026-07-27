"""Voice Catcher — точка входа приложения с графическим интерфейсом.

Запуск:
    python main.py

Приложение живёт в трее. Зажми правый Ctrl, скажи фразу, отпусти —
текст вставится туда, где стоял курсор. Выход через меню иконки в трее.

ТЕОРИЯ ПРО QT EVENT LOOP. app.exec() запускает цикл обработки событий:
бесконечный цикл, который забирает события (клики, перерисовки, таймеры,
сигналы из других потоков) и раздаёт их объектам. Он не возвращает управление,
пока приложение не закроют. Поэтому здесь нельзя написать свой `while True` —
он заблокировал бы цикл, и окно перестало бы отвечать. Всё, что должно
происходить периодически, оформляется через QTimer, а всё долгое — в поток.
"""

from __future__ import annotations

import logging
import signal
import sys

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from voice_catcher.config import Settings
from voice_catcher.controller import Controller, State
from voice_catcher.resources import app_icon_path
from voice_catcher.stats import StatsStore
from voice_catcher.transcriber import TranscriptionResult
from voice_catcher.ui import theme
from voice_catcher.ui.bridge import ControllerBridge
from voice_catcher.ui.overlay import Overlay
from voice_catcher.ui.stats_window import StatsWindow
from voice_catcher.ui.tray import Tray

log = logging.getLogger("voice_catcher")


class Application:
    """Собирает все части вместе и владеет их временем жизни."""

    def __init__(self) -> None:
        self.qt_app = QApplication(sys.argv)

        # По умолчанию Qt закрывает приложение, когда закрылось последнее окно.
        # Нам это не подходит: мы живём в трее, окон может не быть вообще.
        self.qt_app.setQuitOnLastWindowClosed(False)
        self.qt_app.setApplicationName("Voice Catcher")

        # Иконка приложения: заголовок окна статистики и кнопка на панели задач.
        # Иконка в трее рисуется отдельно — она меняет цвет по состоянию,
        # и это полезнее, чем логотип.
        icon_path = app_icon_path()
        if icon_path.exists():
            self.qt_app.setWindowIcon(QIcon(str(icon_path)))

        self.settings = Settings.load()

        # Тему выставляем до создания любых виджетов: они читают палитру
        # в конструкторе, и после создания смена темы уже не подхватится.
        theme.set_theme(self.settings.ui_theme)

        self.stats = StatsStore()

        self.controller = Controller(self.settings, stats=self.stats)
        self.bridge = ControllerBridge(self.controller)

        self.overlay = Overlay(self.settings, self.controller.recorder)
        self.tray = Tray(on_show_stats=self.show_stats, on_quit=self.quit)
        self.stats_window: StatsWindow | None = None  # создаём при первом открытии

        self._connect_signals()

    def _connect_signals(self) -> None:
        """Все соединения сигнал → слот в одном месте, чтобы их было видно целиком."""
        self.bridge.state_changed.connect(self._on_state_changed)
        self.bridge.result_ready.connect(self._on_result)
        self.bridge.error_raised.connect(self._on_error)
        self.bridge.notice_raised.connect(self._on_notice)

    # ------------------------------------------------------------------
    # Слоты — выполняются в главном потоке, здесь можно трогать виджеты
    # ------------------------------------------------------------------

    def _on_state_changed(self, state: State) -> None:
        self.tray.set_state(state)
        if self.settings.show_overlay:
            self.overlay.set_state(state)

    def _on_result(self, result: TranscriptionResult, insert_ms: int, total_ms: int) -> None:
        log.info(
            "%.1f с аудио → %d симв. | модель %d мс | вставка %d мс | итого %d мс | RTF %.2f",
            result.audio_sec, len(result.text), result.stt_ms, insert_ms, total_ms, result.rtf,
        )
        # Если окно статистики открыто — обновим его сразу, это приятно видеть.
        if self.stats_window is not None and self.stats_window.isVisible():
            self.stats_window.refresh()

    def _on_error(self, message: str) -> None:
        log.error(message)
        self.tray.showMessage("Voice Catcher — ошибка", message, QSystemTrayIcon.Warning, 4000)

    def _on_notice(self, message: str) -> None:
        # Уведомления вроде «слишком коротко» показывать всплывашкой навязчиво —
        # достаточно лога и подсказки на иконке.
        log.info(message)

    # ------------------------------------------------------------------

    def show_stats(self) -> None:
        if self.stats_window is None:
            self.stats_window = StatsWindow(self.stats)
        self.stats_window.refresh()
        self.stats_window.show()
        self.stats_window.raise_()          # поднять над другими окнами
        self.stats_window.activateWindow()  # и сделать активным

    def quit(self) -> None:
        self.controller.shutdown()
        self.tray.hide()
        self.qt_app.quit()

    # ------------------------------------------------------------------

    def run(self) -> int:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            QMessageBox.critical(
                None, "Voice Catcher", "Системный трей недоступен — приложение не запустится."
            )
            return 1

        self.tray.show()
        self.controller.start()

        # Ctrl+C в консоли по умолчанию не работает, пока крутится цикл Qt:
        # обработчики сигналов Python выполняются только между байткодами,
        # а Qt всё время сидит внутри C++. Пустой QTimer раз в 200 мс
        # возвращает управление интерпретатору, и обработчик успевает сработать.
        signal.signal(signal.SIGINT, lambda *_: self.quit())
        keepalive = QTimer()
        keepalive.start(200)
        keepalive.timeout.connect(lambda: None)

        return self.qt_app.exec()


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    return Application().run()


if __name__ == "__main__":
    sys.exit(main())
