"""The amplifier's settings as plain data, and the decoder for its settings dump.

After connecting, the amplifier sends all settings in one block
(``F2 00 <dump>``). The layout was read from the dump parser of MK-Audio.exe
(0x00D31370). Selector fields (filter types, FIR mode, ...) are kept as the raw
numbers found on the wire so that values this tool does not know survive a
round trip unchanged.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from typing import Any, get_args, get_origin, get_type_hints

from . import commands
from .commands import CHANNELS, INPUT_PEQ_BANDS, OUTPUT_PEQ_BANDS, PRESET_COUNT, TENTHS

MINIMUM_DUMP_LENGTH = 0x154  # everything up to and including the device name block

_INPUT_BLOCK_LENGTH = 53
_OUTPUT_BLOCK_LENGTH = 105
_OUTPUT_BLOCKS_START = 2 * _INPUT_BLOCK_LENGTH
_PRESET_NUMBER_OFFSET = 0x13C
_DEVICE_NAME_OFFSET = 0x143
_PRESET_NAMES_OFFSET = 0x154
_FILE_FORMAT = "mk-audio-settings/2"
_OLDER_FILE_FORMATS = ("mk-audio-settings/1",)


@dataclass
class Crossover:
    kind: int = commands.CrossoverType.BYPASS
    frequency_hz: int = 20


@dataclass
class PeqBand:
    kind: int = commands.PeqType.PEQ
    frequency_hz: int = 1000
    gain_db: float = 0.0
    q: float = commands.DEFAULT_PEQ_Q
    bypassed: bool = False  # not reported by the amplifier; False after reading its settings


@dataclass
class NoiseGate:
    enabled: bool = False
    threshold_db: int = commands.GATE_THRESHOLD_DB_RANGE[0]
    attack_ms: int = 0
    release_ms: int = 0


@dataclass
class Compressor:
    enabled: bool = False
    threshold_db: int = 0
    ratio: int = 0
    attack_ms: int = 0
    release_ms: int = 0


@dataclass
class Fir:
    mode: int = commands.FirMode.OFF
    taps: int = commands.FIR_TAP_COUNTS[0]
    window: int = commands.FirWindow.BLACKMAN
    low_hz: int = 20
    high_hz: int = 20000
    min_db: int = commands.KAISER_DEFAULT_MIN_DB
    bypassed: bool = False


@dataclass
class ChannelSettings:
    level_db: float | None = 0.0  # None = fully down
    muted: bool = False
    inverted: bool = False
    delay_ms: float = 0.0
    high_pass: Crossover = field(default_factory=Crossover)
    low_pass: Crossover = field(default_factory=lambda: Crossover(frequency_hz=20000))
    eq_bypassed: bool = False
    bands: list[PeqBand] = field(default_factory=list)
    # Inputs only:
    gate: NoiseGate | None = None
    sine_source: bool | None = None  # built-in sine generator instead of the analogue input
    # Outputs only:
    compressor: Compressor | None = None
    fir: Fir | None = None
    fed_by_inputs: list[bool] | None = None  # routing matrix: [from In A, from In B]


@dataclass
class DeviceSettings:
    channels: list[ChannelSettings] = field(default_factory=list)
    device_name: str = ""
    current_preset: int = 0  # 1-based; 0 = none reported
    preset_names: list[str] = field(default_factory=lambda: [""] * PRESET_COUNT)


def default_channel_settings(channel: commands.Channel) -> ChannelSettings:
    """Neutral starting values for a channel (nothing here comes from an amplifier)."""
    if channel.is_output:
        frequencies = commands.DEFAULT_OUTPUT_PEQ_FREQUENCIES_HZ
        return ChannelSettings(
            bands=[PeqBand(frequency_hz=hz) for hz in frequencies],
            compressor=Compressor(), fir=Fir(), fed_by_inputs=[False, False],
        )
    frequencies = commands.DEFAULT_INPUT_PEQ_FREQUENCIES_HZ
    return ChannelSettings(bands=[PeqBand(frequency_hz=hz) for hz in frequencies], gate=NoiseGate(),
                           sine_source=False)


def default_device_settings() -> DeviceSettings:
    return DeviceSettings(channels=[default_channel_settings(channel) for channel in CHANNELS])


# --- dump decoding ------------------------------------------------------------


class _Reader:
    """Sequential access to the bytes of one block."""

    def __init__(self, data: bytes) -> None:
        self._data = data
        self._position = 0

    def u8(self) -> int:
        value = self._data[self._position]
        self._position += 1
        return value

    def u16(self) -> int:
        value = int.from_bytes(self._data[self._position : self._position + 2], "big")
        self._position += 2
        return value

    def u8s(self, count: int) -> list[int]:
        return [self.u8() for _ in range(count)]

    def u16s(self, count: int) -> list[int]:
        return [self.u16() for _ in range(count)]


def parse_dump(dump: bytes) -> DeviceSettings:
    """Decode the block that follows ``F2 00`` in the amplifier's settings reply."""
    if len(dump) < MINIMUM_DUMP_LENGTH:
        raise ValueError(f"Settings dump too short: {len(dump)} bytes, need {MINIMUM_DUMP_LENGTH}")
    channels = [
        _parse_input(dump[index * _INPUT_BLOCK_LENGTH :][:_INPUT_BLOCK_LENGTH])
        for index in range(len(commands.INPUTS))
    ] + [
        _parse_output(dump[_OUTPUT_BLOCKS_START + index * _OUTPUT_BLOCK_LENGTH :][:_OUTPUT_BLOCK_LENGTH])
        for index in range(len(commands.OUTPUTS))
    ]
    name_bytes = dump[_DEVICE_NAME_OFFSET : _DEVICE_NAME_OFFSET + commands.DEVICE_NAME_BYTES]
    return DeviceSettings(
        channels=channels,
        device_name=_text(name_bytes, "latin-1"),
        current_preset=dump[_PRESET_NUMBER_OFFSET],
        preset_names=_parse_preset_names(dump),
    )


