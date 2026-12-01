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

import cmath
import functools
import math
from collections.abc import Callable

from .commands import CrossoverType, PeqType
from .settings import ChannelSettings, Crossover, PeqBand

_DB_PER_ORDER = 6  # a filter of order n falls at 6n dB per octave
_HALF_POWER = 1 / math.sqrt(2)
_FLOOR = 1e-12

Prototype = Callable[[complex], complex]  # normalised low pass: s -> H(s), corner at |s| = 1


def decibels(value: complex | float) -> float:
    return 20 * math.log10(max(abs(value), _FLOOR))


def phase_degrees(value: complex) -> float:
    return math.degrees(cmath.phase(value)) if abs(value) > _FLOOR else 0.0


def is_known(band: PeqBand) -> bool:
    return band.kind in set(PeqType)


def bandwidth_octaves(q: float) -> float:
    """Width between the half-gain points of a peaking band, in octaves."""
    return 2 / math.log(2) * math.asinh(1 / (2 * q))


# --- whole channel --------------------------------------------------------------


def filter_response(settings: ChannelSettings, hz: float) -> complex:
    """Crossover and parametric EQ of a channel, without level, polarity and delay."""
    total = crossover_response(settings.high_pass, hz, high_pass=True)
    total *= crossover_response(settings.low_pass, hz, high_pass=False)
    if not settings.eq_bypassed:
        for band in settings.bands:
            total *= band_response(band, hz)
    return total


def output_response(settings: ChannelSettings, hz: float) -> complex:
    """Everything this tool knows of a channel's path: filters, level, polarity, delay.

    A muted or switched-off channel contributes nothing. The FIR filter is not
    included: how the amplifier turns its settings into a filter is not known.
    """
    if settings.muted or settings.level_db is None:
        return 0j
    gain = 10 ** (settings.level_db / 20) * (-1 if settings.inverted else 1)
    delay = cmath.exp(-2j * math.pi * hz * settings.delay_ms / 1000)
    return filter_response(settings, hz) * gain * delay


def channel_response_db(settings: ChannelSettings, hz: float) -> float:
    return decibels(filter_response(settings, hz))


# --- parametric bands -----------------------------------------------------------


def band_response(band: PeqBand, hz: float) -> complex:
    """One parametric band; 1 when bypassed or of a type this tool does not know."""
    if not is_known(band) or band.bypassed:
        return 1 + 0j
    amplitude = 10 ** (band.gain_db / 40)
    ratio = hz / band.frequency_hz
    if band.kind == PeqType.PEQ:
        return _peaking(ratio, band.q, amplitude)
    if band.kind == PeqType.HIGH_SHELF:
        # The high shelf is the low shelf mirrored on the frequency axis (s -> 1/s).
        return _low_shelf(1 / ratio, band.q, amplitude).conjugate()
    return _low_shelf(ratio, band.q, amplitude)


def band_db(band: PeqBand, hz: float) -> float:
    return decibels(band_response(band, hz))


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


# --- crossovers -----------------------------------------------------------------


def crossover_response(crossover: Crossover, hz: float, high_pass: bool) -> complex:
    """A high-pass or low-pass filter; 1 when bypassed or of unknown type."""
    if crossover.kind not in set(CrossoverType) or crossover.kind == CrossoverType.BYPASS:
        return 1 + 0j
    family, slope = CrossoverType(crossover.kind).name.split("_")
    s = 1j * hz / crossover.frequency_hz
    if high_pass:
        s = 1 / s  # a high pass is the low pass with the frequency axis mirrored
    return _prototype(family, int(slope) // _DB_PER_ORDER)(s)


def crossover_db(crossover: Crossover, hz: float, high_pass: bool) -> float:
    return decibels(crossover_response(crossover, hz, high_pass))


def _butterworth(order: int) -> Prototype:
    poles = [cmath.exp(1j * math.pi * (2 * k + order - 1) / (2 * order)) for k in range(1, order + 1)]

    def response(s: complex) -> complex:
        result = 1 + 0j
        for pole in poles:
            result /= s - pole
        return result * math.prod(-pole for pole in poles).real

    return response


def _linkwitz(order: int) -> Prototype:
    """Two Butterworth filters of half the order in series: -6 dB at the corner."""
    half = _butterworth(order // 2)
    return lambda s: half(s) ** 2


def _bessel(order: int) -> Prototype:
    """Bessel low pass, scaled so that the corner is its -3 dB point."""
    coefficients = [
        math.factorial(2 * order - k) / (2 ** (order - k) * math.factorial(k) * math.factorial(order - k))
        for k in range(order + 1)
    ]

    def natural(s: complex) -> complex:
        return coefficients[0] / sum(c * s ** k for k, c in enumerate(coefficients))

    low, high = 0.0, 10.0  # find where the unscaled filter reaches -3 dB
    for _ in range(60):
        middle = (low + high) / 2
        low, high = (middle, high) if abs(natural(1j * middle)) > _HALF_POWER else (low, middle)
    return lambda s: natural(s * low)


_FAMILIES: dict[str, Callable[[int], Prototype]] = {
    "BUTTERWORTH": _butterworth, "LINKWITZ": _linkwitz, "BESSEL": _bessel,
}


@functools.lru_cache(maxsize=None)
def _prototype(family: str, order: int) -> Prototype:
    return _FAMILIES[family](order)
