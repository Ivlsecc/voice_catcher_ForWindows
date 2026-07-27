"""Хранение метрик обработки в SQLite.

ТЕОРИЯ. SQLite — это база данных в одном файле, без сервера и настройки.
Модуль sqlite3 входит в стандартную библиотеку Python. Для десктопного
приложения это правильный выбор: не нужно ставить PostgreSQL ради таблицы
на несколько тысяч строк.

ЧТО МЫ НЕ ХРАНИМ. Текст расшифровок в базу не пишется. Это приватные данные
пользователя, и держать их без явной на то причины — плохая привычка.
Храним только числа: сколько длилось аудио, сколько работала модель, сколько
символов получилось.

ПРО ПОТОКОБЕЗОПАСНОСТЬ. Соединение sqlite3 по умолчанию нельзя использовать
из другого потока — Python это проверяет и бросает исключение. Варианта два:
своё соединение на каждый поток, либо одно соединение под замком.
Мы берём второе: запись происходит несколько раз в минуту, конкуренции нет,
а кода меньше. Отсюда check_same_thread=False плюс threading.Lock.

ПРО ПАРАМЕТРИЗОВАННЫЕ ЗАПРОСЫ. Значения всегда подставляются через ?,
никогда через f-строку. Даже здесь, где данные наши собственные и SQL-инъекция
невозможна. Это привычка, которая однажды спасёт настоящий проект.
"""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .config import STATS_DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_utc      TEXT    NOT NULL,   -- момент записи в UTC, ISO-8601
    day_local   TEXT    NOT NULL,   -- локальная дата YYYY-MM-DD, чтобы 'сегодня' было простым сравнением
    audio_sec   REAL    NOT NULL,   -- длительность записанного аудио
    stt_ms      INTEGER NOT NULL,   -- время работы модели
    insert_ms   INTEGER NOT NULL,   -- время вставки текста
    total_ms    INTEGER NOT NULL,   -- от отпускания клавиши до вставленного текста
    chars       INTEGER NOT NULL,
    words       INTEGER NOT NULL,
    model       TEXT    NOT NULL,   -- чтобы сравнивать small против base
    backend     TEXT    NOT NULL,
    ok          INTEGER NOT NULL    -- 1 = успех, 0 = ошибка
);

-- Индекс по дате: без него запрос 'за сегодня' будет перебирать всю таблицу.
CREATE INDEX IF NOT EXISTS idx_sessions_day ON sessions(day_local);
"""


@dataclass
class Aggregate:
    """Сводка за период."""

    count: int = 0
    audio_sec: float = 0.0
    chars: int = 0
    words: int = 0
    avg_stt_ms: float = 0.0
    avg_total_ms: float = 0.0
    avg_rtf: float = 0.0

    @property
    def audio_minutes(self) -> float:
        return self.audio_sec / 60.0


class StatsStore:
    """Доступ к базе метрик."""

    def __init__(self, path: Path = STATS_DB_PATH) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        # Row вместо кортежа: обращение по имени колонки вместо row[3].
        self._conn.row_factory = sqlite3.Row
        # WAL (write-ahead logging) — режим журналирования, при котором чтение
        # не блокирует запись. Для нашей нагрузки не обязательно, но привычка полезная.
        self._conn.execute("PRAGMA journal_mode=WAL")
        # executescript, потому что в SCHEMA несколько инструкций.
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------
    # Запись
    # ------------------------------------------------------------------

    def record(
        self,
        *,
        audio_sec: float,
        stt_ms: int,
        insert_ms: int,
        total_ms: int,
        text: str,
        model: str,
        backend: str,
        ok: bool = True,
    ) -> None:
        """Записать одну сессию диктовки.

        Аргументы только именованные (звёздочка в сигнатуре): при восьми
        параметрах подряд позиционный вызов гарантированно однажды перепутается.
        """
        now = datetime.now(timezone.utc)
        day_local = datetime.now().strftime("%Y-%m-%d")

        with self._lock:
            self._conn.execute(
                """
                INSERT INTO sessions
                    (ts_utc, day_local, audio_sec, stt_ms, insert_ms,
                     total_ms, chars, words, model, backend, ok)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now.isoformat(timespec="seconds"),
                    day_local,
                    round(audio_sec, 3),
                    stt_ms,
                    insert_ms,
                    total_ms,
                    len(text),
                    len(text.split()),
                    model,
                    backend,
                    1 if ok else 0,
                ),
            )
            self._conn.commit()

    # ------------------------------------------------------------------
    # Чтение
    # ------------------------------------------------------------------

    def _aggregate(self, where: str = "", params: tuple = ()) -> Aggregate:
        sql = f"""
            SELECT COUNT(*)            AS count,
                   COALESCE(SUM(audio_sec), 0)  AS audio_sec,
                   COALESCE(SUM(chars), 0)      AS chars,
                   COALESCE(SUM(words), 0)      AS words,
                   COALESCE(AVG(stt_ms), 0)     AS avg_stt_ms,
                   COALESCE(AVG(total_ms), 0)   AS avg_total_ms,
                   -- RTF считаем как отношение сумм, а не среднее отношений:
                   -- иначе одна короткая фраза с плохим RTF перекосит всю картину.
                   CASE WHEN SUM(audio_sec) > 0
                        THEN SUM(stt_ms) / 1000.0 / SUM(audio_sec)
                        ELSE 0 END              AS avg_rtf
            FROM sessions
            WHERE ok = 1 {where}
        """
        with self._lock:
            row = self._conn.execute(sql, params).fetchone()
        return Aggregate(
            count=row["count"],
            audio_sec=row["audio_sec"],
            chars=row["chars"],
            words=row["words"],
            avg_stt_ms=row["avg_stt_ms"],
            avg_total_ms=row["avg_total_ms"],
            avg_rtf=row["avg_rtf"],
        )

    def today(self) -> Aggregate:
        return self._aggregate("AND day_local = ?", (datetime.now().strftime("%Y-%m-%d"),))

    def all_time(self) -> Aggregate:
        return self._aggregate()

    def recent(self, limit: int = 100) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(
                "SELECT * FROM sessions ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
