"""Тесты агрегатов статистики.

Проверяем чистую логику подсчёта: ошибки исключаются из сводки,
RTF считается как отношение сумм, а не среднее отношений.
"""

from __future__ import annotations

import pytest

from voice_catcher.stats import StatsStore


@pytest.fixture
def store(tmp_path):
    """Свежая база на каждый тест.

    tmp_path — встроенная фикстура pytest: временная папка, которую он сам
    создаёт и убирает. Тесты не должны трогать настоящую базу пользователя.
    """
    s = StatsStore(tmp_path / "test.db")
    yield s
    s.close()


def test_empty_store_has_zero_aggregates(store):
    today = store.today()
    assert today.count == 0
    assert today.avg_rtf == 0.0
    # Деление на ноль внутри не должно ронять запрос
    assert today.audio_minutes == 0.0


def test_failed_sessions_excluded_from_aggregates(store):
    store.record(audio_sec=10.0, stt_ms=2000, insert_ms=100, total_ms=2200,
                 text="раз два три", model="small", backend="b", ok=True)
    store.record(audio_sec=5.0, stt_ms=0, insert_ms=0, total_ms=0,
                 text="", model="small", backend="b", ok=False)

    today = store.today()
    assert today.count == 1
    assert today.words == 3
    assert today.audio_sec == 10.0

    # но в истории видны обе — чтобы можно было заметить, что ошибки участились
    assert len(store.recent()) == 2


def test_rtf_is_ratio_of_sums_not_mean_of_ratios(store):
    """Длинная фраза должна весить больше короткой.

    Если считать среднее отношений, одна короткая неудачная фраза
    с RTF=2.0 перекосит всю картину. Правильно — отношение сумм.
    """
    store.record(audio_sec=100.0, stt_ms=10_000, insert_ms=0, total_ms=0,
                 text="x", model="m", backend="b", ok=True)   # RTF 0.1
    store.record(audio_sec=1.0, stt_ms=2000, insert_ms=0, total_ms=0,
                 text="y", model="m", backend="b", ok=True)   # RTF 2.0

    # отношение сумм: 12.0 / 101.0 ≈ 0.119
    # среднее отношений было бы (0.1 + 2.0) / 2 = 1.05 — совсем другая картина
    assert store.today().avg_rtf == pytest.approx(12.0 / 101.0)


def test_recent_returns_newest_first(store):
    """История показывается сверху вниз от свежего к старому."""
    for i in range(3):
        store.record(audio_sec=1.0, stt_ms=100 * (i + 1), insert_ms=0, total_ms=0,
                     text="a", model="small", backend="b", ok=True)

    rows = store.recent()
    assert [r["stt_ms"] for r in rows] == [300, 200, 100]


def test_recent_respects_limit(store):
    for _ in range(5):
        store.record(audio_sec=1.0, stt_ms=100, insert_ms=0, total_ms=0,
                     text="a", model="small", backend="b", ok=True)

    assert len(store.recent(limit=2)) == 2