def _parse_common(reader: _Reader, band_count: int) -> ChannelSettings:
    """The part both block types start with: level, crossover and EQ bands."""
    level_raw = reader.u16()
    settings = ChannelSettings(
        level_db=None if level_raw == commands.LEVEL_OFF_RAW
        else (level_raw - commands.LEVEL_OFFSET) / TENTHS,
        muted=reader.u8() == commands.MUTED,
    )
    high_hz, low_hz = reader.u16(), reader.u16()
    settings.high_pass = Crossover(reader.u8(), high_hz)
    settings.low_pass = Crossover(reader.u8(), low_hz)
    settings.eq_bypassed = reader.u8() != 0
    gains, qs = reader.u8s(band_count), reader.u8s(band_count)
    frequencies, kinds = reader.u16s(band_count), reader.u8s(band_count)
    settings.bands = [
        PeqBand(kind, hz, (gain - commands.PEQ_GAIN_OFFSET_DB * TENTHS) / TENTHS, q / TENTHS)
        for kind, hz, gain, q in zip(kinds, frequencies, gains, qs)
    ]
    return settings


def _parse_input(block: bytes) -> ChannelSettings:
    reader = _Reader(block)
    settings = _parse_common(reader, INPUT_PEQ_BANDS)
    threshold, attack, release, enabled = reader.u8s(4)
    settings.gate = NoiseGate(enabled != 0, threshold - commands.GATE_THRESHOLD_OFFSET_DB, attack, release)
    settings.delay_ms = reader.u8() / TENTHS
    reader.u8()  # "delay switch": meaning unknown
    settings.inverted = reader.u8() == commands.POLARITY_INVERTED
    settings.sine_source = reader.u8() == commands.SOURCE_SINE
    return settings


def _parse_output(block: bytes) -> ChannelSettings:
    reader = _Reader(block)
    settings = _parse_common(reader, OUTPUT_PEQ_BANDS)
    threshold, ratio, attack, release, enabled = reader.u8s(5)
    settings.compressor = Compressor(
        enabled != 0, threshold - commands.COMPRESSOR_THRESHOLD_OFFSET_DB, ratio, attack, release
    )
    settings.delay_ms = reader.u16() / TENTHS
    reader.u8()  # "delay switch": meaning unknown
    settings.inverted = reader.u8() == commands.POLARITY_INVERTED
    settings.fed_by_inputs = [reader.u8() == 1, reader.u8() == 1]
    low_hz, high_hz, taps, window, mode, min_db = (
        reader.u16(), reader.u16(), reader.u16(), reader.u8(), reader.u8(), reader.u8()
    )
    settings.fir = Fir(
        mode=mode & ~commands.FIR_BYPASS_BIT, taps=taps, window=window, low_hz=low_hz,
        high_hz=high_hz, min_db=min_db, bypassed=bool(mode & commands.FIR_BYPASS_BIT),
    )
    return settings


