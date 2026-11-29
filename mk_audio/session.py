"""A connection to one amplifier: handshake, addressing and paced sending.

Mirrors what MK-Audio.exe does on its serial link:

1. After opening the port it broadcasts a scan and a device query.
2. The amplifier answers with its 12-byte ID followed by ``EC``.
3. The program then sends ``F1 7F``, ``F5 00`` and ``FF FB`` to that device;
   the amplifier replies with its current settings, ending with ``F2 00``,
   which the program answers with ``F5 7F``.
4. Every later command is prefixed with the device ID.

The meaning of the individual handshake commands is not known; the sequence
is replayed as observed in the binary.
"""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import Enum

from . import protocol
from .protocol import DEVICE_ID_LENGTH, Direction, Frame
from .transport import SerialLink

ACK_TIMEOUT_S = 0.5
FRAME_GAP_S = 0.03

_DEVICE_ANNOUNCE = 0xEC
_SETTINGS_REPLY = 0xF2
_DEVICE_NUMBER = 1  # the original numbers discovered devices from 1

_HANDSHAKE = (bytes([0xF1, 0x7F]), bytes([0xF5, 0x00]), bytes([0xFF, 0xFB]))
_SETTINGS_RECEIVED = bytes([0xF5, 0x7F])


class EventKind(Enum):
    SENT = "tx"
    RECEIVED = "rx"
    UNPARSED = "raw"
    INFO = "info"
    DEVICE_FOUND = "device"
    PORT_ERROR = "error"


@dataclass(frozen=True)
class Event:
    kind: EventKind
    text: str


@dataclass(frozen=True)
class _Outgoing:
    payload: bytes
    expect_ack: bool


class AmplifierSession:
    """Owns the serial link. ``on_event`` is called from background threads."""

    def __init__(self, device_path: str, on_event: Callable[[Event], None]) -> None:
        self._on_event = on_event
        self._device_id: bytes | None = None
        self._outbox: queue.Queue[_Outgoing | None] = queue.Queue()
        self._ack_received = threading.Event()
        self._awaited_sequence: int | None = None
        self._link = SerialLink(device_path, self._handle_received, self._handle_port_error)
        self._sender = threading.Thread(target=self._send_loop, daemon=True)
        self._sender.start()

    @property
    def device_id(self) -> bytes | None:
        return self._device_id

    def scan(self) -> None:
        """Look for an amplifier; the reply arrives as a DEVICE_FOUND event."""
        self._outbox.put(_Outgoing(protocol.SCAN_PAYLOAD, expect_ack=False))
        threading.Timer(
            protocol.SCAN_TO_QUERY_DELAY_S,
            lambda: self._outbox.put(_Outgoing(protocol.QUERY_PAYLOAD, expect_ack=False)),
        ).start()

    def send_commands(self, bodies: Iterable[bytes]) -> None:
        """Queue parameter commands for the discovered amplifier."""
        if self._device_id is None:
            raise RuntimeError("No amplifier found yet - run a scan first")
        for body in bodies:
            self._outbox.put(_Outgoing(self._device_id + body, expect_ack=True))

    def send_raw(self, payload: bytes, expect_ack: bool) -> None:
        """Queue a payload exactly as given (no device ID is added)."""
        self._outbox.put(_Outgoing(payload, expect_ack))

    def close(self) -> None:
        self._outbox.put(None)
        self._link.close()

    # --- sending (sender thread) ---------------------------------------------

    def _send_loop(self) -> None:
        while (item := self._outbox.get()) is not None:
            self._ack_received.clear()
            try:
                frame = self._link.send(item.payload, item.expect_ack)
            except OSError as error:
                self._on_event(Event(EventKind.PORT_ERROR, str(error)))
                return
            self._on_event(Event(EventKind.SENT, protocol.describe(frame)))
            if item.expect_ack:
                self._awaited_sequence = frame.sequence
                if not self._ack_received.wait(ACK_TIMEOUT_S):
                    self._on_event(Event(EventKind.INFO, f"no reply to seq {frame.sequence}"))
                self._awaited_sequence = None
            time.sleep(FRAME_GAP_S)

    # --- receiving (reader thread) -------------------------------------------

    def _handle_received(self, item: Frame | bytes) -> None:
        if isinstance(item, bytes):
            self._on_event(Event(EventKind.UNPARSED, protocol.format_hex(item)))
            return
        self._on_event(Event(EventKind.RECEIVED, protocol.describe(item)))
        if item.direction is not Direction.FROM_DEVICE:
            return
        if item.sequence == self._awaited_sequence:
            self._ack_received.set()
        self._follow_handshake(item.payload)

    def _follow_handshake(self, payload: bytes) -> None:
        if len(payload) <= DEVICE_ID_LENGTH:
            return
        sender, command = payload[:DEVICE_ID_LENGTH], payload[DEVICE_ID_LENGTH]
        arguments = payload[DEVICE_ID_LENGTH + 1 :]
        if command == _DEVICE_ANNOUNCE and self._device_id is None:
            self._device_id = sender
            self._on_event(Event(EventKind.DEVICE_FOUND, protocol.format_hex(sender)))
            for body in _HANDSHAKE:
                self._send_to_device(body)
        elif command == _SETTINGS_REPLY and arguments[:1] == b"\x00" and sender == self._device_id:
            self._send_to_device(_SETTINGS_RECEIVED)

    def _send_to_device(self, body: bytes) -> None:
        """Session-level commands carry the device number after the command."""
        payload = self._device_id + body + bytes([_DEVICE_NUMBER])
        self._outbox.put(_Outgoing(payload, expect_ack=True))

    def _handle_port_error(self, error: Exception) -> None:
        self._on_event(Event(EventKind.PORT_ERROR, str(error)))
