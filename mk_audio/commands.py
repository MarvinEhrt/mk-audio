"""Commands of the KA-1800 and how their values are encoded.

Every function returns a command *body*. On the wire the body is preceded by
the 12-byte device ID (see ``session.py``) and wrapped in a frame (see
``protocol.py``).

Recovered from the parameter encoder of MK-Audio.exe (0x00D2F070) and the
handlers of its control pages, and cross-checked by a second independent
reading of the disassembly. None of it has been confirmed on hardware.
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

    @property
    def delay_ms_max(self) -> float:
        return OUTPUT_DELAY_MS_MAX if self.is_output else INPUT_DELAY_MS_MAX


CHANNELS = (
    Channel(Bank.INPUT, 0, "In A"),
    Channel(Bank.INPUT, 1, "In B"),
    Channel(Bank.OUTPUT, 0, "Out 1"),
    Channel(Bank.OUTPUT, 1, "Out 2"),
)
INPUTS = tuple(channel for channel in CHANNELS if not channel.is_output)
OUTPUTS = tuple(channel for channel in CHANNELS if channel.is_output)

INPUT_PEQ_BANDS = 7
OUTPUT_PEQ_BANDS = 15
PRESET_COUNT = 8
PRESET_NAME_BYTES = 20
DEVICE_NAME_BYTES = 10

# --- value ranges (in the units shown to the user) ----------------------------

LEVEL_DB_RANGE = (-69.9, 10.0)  # raw 1 ... 800; raw 0 means off
INPUT_DELAY_MS_MAX = 20.0
OUTPUT_DELAY_MS_MAX = 30.0
FREQUENCY_HZ_RANGE = (20, 20000)
PEQ_GAIN_DB_RANGE = (-12.0, 12.0)
PEQ_Q_RANGE = (0.3, 15.0)
COMPRESSOR_THRESHOLD_DB_RANGE = (-90, 15)
COMPRESSOR_RATIO_RANGE = (0, 100)
GATE_THRESHOLD_DB_RANGE = (-135, -30)
TIME_MS_RANGE = (0, 255)
FIR_MIN_DB_RANGE = (21, 100)
FIR_TAP_COUNTS = (256, 288, 320, 352, 384, 416, 448, 480, 512)

DEFAULT_PEQ_Q = 3.0
DEFAULT_INPUT_PEQ_FREQUENCIES_HZ = (50, 100, 155, 300, 512, 1000, 2000)
DEFAULT_OUTPUT_PEQ_FREQUENCIES_HZ = (
    50, 80, 100, 150, 400, 600, 1000, 2000, 4000, 6200, 9000, 12000, 16000, 18000, 20000,
)

# --- scaling between user units and wire values -------------------------------

LEVEL_OFFSET = 700  # raw 700 = 0 dB, 0.1 dB steps, raw 0 = off
LEVEL_OFF_RAW = 0
PEQ_GAIN_OFFSET_DB = 12
COMPRESSOR_THRESHOLD_OFFSET_DB = 90
GATE_THRESHOLD_OFFSET_DB = 135
TENTHS = 10  # delay, Q and gains travel in tenths
MUTED = 0x7F
POLARITY_INVERTED = 0  # the original labels 0 as 180 degrees and 1 as 0 degrees
FIR_BYPASS_BIT = 0x80
SOURCE_ANALOG = 0
SOURCE_SINE = 1
SINE_LEVEL_DB = -50.0
SPEED_OF_SOUND_AT_0_C = 331.3  # m/s; rises by about 0.606 m/s per kelvin
SPEED_OF_SOUND_PER_KELVIN = 0.606
METRES_PER_FOOT = 0.3048

# --- command bytes ------------------------------------------------------------

_LEVEL = 0x01
_MUTE = 0x02
_EQ = 0x04
_COMPRESSOR = 0x05
_GATE = 0x06
_DELAY = 0x07
_POLARITY = 0x08
_FIR_BYPASS = 0x0D
_SOURCE = 0xD4
_MATRIX = 0x21
_PRESET_NAME = 0xDA
_PRESET = 0xF3
_DEVICE_NAME = 0xFB
_FIR_SETTINGS = bytes([0xF2, 0x0C])
_FACTORY_RESET = bytes([0xF4, 0xFA])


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
    RATIO = 0x03
    ATTACK = 0x04
    RELEASE = 0x05


class GateCommand(IntEnum):
    ENABLE = 0x01
    THRESHOLD = 0x02
    ATTACK = 0x03
    RELEASE = 0x05


class PresetCommand(IntEnum):
    STORE = 0x00
    RECALL = 0x01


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
    PEQ = 0
    LOW_SHELF = 1
    HIGH_SHELF = 2

    @property
    def label(self) -> str:
        return {"PEQ": "PEQ", "LOW_SHELF": "Low shelf", "HIGH_SHELF": "High shelf"}[self.name]


class FirMode(IntEnum):
    OFF = 0
    LOW_PASS = 1
    HIGH_PASS = 2
    BAND_PASS = 3
    BAND_STOP = 4

    @property
    def label(self) -> str:
        return self.name.replace("_", " ").capitalize()


class FirWindow(IntEnum):
    BLACKMAN = 0
    HAMMING = 1
    HANNING = 2
    RECTANGULAR = 3
    SINE = 4
    TUKEY = 5
    TRIANGULAR = 6
    KAISER = 7

    @property
    def label(self) -> str:
        return self.name.capitalize()

    @property
    def fixed_min_db(self) -> int | None:
        """Attenuation the original program fills in; only Kaiser is adjustable."""
        return _FIXED_MIN_DB.get(self)


_FIXED_MIN_DB = {
    FirWindow.BLACKMAN: 74, FirWindow.HAMMING: 51, FirWindow.HANNING: 44,
    FirWindow.RECTANGULAR: 21, FirWindow.SINE: 34, FirWindow.TUKEY: 22, FirWindow.TRIANGULAR: 25,
}
KAISER_DEFAULT_MIN_DB = 80


# --- encoding helpers ---------------------------------------------------------


def _clamp(value: float, limits: tuple[float, float]) -> float:
    low, high = limits
    return min(max(value, low), high)


def _u16(value: int) -> bytes:
    return value.to_bytes(2, "big")


def _frequency(hz: float) -> bytes:
    return _u16(round(_clamp(hz, FREQUENCY_HZ_RANGE)))


def _padded_text(text: str, size: int, what: str) -> bytes:
    """Encode a name for a fixed-size field; the amplifier stores exactly ``size`` bytes."""
    data = text.encode("utf-8")
    if len(data) > size:
        raise ValueError(f"{what} is longer than {size} bytes")
    return data.ljust(size, b"\x00")


# --- level, mute, polarity, delay ---------------------------------------------


def level(channel: Channel, db: float | None) -> bytes:
    """Channel volume; ``None`` turns the channel fully down."""
    raw = LEVEL_OFF_RAW if db is None else round(_clamp(db, LEVEL_DB_RANGE) * TENTHS) + LEVEL_OFFSET
    return bytes([_LEVEL]) + channel.address + _u16(raw)


def mute(channel: Channel, muted: bool) -> bytes:
    return bytes([_MUTE]) + channel.address + bytes([MUTED if muted else 0])


def polarity(channel: Channel, inverted: bool) -> bytes:
    """Polarity as the original program labels it: 180 degrees = 0, 0 degrees = 1."""
    value = POLARITY_INVERTED if inverted else 1 - POLARITY_INVERTED
    return bytes([_POLARITY]) + channel.address + bytes([value])


def delay(channel: Channel, milliseconds: float) -> bytes:
    """Delay in 0.1 ms steps; inputs carry one byte, outputs two."""
    if not milliseconds >= 0:
        raise ValueError(f"Delay must not be negative: {milliseconds} ms")
    raw = round(min(milliseconds, channel.delay_ms_max) * TENTHS)
    value = _u16(raw) if channel.is_output else bytes([raw])
    return bytes([_DELAY]) + channel.address + value


def delay_ms_for_distance(metres: float, celsius: float = 20.0) -> float:
    """Time sound needs to travel a distance in air of the given temperature."""
    return metres / (SPEED_OF_SOUND_AT_0_C + SPEED_OF_SOUND_PER_KELVIN * celsius) * 1000


# --- crossover and parametric EQ ----------------------------------------------


def _eq(command: EqCommand, channel: Channel, data: bytes) -> bytes:
    return bytes([_EQ, command]) + channel.address + data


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
    gain_raw = round((_clamp(gain_db, PEQ_GAIN_DB_RANGE) + PEQ_GAIN_OFFSET_DB) * TENTHS)
    q_raw = round(_clamp(q, PEQ_Q_RANGE) * TENTHS)
    return _eq(EqCommand.BAND, channel, bytes([band, kind, gain_raw, q_raw]) + _frequency(hz))


def peq_band_bypass(channel: Channel, band: int, bypassed: bool) -> bytes:
    """Switch one band off. The amplifier does not report this switch when read."""
    _check_band(channel, band)
    return _eq(EqCommand.BAND_BYPASS, channel, bytes([band, bypassed]))


def _check_band(channel: Channel, band: int) -> None:
    if not 0 <= band < channel.peq_band_count:
        raise ValueError(f"{channel.name} has no PEQ band {band + 1}")


# --- dynamics -----------------------------------------------------------------


def _dynamics(group: int, command: IntEnum, channel: Channel, value: float,
              limits: tuple[int, int], offset: int = 0) -> bytes:
    raw = round(_clamp(value, limits)) + offset
    return bytes([group, command]) + channel.address + bytes([raw])


def compressor(channel: Channel, enabled: bool, threshold_db: float, ratio: int,
               attack_ms: int, release_ms: int) -> list[bytes]:
    """All compressor settings. ``ratio`` is the original's 0..100 slider value;
    what the amplifier makes of it is not known."""
    return [
        _dynamics(_COMPRESSOR, CompressorCommand.THRESHOLD, channel, threshold_db,
                  COMPRESSOR_THRESHOLD_DB_RANGE, COMPRESSOR_THRESHOLD_OFFSET_DB),
        _dynamics(_COMPRESSOR, CompressorCommand.RATIO, channel, ratio, COMPRESSOR_RATIO_RANGE),
        _dynamics(_COMPRESSOR, CompressorCommand.ATTACK, channel, attack_ms, TIME_MS_RANGE),
        _dynamics(_COMPRESSOR, CompressorCommand.RELEASE, channel, release_ms, TIME_MS_RANGE),
        _dynamics(_COMPRESSOR, CompressorCommand.ENABLE, channel, enabled, (0, 1)),
    ]


def noise_gate(channel: Channel, enabled: bool, threshold_db: float,
               attack_ms: int, release_ms: int) -> list[bytes]:
    return [
        _dynamics(_GATE, GateCommand.THRESHOLD, channel, threshold_db,
                  GATE_THRESHOLD_DB_RANGE, GATE_THRESHOLD_OFFSET_DB),
        _dynamics(_GATE, GateCommand.ATTACK, channel, attack_ms, TIME_MS_RANGE),
        _dynamics(_GATE, GateCommand.RELEASE, channel, release_ms, TIME_MS_RANGE),
        _dynamics(_GATE, GateCommand.ENABLE, channel, enabled, (0, 1)),
    ]


# --- signal source ------------------------------------------------------------


def signal_source(channel: Channel, sine: bool) -> list[bytes]:
    """Feed an input from its socket or from the amplifier's sine generator.

    Like the original, switching to the generator also sets the input's level
    to -50 dB, after the switch.
    """
    if channel.is_output:
        raise ValueError("Only inputs have a signal source")
    switch = bytes([_SOURCE]) + channel.address + bytes([SOURCE_SINE if sine else SOURCE_ANALOG])
    return [switch, level(channel, SINE_LEVEL_DB)] if sine else [switch]


# --- routing ------------------------------------------------------------------


def matrix_route(source: Channel, destination: Channel, connected: bool) -> bytes:
    """Feed an input into an output (the original's "Matrix" page)."""
    if source.is_output or not destination.is_output:
        raise ValueError("A route goes from an input to an output")
    return bytes([_MATRIX]) + source.address + destination.address + bytes([connected])


# --- FIR ----------------------------------------------------------------------


def fir_settings(channel: Channel, mode: FirMode, taps: int, window: FirWindow,
                 low_hz: float, high_hz: float, min_db: int, bypassed: bool) -> bytes:
    """FIR design parameters of an output; the amplifier is assumed to design the filter."""
    _check_fir_channel(channel)
    if taps not in FIR_TAP_COUNTS:
        raise ValueError(f"{taps} is not a valid FIR tap count")
    attenuation = window.fixed_min_db or round(_clamp(min_db, FIR_MIN_DB_RANGE))
    record = (
        bytes([mode | (FIR_BYPASS_BIT if bypassed else 0)]) + _u16(taps) + bytes([window])
        + _frequency(low_hz) + _frequency(high_hz) + bytes([attenuation])
    )
    return _FIR_SETTINGS + channel.address + record


def fir_bypass(channel: Channel, bypassed: bool) -> bytes:
    _check_fir_channel(channel)
    return bytes([_FIR_BYPASS]) + channel.address + bytes([0x7F if bypassed else 0])


def _check_fir_channel(channel: Channel) -> None:
    if not channel.is_output:
        raise ValueError("Only outputs have a FIR filter")


# --- presets and device -------------------------------------------------------


def _check_preset(number: int) -> None:
    if not 1 <= number <= PRESET_COUNT:
        raise ValueError(f"Preset number must be 1 ... {PRESET_COUNT}")


def preset_recall(number: int) -> bytes:
    _check_preset(number)
    return bytes([_PRESET, PresetCommand.RECALL, number])


def preset_store(number: int) -> bytes:
    _check_preset(number)
    return bytes([_PRESET, PresetCommand.STORE, number])


def preset_name(number: int, name: str) -> bytes:
    _check_preset(number)
    return bytes([_PRESET_NAME, number]) + _padded_text(name, PRESET_NAME_BYTES, "Preset name")


def factory_reset() -> bytes:
    return _FACTORY_RESET


def device_name(device_number: int, name: str) -> bytes:
    """Rename the amplifier; restricted to printable ASCII so it reads back unchanged."""
    if not name.isascii() or not name.isprintable():
        raise ValueError("Device name may only contain printable ASCII characters")
    return bytes([_DEVICE_NAME, device_number]) + _padded_text(name, DEVICE_NAME_BYTES, "Device name")
