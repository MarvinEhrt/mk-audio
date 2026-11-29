"""Builds a settings dump with known contents, laid out as the amplifier sends it."""

DEVICE_NAME = "FOH-L"
PRESET_NAMES = ["Rock", "Speech", "", "", "", "", "", "Käse"]


def _u16(value: int) -> bytes:
    return value.to_bytes(2, "big")


def _common(level_raw: int, band_count: int) -> bytes:
    return (
        _u16(level_raw) + bytes([0x7F])              # level, muted
        + _u16(80) + _u16(16000) + bytes([9, 19, 1])  # HP 80 Hz, LP 16 kHz, LR24, BW48, EQ bypass
        + bytes([120 + band for band in range(band_count)])        # gains: 0.0, 0.1, ... dB
        + bytes([30] * band_count)                                 # Q 3.0
        + b"".join(_u16(100 * (band + 1)) for band in range(band_count))
        + bytes([band % 3 for band in range(band_count)])          # types
    )


def input_block() -> bytes:
    # gate: threshold -80 dB, attack 5, release 100, enabled; delay 2.5 ms; switch; polarity 1; source
    return _common(700, 7) + bytes([55, 5, 100, 1, 25, 0, 1, 0])


def output_block() -> bytes:
    return (
        _common(650, 15)
        + bytes([70, 40, 10, 50, 1])          # compressor: -20 dB, ratio 40, 10 ms, 50 ms, enabled
        + _u16(123) + bytes([0, 0])           # delay 12.3 ms, switch, polarity 0 (= 180 degrees)
        + bytes([1, 0])                       # fed by In A only
        + _u16(100) + _u16(8000) + _u16(512)  # FIR low, high, taps
        + bytes([7, 0x80 | 3, 60])            # Kaiser, band pass + bypassed, 60 dB
    )


def build() -> bytes:
    dump = input_block() * 2 + output_block() * 2
    assert len(dump) == 0x13C
    dump += bytes([2, 1, 0, 0, 0, 0, 0])                       # preset 2, language, link flags
    dump += DEVICE_NAME.encode().ljust(10, b"\x00") + bytes(7)
    assert len(dump) == 0x154
    dump += b"".join(name.encode("utf-8").ljust(20, b"\x00") for name in PRESET_NAMES)
    return dump
