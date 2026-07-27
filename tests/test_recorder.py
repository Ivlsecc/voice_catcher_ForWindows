"""Тесты обработки аудио — чистые функции, без микрофона."""

from __future__ import annotations

import numpy as np
import pytest

from voice_catcher.recorder import Recorder, normalize_peak


def test_quiet_audio_is_amplified_to_target():
    quiet = np.full(1000, 0.05, dtype=np.float32)
    out, gain = normalize_peak(quiet, target_peak=0.7)
    assert gain == pytest.approx(14.0)
    assert float(np.max(np.abs(out))) == pytest.approx(0.7, abs=1e-6)


def test_loud_audio_is_left_alone():
    """Громкую запись не трогаем — усиление вниз нам не нужно."""
    loud = np.full(1000, 0.9, dtype=np.float32)
    out, gain = normalize_peak(loud, target_peak=0.7)
    assert gain == 1.0
    assert np.array_equal(out, loud)


def test_silence_is_not_amplified():
    """Иначе запись тишины превратилась бы в оглушительный шип."""
    silence = np.zeros(1000, dtype=np.float32)
    out, gain = normalize_peak(silence)
    assert gain == 1.0
    assert float(np.max(np.abs(out))) == 0.0


def test_gain_is_capped():
    """Предел усиления защищает от раздувания шумового порога."""
    almost_silent = np.full(1000, 0.0005, dtype=np.float32)
    _, gain = normalize_peak(almost_silent, target_peak=0.7, max_gain=20.0)
    assert gain == 20.0


def test_normalization_preserves_signal_to_noise_ratio():
    """Ключевое свойство: усиление НЕ улучшает соотношение сигнал/шум.

    Тест существует не ради проверки кода, а ради фиксации факта:
    громче — не значит чище. Улучшать SNR нужно на уровне железа.
    """
    rng = np.random.default_rng(42)
    noise = rng.normal(0, 0.001, 8000).astype(np.float32)
    speech = (np.sin(np.linspace(0, 200, 8000)) * 0.05).astype(np.float32)
    mixed = speech + noise

    def snr(sig: np.ndarray, noi: np.ndarray) -> float:
        return float(np.sqrt(np.mean(sig ** 2)) / np.sqrt(np.mean(noi ** 2)))

    before = snr(speech, noise)
    _, gain = normalize_peak(mixed, target_peak=0.7)
    after = snr(speech * gain, noise * gain)

    assert gain > 1.0
    assert after == pytest.approx(before)


def test_empty_audio_does_not_crash():
    out, gain = normalize_peak(np.zeros(0, dtype=np.float32))
    assert len(out) == 0
    assert gain == 1.0


# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "rms, expected",
    [
        (0.0, 0.0),        # абсолютная тишина
        (1e-9, 0.0),       # ниже порога чувствительности
        (0.001, 0.0),      # -60 дБ — нижняя граница шкалы
        (1.0, 1.0),        # 0 дБ — верхняя граница
        (2.0, 1.0),        # выше максимума не уходим
    ],
)
def test_rms_to_level_boundaries(rms, expected):
    assert Recorder._rms_to_level(rms) == pytest.approx(expected, abs=0.01)


def test_rms_to_level_is_logarithmic():
    """Каждое удвоение громкости должно давать одинаковый прирост шкалы.

    Именно ради этого RMS переводится в децибелы: в линейной шкале
    индикатор лежал бы на нуле и дёргался только на пиках.
    """
    step_low = Recorder._rms_to_level(0.02) - Recorder._rms_to_level(0.01)
    step_high = Recorder._rms_to_level(0.4) - Recorder._rms_to_level(0.2)
    assert step_low == pytest.approx(step_high, abs=0.01)
