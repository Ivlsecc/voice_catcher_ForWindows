"""Окно статистики: сводка за сегодня и история последних диктовок.

Показываем только то, на что можно посмотреть и что-то решить:
сколько наговорил сегодня и какая была задержка. Итоги за всё время
и сравнение моделей убраны сознательно — в приложении с одной моделью
это цифры, которые некуда приложить.
"""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..stats import Aggregate, StatsStore
from . import theme

# Показываем только пять последних. Полная история за сутки — это сотни строк,
# в которые никто не смотрит: свежие записи говорят о работе приложения всё,
# а накопительные цифры уже есть в плитках сверху.
# В базе при этом хранится всё — ограничение только на отображение.
HISTORY_LIMIT = 5


class StatCard(QFrame):
    """Плитка: мелкая подпись сверху, крупное число под ней."""

    def __init__(self, title: str, unit: str = "") -> None:
        super().__init__()
        self.setObjectName("card")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 16)
        layout.setSpacing(6)

        label = QLabel(title)
        label.setObjectName("cardLabel")

        # Число и единица измерения в одной строке: «2.6» крупно, «мин» мелко.
        # Единица рядом с цифрой, а не в подписи — так строка читается
        # как «2.6 мин», а подпись сверху остаётся коротким названием.
        value_row = QHBoxLayout()
        value_row.setSpacing(4)
        value_row.setContentsMargins(0, 0, 0, 0)

        self._value = QLabel("—")
        self._value.setObjectName("cardValue")
        value_row.addWidget(self._value)

        if unit:
            unit_label = QLabel(unit)
            unit_label.setObjectName("cardUnit")
            # Выравниваем по нижней границе цифры, иначе единица «висит»
            # по центру и выглядит оторванной.
            value_row.addWidget(unit_label, alignment=Qt.AlignmentFlag.AlignBottom)

        value_row.addStretch()

        layout.addWidget(label)
        layout.addLayout(value_row)

    def set_value(self, text: str) -> None:
        self._value.setText(text)


