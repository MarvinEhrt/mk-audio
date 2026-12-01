"""Frequency response implied by a channel's EQ and crossover settings.

The parametric bands use the formulas with which the original program draws
its EQ curve (MK-Audio.exe, 0x007CE690 peaking, 0x007CFF20 low shelf,
0x007D1930 high shelf): analogue second-order responses, independent of any
sample rate. Whether the amplifier's DSP follows them exactly is an assumption.

The crossovers use textbook magnitudes. The original draws them from a table
of stage values (0x007CC390) whose relation to the filter types could not be
established, so that part is a generic model.
"""

from __future__ import annotations

import functools
import math
from collections.abc import Callable

from .commands import CrossoverType, PeqType
from .settings import ChannelSettings, Crossover, PeqBand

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
    if not is_known(band):
        return 0.0
    amplitude = 10 ** (band.gain_db / 40)
    ratio = hz / band.frequency_hz
    if band.kind == PeqType.PEQ:
        return _decibels(_peaking(ratio, band.q, amplitude))
    if band.kind == PeqType.HIGH_SHELF:
        ratio = 1 / ratio  # the high shelf is the low shelf mirrored on the frequency axis
    return _decibels(_low_shelf(ratio, band.q, amplitude))


def _peaking(ratio: float, q: float, amplitude: float) -> complex:
    """(1 - x^2 + j x A/Q) / (1 - x^2 + j x/(A Q))"""
    middle = 1 - ratio * ratio
    return complex(middle, ratio * amplitude / q) / complex(middle, ratio / (amplitude * q))


def _low_shelf(ratio: float, q: float, amplitude: float) -> complex:
    """The original's shelf response, term for term (gain A^2 far below the corner, 1 far above)."""
    squared = ratio * ratio
    inner = 1 - squared * amplitude
    damping = (ratio / q) ** 2 * amplitude
    scale = amplitude / (inner * inner + damping)
    real = (damping + (amplitude - squared) * inner) * scale
    imaginary = ratio * math.sqrt(amplitude) * (inner - amplitude + squared) / q * scale
    return complex(real, imaginary)


def _decibels(value: complex | float) -> float:
    return 20 * math.log10(max(abs(value), 1e-12))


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
    return _decibels(gain)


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
