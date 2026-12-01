"""Frequency response implied by a channel's EQ and crossover settings.

This is a *model* for display: the parametric bands use the widely used
"Audio EQ Cookbook" biquad formulas at 48 kHz, the crossovers their textbook
analogue magnitudes. The formulas inside the amplifier are not known, so the
curve shows what such settings normally do, not a measurement.
"""

from __future__ import annotations

import cmath
import functools
import math
from collections.abc import Callable

from .commands import CrossoverType, PeqType
from .settings import ChannelSettings, Crossover, PeqBand

SAMPLE_RATE_HZ = 48000
_DB_PER_ORDER = 6  # a filter of order n falls at 6n dB per octave
_HALF_POWER = 1 / math.sqrt(2)

Magnitude = Callable[[float], float]  # frequency ratio f / corner -> linear gain


def channel_response_db(settings: ChannelSettings, hz: float) -> float:
    """Combined gain of crossover and parametric EQ at one frequency."""
    total = crossover_db(settings.high_pass, hz, high_pass=True)
    total += crossover_db(settings.low_pass, hz, high_pass=False)
    if not settings.eq_bypassed:
        total += sum(band_db(band, hz) for band in settings.bands)
    return total


def is_known(band: PeqBand) -> bool:
    return band.kind in set(PeqType)


# --- parametric bands ---------------------------------------------------------


def band_db(band: PeqBand, hz: float) -> float:
    """Gain of one parametric band; 0 for filter types this tool does not know."""
    if not is_known(band) or band.gain_db == 0:
        return 0.0
    numerator, denominator = _biquad(PeqType(band.kind), band.frequency_hz, band.gain_db, band.q)
    z = cmath.exp(-2j * math.pi * hz / SAMPLE_RATE_HZ)
    response = _polynomial(numerator, z) / _polynomial(denominator, z)
    return 20 * math.log10(max(abs(response), 1e-12))


def _polynomial(coefficients: tuple[float, float, float], z: complex) -> complex:
    b0, b1, b2 = coefficients
    return b0 + b1 * z + b2 * z * z


def _biquad(kind: PeqType, hz: float, gain_db: float, q: float):
    """Audio EQ Cookbook coefficients (numerator, denominator)."""
    amplitude = 10 ** (gain_db / 40)
    omega = 2 * math.pi * min(hz, SAMPLE_RATE_HZ * 0.499) / SAMPLE_RATE_HZ
    cosine, alpha = math.cos(omega), math.sin(omega) / (2 * q)
    if kind is PeqType.PEQ:
        return ((1 + alpha * amplitude, -2 * cosine, 1 - alpha * amplitude),
                (1 + alpha / amplitude, -2 * cosine, 1 - alpha / amplitude))
    root = 2 * math.sqrt(amplitude) * alpha
    plus, minus = amplitude + 1, amplitude - 1
    if kind is PeqType.LOW_SHELF:
        return ((amplitude * (plus - minus * cosine + root), 2 * amplitude * (minus - plus * cosine),
                 amplitude * (plus - minus * cosine - root)),
                (plus + minus * cosine + root, -2 * (minus + plus * cosine), plus + minus * cosine - root))
    return ((amplitude * (plus + minus * cosine + root), -2 * amplitude * (minus + plus * cosine),
             amplitude * (plus + minus * cosine - root)),
            (plus - minus * cosine + root, 2 * (minus - plus * cosine), plus - minus * cosine - root))


# --- crossovers ---------------------------------------------------------------


def crossover_db(crossover: Crossover, hz: float, high_pass: bool) -> float:
    """Gain of a high-pass or low-pass filter; 0 when bypassed or of unknown type."""
    if crossover.kind not in set(CrossoverType) or crossover.kind == CrossoverType.BYPASS:
        return 0.0
    family, slope = CrossoverType(crossover.kind).name.split("_")
    ratio = hz / crossover.frequency_hz
    if high_pass:
        ratio = 1 / ratio  # a high pass is the low pass mirrored on the frequency axis
    gain = _low_pass(family, int(slope) // _DB_PER_ORDER)(ratio)
    return 20 * math.log10(max(gain, 1e-12))


def _butterworth(order: int) -> Magnitude:
    return lambda ratio: 1 / math.sqrt(1 + ratio ** (2 * order))


def _linkwitz(order: int) -> Magnitude:
    """Two Butterworth filters of half the order in series: -6 dB at the corner."""
    half = _butterworth(order // 2)
    return lambda ratio: half(ratio) ** 2


def _bessel(order: int) -> Magnitude:
    """Bessel low pass, scaled so that the corner is its -3 dB point."""
    coefficients = [
        math.factorial(2 * order - k) / (2 ** (order - k) * math.factorial(k) * math.factorial(order - k))
        for k in range(order + 1)
    ]

    def natural(ratio: float) -> float:
        s = 1j * ratio
        return coefficients[0] / abs(sum(c * s ** k for k, c in enumerate(coefficients)))

    low, high = 0.0, 10.0  # find where the unscaled filter reaches -3 dB
    for _ in range(60):
        middle = (low + high) / 2
        low, high = (middle, high) if natural(middle) > _HALF_POWER else (low, middle)
    return lambda ratio: natural(ratio * low)


_FAMILIES: dict[str, Callable[[int], Magnitude]] = {
    "BUTTERWORTH": _butterworth, "LINKWITZ": _linkwitz, "BESSEL": _bessel,
}


@functools.lru_cache(maxsize=None)
def _low_pass(family: str, order: int) -> Magnitude:
    return _FAMILIES[family](order)
