"""Settings as a CSV table, for documentation and spreadsheets.

One row per value: channel, group, item, parameter, value, unit.

``item`` says which of several like things a row is about: the EQ band or
preset number, the crossover filter ("high pass"), the routing source
("In A"). Where the user interface shows a name and a number in one field,
the table has one row for each: a crossover is written as family
("Linkwitz") and slope (24, dB/oct), a preset as its number and its name.

The table is meant to be read by people and spreadsheets; loading settings
back in uses the JSON file (``settings.py``).
"""

from __future__ import annotations

import csv
from collections.abc import Iterator
from enum import IntEnum

from .commands import CHANNELS, CrossoverType, FirMode, FirWindow, PeqType
from .settings import ChannelSettings, DeviceSettings

HEADER = ("channel", "group", "item", "parameter", "value", "unit")
Row = tuple[str, str, str, str, object, str]

_DEVICE = "Device"


def export_file(path: str, settings: DeviceSettings) -> None:
    # utf-8-sig: spreadsheet programs then recognise the encoding of names with umlauts.
    with open(path, "w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(HEADER)
        writer.writerows(rows(settings))


def rows(settings: DeviceSettings) -> Iterator[Row]:
    yield _DEVICE, "Amplifier", "", "name", settings.device_name, ""
    yield _DEVICE, "Presets", "", "active preset", settings.current_preset or "", ""
    for number, name in enumerate(settings.preset_names, start=1):
        yield _DEVICE, "Presets", str(number), "name", name, ""
    for channel, values in zip(CHANNELS, settings.channels):
        for group, item, parameter, value, unit in _channel_rows(values):
            yield channel.name, group, item, parameter, value, unit


def _channel_rows(values: ChannelSettings) -> Iterator[tuple[str, str, str, object, str]]:
    yield "Level", "", "volume", "off" if values.level_db is None else values.level_db, "dB"
    yield "Level", "", "muted", _yes_no(values.muted), ""
    yield "Level", "", "polarity", 180 if values.inverted else 0, "deg"
    yield "Level", "", "delay", values.delay_ms, "ms"
    for name, crossover in (("high pass", values.high_pass), ("low pass", values.low_pass)):
        family, slope = _family_and_slope(crossover.kind)
        yield "Crossover", name, "family", family, ""
        yield "Crossover", name, "slope", slope, "dB/oct"
        yield "Crossover", name, "frequency", crossover.frequency_hz, "Hz"
    yield "EQ", "", "bypassed", _yes_no(values.eq_bypassed), ""
    for number, band in enumerate(values.bands, start=1):
        yield "EQ", str(number), "type", _name(PeqType, band.kind), ""
        yield "EQ", str(number), "frequency", band.frequency_hz, "Hz"
        yield "EQ", str(number), "gain", band.gain_db, "dB"
        yield "EQ", str(number), "Q", band.q, ""
        yield "EQ", str(number), "bypassed", _yes_no(band.bypassed), ""
    if values.gate is not None:
        yield "Noise gate", "", "enabled", _yes_no(values.gate.enabled), ""
        yield "Noise gate", "", "threshold", values.gate.threshold_db, "dB"
        yield "Noise gate", "", "attack", values.gate.attack_ms, "ms"
        yield "Noise gate", "", "release", values.gate.release_ms, "ms"
    if values.compressor is not None:
        yield "Compressor", "", "enabled", _yes_no(values.compressor.enabled), ""
        yield "Compressor", "", "threshold", values.compressor.threshold_db, "dB"
        yield "Compressor", "", "ratio", values.compressor.ratio, "0-100"
        yield "Compressor", "", "attack", values.compressor.attack_ms, "ms"
        yield "Compressor", "", "release", values.compressor.release_ms, "ms"
    if values.fir is not None:
        yield "FIR", "", "type", _name(FirMode, values.fir.mode), ""
        yield "FIR", "", "taps", values.fir.taps, ""
        yield "FIR", "", "window", _name(FirWindow, values.fir.window), ""
        yield "FIR", "", "low frequency", values.fir.low_hz, "Hz"
        yield "FIR", "", "high frequency", values.fir.high_hz, "Hz"
        yield "FIR", "", "minimum attenuation", values.fir.min_db, "dB"
        yield "FIR", "", "bypassed", _yes_no(values.fir.bypassed), ""
    for source, connected in zip(CHANNELS, values.fed_by_inputs or []):
        yield "Routing", source.name, "connected", _yes_no(connected), ""


def _yes_no(value: bool) -> str:
    return "yes" if value else "no"


def _family_and_slope(raw: int) -> tuple[str, object]:
    """A crossover type as two values; the slope is empty for bypass and unknown types."""
    if raw not in set(CrossoverType):
        return f"unknown ({raw})", ""
    kind = CrossoverType(raw)
    return kind.family, kind.slope_db_per_octave if kind.slope_db_per_octave is not None else ""


def _name(choices: type[IntEnum], raw: int) -> str:
    """The label of a selector value; values this tool does not know stay numbers."""
    return choices(raw).label if raw in set(choices) else f"unknown ({raw})"