class StatsWindow(QWidget):
    def __init__(self, stats: StatsStore) -> None:
        super().__init__()
        self._stats = stats

        self.setObjectName("page")
        self.setWindowTitle("Voice Catcher")
        # Размер под пять строк истории: окно не должно быть больше содержимого.
        # Ширина 760 нужна, чтобы заголовок «Распознавание» не обрезался.
        self.resize(760, 430)
        self.setStyleSheet(theme.stylesheet())

        # Тёмную шапку окна Qt не умеет, это делается через DWM.
        # winId() создаёт нативный дескриптор, без него красить нечего.
        theme.apply_dark_titlebar(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 20)
        root.setSpacing(14)

        root.addWidget(self._section_title("СЕГОДНЯ"))

        cards_row = QHBoxLayout()
        cards_row.setSpacing(12)
        self._cards = {
            "count": StatCard("Диктовок"),
            "minutes": StatCard("Аудио", "мин"),
            "words": StatCard("Слов"),
            "latency": StatCard("Средняя задержка", "с"),
        }
        for card in self._cards.values():
            cards_row.addWidget(card)
        root.addLayout(cards_row)

        root.addSpacing(6)
        root.addWidget(self._section_title("ПОСЛЕДНИЕ ДИКТОВКИ"))

        # Таблица живёт внутри карточки — так у неё те же скруглённые углы
        # и граница, что у плиток сверху. Скруглить сам QTableWidget нельзя:
        # его область прокрутки рисуется поверх и срезает углы.
        table_card = QFrame()
        table_card.setObjectName("card")
        table_layout = QVBoxLayout(table_card)
        table_layout.setContentsMargins(4, 4, 4, 4)

        self._table = self._make_table()
        table_layout.addWidget(self._table)

        # Карточка не растягивается: её высота считается по числу строк
        # в _resize_table_to_content(). Растянуть было бы ошибкой — при
        # отключённой полосе прокрутки лишние строки просто стали бы
        # недоступны, а пустая карточка на полэкрана выглядит неряшливо.
        self._table_card = table_card
        root.addWidget(table_card)
        root.addStretch()

        self._empty = QLabel("Пока ничего не надиктовано. Зажми правый Ctrl и скажи фразу.")
        self._empty.setObjectName("emptyState")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.hide()
        root.addWidget(self._empty)

        # Кнопки «Обновить» здесь нет намеренно: окно перечитывает данные
        # само — при открытии (show_stats в main.py) и после каждой новой
        # диктовки, пока оно видимо. Кнопка, дублирующая то, что уже
        # происходит автоматически, только занимает место.
        self.refresh()

    # ------------------------------------------------------------------

    @staticmethod
    def _section_title(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("sectionTitle")
        return label

    def _make_table(self) -> QTableWidget:
        # «Распознавание», а не «Модель»: в колонке время работы модели.
        # Название модели убрано — она в проекте одна.
        # Время вставки тоже убрано: оно почти постоянно (~170 мс) и уже
        # входит в «Итого». В базе оно остаётся, просто не засоряет таблицу.
        headers = ["Время", "Аудио", "Распознавание", "Итого", "RTF", "Слов"]
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)

        table.verticalHeader().setVisible(False)
        table.setShowGrid(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # без пунктирной рамки на ячейке
        table.verticalHeader().setDefaultSectionSize(36)
        # Строк всего пять — полоса прокрутки не нужна и только шумит.
        table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setHighlightSections(False)
        return table

    # ------------------------------------------------------------------

    def refresh(self) -> None:
        today = self._stats.today()
        self._fill_cards(today)
        self._fill_table()

        has_rows = self._table.rowCount() > 0
        self._table_card.setVisible(has_rows)
        self._empty.setVisible(not has_rows)
        if has_rows:
            self._resize_table_to_content()

    def _resize_table_to_content(self) -> None:
        """Подогнать высоту таблицы ровно под её строки.

        Полоса прокрутки отключена, поэтому всё, что не поместилось,
        стало бы недоступным. Считаем точно: шапка плюс строки плюс
        отступы карточки.
        """
        header = self._table.horizontalHeader().height()
        rows = sum(
            self._table.rowHeight(r) for r in range(self._table.rowCount())
        )
        self._table.setFixedHeight(header + rows + 2)
        self._table_card.setFixedHeight(header + rows + 2 + 8)  # 8 = отступы карточки

    def _fill_cards(self, today: Aggregate) -> None:
        self._cards["count"].set_value(str(today.count))
        self._cards["minutes"].set_value(f"{today.audio_minutes:.1f}")
        self._cards["words"].set_value(str(today.words))
        self._cards["latency"].set_value(
            f"{today.avg_total_ms / 1000:.1f}" if today.count else "—"
        )

    @staticmethod
    def _local_time(ts_utc: str) -> str:
        """Показать метку времени в местной зоне.

        В базе она хранится в UTC с суффиксом смещения («…T19:39:15+00:00») —
        так правильно для хранения, но показывать пользователю UTC нельзя:
        он видит время, не совпадающее с часами на его компьютере.
        astimezone() без аргументов переводит в местную зону.
        """
        try:
            return datetime.fromisoformat(ts_utc).astimezone().strftime("%H:%M")
        except ValueError:
            return ts_utc

    def _fill_table(self) -> None:
        rows = self._stats.recent(HISTORY_LIMIT)
        self._table.setRowCount(len(rows))

        for r, row in enumerate(rows):
            rtf = (row["stt_ms"] / 1000.0 / row["audio_sec"]) if row["audio_sec"] else 0.0
            values = [
                self._local_time(row["ts_utc"]),
                f"{row['audio_sec']:.1f} с",
                f"{row['stt_ms']} мс",
                f"{row['total_ms']} мс",
                f"{rtf:.2f}",
                str(row["words"]),
            ]
            for c, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(
                    Qt.AlignmentFlag.AlignVCenter
                    | (Qt.AlignmentFlag.AlignLeft if c == 0 else Qt.AlignmentFlag.AlignRight)
                )
                if not row["ok"]:
                    # Неудачную попытку не прячем, но и внимания не привлекаем.
                    # setForeground ждёт QBrush, элемент перечисления сюда не подходит.
                    item.setForeground(QBrush(QColor(theme.colors()["muted"])))
                self._table.setItem(r, c, item)
