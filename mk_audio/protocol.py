"""Wire protocol of the MK-Audio / KA-1800 DSP amplifier (serial link).

Recovered by static analysis of MK-Audio.exe V1.0.0.0; nothing in here has
been confirmed against real hardware yet.

Frame layout (host -> device), from the frame wrapper at 0x00D3BAC0:

    AD 21 56 | seq | len_hi len_lo | payload ... | checksum

    seq       0 for fire-and-forget frames, otherwise a counter cycling 1..201
    len       big endian, len(payload) + 1 (the checksum byte is counted)
    checksum  low byte of the sum of all payload bytes

For a frame with seq != 0 the program waits for a reply starting with
``FD 32 E2 seq``. Replies use the same layout with the ``FD 32 E2`` marker;
the program reads the sender's 12-byte device ID at offset 6 and the command
byte at offset 18, i.e. the payload is ``device_id + command + data``.
A reply with length 0 (``FD 32 E2 seq 00 00``) is a bare acknowledgement and
has neither payload nor checksum.

The amplifier also sends frames with the host marker ``AD 21 56`` (seen on
hardware: its answer to the device query). When such a frame carries a
sequence number, the original program acknowledges it with
``FD 32 E2 seq 00 0E <device id> 00 00``.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

BAUD_RATE = 115200

HEADER_LENGTH = 6  # start marker (3) + sequence (1) + length (2)
MAX_SEQUENCE = 201
DEVICE_ID_LENGTH = 12

# Payloads the original program sends right after opening the port (0x00749600).
SCAN_PAYLOAD = bytes([0xFF, 0xFF]) + bytes([0xFF] * 10)
QUERY_PAYLOAD = bytes([0xFF, 0xEC])
SCAN_TO_QUERY_DELAY_S = 0.5


class Direction(Enum):
    """Who sent a frame; each direction has its own start marker."""

    TO_DEVICE = bytes([0xAD, 0x21, 0x56])
    FROM_DEVICE = bytes([0xFD, 0x32, 0xE2])


@dataclass(frozen=True)
class Frame:
    direction: Direction
    sequence: int
    payload: bytes
    is_bare_ack: bool = False

    def encode(self) -> bytes:
        if not 0 <= self.sequence <= 0xFF:
            raise ValueError(f"sequence out of range: {self.sequence}")
        if self.is_bare_ack:
            return self.direction.value + bytes([self.sequence, 0, 0])
        length = len(self.payload) + 1
        if length > 0xFFFF:
            raise ValueError(f"payload too long: {len(self.payload)} bytes")
        return (
            self.direction.value
            + bytes([self.sequence])
            + length.to_bytes(2, "big")
            + self.payload
            + bytes([checksum(self.payload)])
        )


def checksum(payload: bytes) -> int:
    return sum(payload) & 0xFF


class SequenceCounter:
    """Sequence numbers for frames that expect an acknowledgement (1..201)."""

    def __init__(self) -> None:
        self._last = 0

    def next(self) -> int:
        self._last = self._last + 1 if self._last < MAX_SEQUENCE else 1
        return self._last


class FrameDecoder:
    """Incremental decoder: feed it received bytes, get frames and stray bytes.

    Yields ``Frame`` objects for well-formed frames and ``bytes`` objects for
    data that could not be parsed, so nothing received is ever hidden.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, data: bytes) -> list[Frame | bytes]:
        self._buffer.extend(data)
        results: list[Frame | bytes] = []
        while self._buffer:
            start, direction = self._find_marker()
            if direction is None:
                # Keep a possible partial marker at the end of the buffer.
                keep = min(len(self._buffer), 2)
                garbage = bytes(self._buffer[: len(self._buffer) - keep])
                if garbage:
                    results.append(garbage)
                    del self._buffer[: len(garbage)]
                break
            if start > 0:
                results.append(bytes(self._buffer[:start]))
                del self._buffer[:start]
            if len(self._buffer) < HEADER_LENGTH:
                break
            length = int.from_bytes(self._buffer[4:6], "big")
            frame_end = HEADER_LENGTH + length
            if length == 0:
                results.append(Frame(direction, self._buffer[3], b"", is_bare_ack=True))
                del self._buffer[:HEADER_LENGTH]
                continue
            if len(self._buffer) < frame_end:
                break
            payload = bytes(self._buffer[HEADER_LENGTH : frame_end - 1])
            if self._buffer[frame_end - 1] != checksum(payload):
                # Not a real frame start: emit the marker as stray data and resync.
                results.append(self._take(len(direction.value)))
                continue
            results.append(Frame(direction, self._buffer[3], payload))
            del self._buffer[:frame_end]
        return results

    def flush(self) -> bytes:
        """Return and discard whatever is still buffered (e.g. on timeout)."""
        return self._take(len(self._buffer))

    def _take(self, count: int) -> bytes:
        taken = bytes(self._buffer[:count])
        del self._buffer[:count]
        return taken

    def _find_marker(self) -> tuple[int, Direction | None]:
        best: tuple[int, Direction | None] = (-1, None)
        for direction in Direction:
            index = self._buffer.find(direction.value)
            if index != -1 and (best[1] is None or index < best[0]):
                best = (index, direction)
        return best


def parse_hex(text: str) -> bytes:
    """Parse user input such as ``FF EC``, ``ff,ec`` or ``0xFF 0xEC``."""
    cleaned = text.replace(",", " ").replace("0x", " ").replace("0X", " ")
    return bytes.fromhex("".join(cleaned.split()))


def format_hex(data: bytes) -> str:
    return data.hex(" ").upper()


def acknowledgement_for(frame: Frame) -> bytes:
    """What the original answers to an ``AD 21 56`` frame from the amplifier.

    The two trailing bytes are literal zeros in the original, not a checksum,
    so this is returned as raw bytes rather than as a ``Frame``.
    """
    device_id = frame.payload[:DEVICE_ID_LENGTH]
    length = (len(device_id) + 2).to_bytes(2, "big")
    return Direction.FROM_DEVICE.value + bytes([frame.sequence]) + length + device_id + bytes(2)


def describe(frame: Frame, incoming: bool) -> str:
    """One log line; the arrow shows who sent the frame, whatever marker it carries."""
    arrow = "<-" if incoming else "->"
    expected = Direction.FROM_DEVICE if incoming else Direction.TO_DEVICE
    marker = "" if frame.direction is expected else f"  [{format_hex(frame.direction.value)}]"
    if frame.is_bare_ack:
        return f"{arrow} seq={frame.sequence:3d} ack{marker}"
    return f"{arrow} seq={frame.sequence:3d} len={len(frame.payload):3d}  {format_hex(frame.payload)}{marker}"