def _parse_preset_names(dump: bytes) -> list[str]:
    names = []
    for index in range(PRESET_COUNT):
        start = _PRESET_NAMES_OFFSET + index * commands.PRESET_NAME_BYTES
        end = start + commands.PRESET_NAME_BYTES
        names.append(_text(dump[start:end], "utf-8") if end <= len(dump) else "")
    return names


def _text(data: bytes, encoding: str) -> str:
    return data.split(b"\x00", 1)[0].decode(encoding, errors="replace").strip()


# --- settings files -----------------------------------------------------------


def save_file(path: str, settings: DeviceSettings) -> None:
    """Write settings as JSON (this tool's own format, not the original's .dr)."""
    with open(path, "w", encoding="utf-8") as file:
        json.dump({"format": _FILE_FORMAT, "settings": asdict(settings)}, file, indent=2)


def load_file(path: str) -> DeviceSettings:
    """Read a settings file; raises ValueError unless it is complete and well-formed."""
    try:
        with open(path, encoding="utf-8") as file:
            document = json.load(file)
        if not isinstance(document, dict) or document.get("format") not in (_FILE_FORMAT, *_OLDER_FILE_FORMATS):
            raise ValueError("Not a settings file written by this tool")
        if document["format"] in _OLDER_FILE_FORMATS:
            _add_fields_of_format_2(document.get("settings"))
        settings = _from_plain(DeviceSettings, document.get("settings"), "settings")
    except (RecursionError, UnicodeDecodeError) as error:
        raise ValueError(f"Settings file is damaged: {error}") from error
    _check_structure(settings)
    return settings


def _add_fields_of_format_2(plain: Any) -> None:
    """Format 1 had no per-band bypass and no signal source; add their neutral values."""
    channels = plain.get("channels") if isinstance(plain, dict) else None
    for channel in channels if isinstance(channels, list) else []:
        if not isinstance(channel, dict):
            continue
        channel.setdefault("sine_source", False if channel.get("gate") is not None else None)
        bands = channel.get("bands")
        for band in bands if isinstance(bands, list) else []:
            if isinstance(band, dict):
                band.setdefault("bypassed", False)


def _from_plain(kind: Any, value: Any, where: str) -> Any:
    """Rebuild dataclasses from the plain dicts and lists ``asdict`` produced,
    checking every value against the type the dataclass declares."""
    options = get_args(kind) if get_origin(kind) is not list else ()
    if type(None) in options:
        if value is None:
            return None
        kind = next(option for option in options if option is not type(None))
    if is_dataclass(kind):
        if not isinstance(value, dict):
            raise ValueError(f"{where}: expected an object")
        hints = get_type_hints(kind)
        missing = [f.name for f in fields(kind) if f.name not in value]
        if missing:
            raise ValueError(f"{where}: missing {', '.join(missing)}")
        return kind(**{f.name: _from_plain(hints[f.name], value[f.name], f"{where}.{f.name}")
                       for f in fields(kind)})
    if get_origin(kind) is list:
        if not isinstance(value, list):
            raise ValueError(f"{where}: expected a list")
        (item_kind,) = get_args(kind)
        return [_from_plain(item_kind, item, f"{where}[{index}]") for index, item in enumerate(value)]
    accepted = (int, float) if kind is float else kind
    if isinstance(value, bool) != (kind is bool) or not isinstance(value, accepted) or value != value:
        raise ValueError(f"{where}: expected {kind.__name__}")
    return value


def _check_structure(settings: DeviceSettings) -> None:
    """Every channel must carry exactly the parts its kind of channel has."""
    if len(settings.channels) != len(CHANNELS) or len(settings.preset_names) != PRESET_COUNT:
        raise ValueError("Settings file must describe four channels and eight presets")
    for channel, values in zip(CHANNELS, settings.channels):
        output_parts = (values.compressor, values.fir, values.fed_by_inputs)
        complete = (
            len(values.bands) == channel.peq_band_count
            and (values.gate is None) == channel.is_output
            and (values.sine_source is None) == channel.is_output
            and all((part is not None) == channel.is_output for part in output_parts)
            and (values.fed_by_inputs is None or len(values.fed_by_inputs) == len(commands.INPUTS))
        )
        if not complete:
            raise ValueError(f"Settings file: {channel.name} is incomplete or of the wrong kind")
