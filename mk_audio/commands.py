"""Parameter commands of the KA-1800 and how their values are encoded.

Every function returns a command *body*. On the wire the body is preceded by
the 12-byte device ID (see ``session.py``) and wrapped in a frame (see
``protocol.py``).

Recovered from the parameter encoder of MK-Audio.exe (0x00D2F070) and the
handlers of its control pages. None of it has been confirmed on hardware.
Items marked "assumed" could not be read unambiguously from the binary.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum


class Bank(IntEnum):
    """First address byte of a channel."""

    INPUT = 0
    OUTPUT = 1


@dataclass(frozen=True)
class Channel:
    bank: Bank
    index: int
    name: str

    @property
    def address(self) -> bytes:
        return bytes([self.bank, self.index])

    @property
    def is_output(self) -> bool:
        return self.bank is Bank.OUTPUT

    @property
    def peq_band_count(self) -> int:
        return OUTPUT_PEQ_BANDS if self.is_output else INPUT_PEQ_BANDS


CHANNELS = (
    Channel(Bank.INPUT, 0, "In A"),
    Channel(Bank.INPUT, 1, "In B"),
    Channel(Bank.OUTPUT, 0, "Out 1"),
    Channel(Bank.OUTPUT, 1, "Out 2"),
)

INPUT_PEQ_BANDS = 7
OUTPUT_PEQ_BANDS = 15

# --- value ranges (in the units shown to the user) ----------------------------

LEVEL_DB_RANGE = (-70.0, 10.0)
DELAY_MS_RANGE = (0.0, 30.0)
INPUT_DELAY_MS_MAX = 25.5  # inputs transmit a single byte
FREQUENCY_HZ_RANGE = (20, 20000)
PEQ_GAIN_DB_RANGE = (-12.0, 12.0)
PEQ_Q_RANGE = (0.3, 15.0)
COMPRESSOR_THRESHOLD_DB_RANGE = (-90, 0)  # upper limit assumed
GATE_THRESHOLD_DB_RANGE = (-135, 0)  # upper limit assumed
RAW_BYTE_RANGE = (0, 255)

DEFAULT_PEQ_Q = 3.0
DEFAULT_OUTPUT_PEQ_FREQUENCIES_HZ = (
    40, 63, 100, 160, 250, 400, 620, 1000, 1600, 2500, 4000, 6300, 10000, 14000, 16000,
)

# --- command bytes ------------------------------------------------------------

_LEVEL = 0x01
_MUTE = 0x02
_EQ = 0x04
_COMPRESSOR = 0x05
_GATE = 0x06
_DELAY = 0x07
_PHASE = 0x08

_MUTED = 0x7F
_LEVEL_OFFSET = 700  # raw 700 = 0 dB, 0.1 dB steps, raw 0 = off


class EqCommand(IntEnum):
    BYPASS_ALL = 0x01
    HIGH_PASS_TYPE = 0x02
    LOW_PASS_TYPE = 0x03
    HIGH_PASS_FREQUENCY = 0x04
    LOW_PASS_FREQUENCY = 0x05
    BAND = 0x06
    BAND_BYPASS = 0x08


class CompressorCommand(IntEnum):
    ENABLE = 0x01
    THRESHOLD = 0x02
    RATIO = 0x03  # assumed: second of the four sliders
    ATTACK = 0x04  # assumed: third
    RELEASE = 0x05  # assumed: fourth


class GateCommand(IntEnum):
    ENABLE = 0x01
    THRESHOLD = 0x02
    ATTACK = 0x03
    RELEASE = 0x05


class CrossoverType(IntEnum):
    BYPASS = 0
    BUTTERWORTH_12 = 1
    BESSEL_12 = 2
    LINKWITZ_12 = 3
    BUTTERWORTH_24 = 7
    BESSEL_24 = 8
    LINKWITZ_24 = 9
    BUTTERWORTH_36 = 13
    BESSEL_36 = 14
    LINKWITZ_36 = 15
    BUTTERWORTH_48 = 19
    BESSEL_48 = 20
    LINKWITZ_48 = 21

    @property
    def label(self) -> str:
        if self is CrossoverType.BYPASS:
            return "Bypass"
        family, slope = self.name.split("_")
        return f"{family.capitalize()} {slope} dB"


class PeqType(IntEnum):
    """Order of the original type selector; the numeric values are assumed."""

    PEQ = 0
    LOW_SHELF = 1
    HIGH_SHELF = 2
    ALL_PASS = 3

    @property
    def label(self) -> str:
        return self.name.replace("_", " ").title().replace("Peq", "PEQ")


# --- encoding helpers ---------------------------------------------------------


def _clamp(value: float, limits: tuple[float, float]) -> float:
    low, high = limits
    return min(max(value, low), high)


def _u16(value: int) -> bytes:
    return value.to_bytes(2, "big")


def _byte(value: int) -> bytes:
    return bytes([int(_clamp(value, RAW_BYTE_RANGE))])


# --- level, mute, phase, delay ------------------------------------------------


def level(channel: Channel, db: float | None) -> bytes:
    """Channel volume; ``None`` turns the channel fully down."""
    raw = 0 if db is None else round(_clamp(db, LEVEL_DB_RANGE) * 10) + _LEVEL_OFFSET
    return bytes([_LEVEL]) + channel.address + _u16(raw)


def mute(channel: Channel, muted: bool) -> bytes:
    return bytes([_MUTE]) + channel.address + bytes([_MUTED if muted else 0])


def phase(channel: Channel, inverted: bool) -> bytes:
    """Polarity. The original shows 180 degrees for value 0 and 0 degrees for 1."""
    return bytes([_PHASE]) + channel.address + bytes([0 if inverted else 1])


def delay(channel: Channel, milliseconds: float) -> bytes:
    limit = DELAY_MS_RANGE[1] if channel.is_output else INPUT_DELAY_MS_MAX
    raw = round(_clamp(milliseconds, (0.0, limit)) * 10)
    value = _u16(raw) if channel.is_output else bytes([raw])
    return bytes([_DELAY]) + channel.address + value


# --- crossover and parametric EQ ----------------------------------------------


def _eq(command: EqCommand, channel: Channel, data: bytes) -> bytes:
    return bytes([_EQ, command]) + channel.address + data


def _frequency(hz: float) -> bytes:
    return _u16(round(_clamp(hz, FREQUENCY_HZ_RANGE)))


def high_pass(channel: Channel, kind: CrossoverType, hz: float) -> list[bytes]:
    return [
        _eq(EqCommand.HIGH_PASS_TYPE, channel, bytes([kind])),
        _eq(EqCommand.HIGH_PASS_FREQUENCY, channel, _frequency(hz)),
    ]


def low_pass(channel: Channel, kind: CrossoverType, hz: float) -> list[bytes]:
    return [
        _eq(EqCommand.LOW_PASS_TYPE, channel, bytes([kind])),
        _eq(EqCommand.LOW_PASS_FREQUENCY, channel, _frequency(hz)),
    ]


def eq_bypass(channel: Channel, bypassed: bool) -> bytes:
    return _eq(EqCommand.BYPASS_ALL, channel, bytes([bypassed]))


def peq_band(channel: Channel, band: int, kind: PeqType, hz: float, gain_db: float, q: float) -> bytes:
    """One parametric band; ``band`` counts from 0."""
    _check_band(channel, band)
    gain_raw = round((_clamp(gain_db, PEQ_GAIN_DB_RANGE) + 12) * 10)
    q_raw = round(_clamp(q, PEQ_Q_RANGE) * 10)
    return _eq(EqCommand.BAND, channel, bytes([band, kind, gain_raw, q_raw]) + _frequency(hz))


def peq_band_bypass(channel: Channel, band: int, bypassed: bool) -> bytes:
    _check_band(channel, band)
    return _eq(EqCommand.BAND_BYPASS, channel, bytes([band, bypassed]))


def _check_band(channel: Channel, band: int) -> None:
    if not 0 <= band < channel.peq_band_count:
        raise ValueError(f"{channel.name} has no PEQ band {band + 1}")


# --- dynamics -----------------------------------------------------------------


def _compressor(command: CompressorCommand, channel: Channel, raw: int) -> bytes:
    return bytes([_COMPRESSOR, command]) + channel.address + _byte(raw)


def compressor(channel: Channel, enabled: bool, threshold_db: float,
               ratio_raw: int, attack_raw: int, release_raw: int) -> list[bytes]:
    """All compressor settings. Ratio, attack and release are sent as raw
    slider positions because their scaling could not be recovered."""
    threshold_raw = round(_clamp(threshold_db, COMPRESSOR_THRESHOLD_DB_RANGE)) + 90
    return [
        _compressor(CompressorCommand.THRESHOLD, channel, threshold_raw),
        _compressor(CompressorCommand.RATIO, channel, ratio_raw),
        _compressor(CompressorCommand.ATTACK, channel, attack_raw),
        _compressor(CompressorCommand.RELEASE, channel, release_raw),
        _compressor(CompressorCommand.ENABLE, channel, enabled),
    ]


def _gate(command: GateCommand, channel: Channel, raw: int) -> bytes:
    return bytes([_GATE, command]) + channel.address + _byte(raw)


def noise_gate(channel: Channel, enabled: bool, threshold_db: float,
               attack_raw: int, release_raw: int) -> list[bytes]:
    threshold_raw = round(_clamp(threshold_db, GATE_THRESHOLD_DB_RANGE)) + 135
    return [
        _gate(GateCommand.THRESHOLD, channel, threshold_raw),
        _gate(GateCommand.ATTACK, channel, attack_raw),
        _gate(GateCommand.RELEASE, channel, release_raw),
        _gate(GateCommand.ENABLE, channel, enabled),
    ]
