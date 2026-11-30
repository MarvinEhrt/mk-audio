"""A connection to one amplifier: discovery, connect sequence, paced sending.

Mirrors what MK-Audio.exe does on its serial link (read from its session
sender 0x00743850 and receive dispatcher 0x00744060):

1. Broadcast a scan, wait, broadcast a device query (``FF EC``).
2. The amplifier answers with its 12-byte ID followed by ``EC``.
3. Send ``F1 7F``, ``F5 00`` and ``FF FB`` (name request), then ``ED`` (connect).
4. On the acknowledgement ``F1 ED 7F`` request all settings with ``FF F2 00``.
5. The amplifier answers ``F2 00 <dump>``; reply with ``F5 7F``.
6. While idle, send ``FA`` every two seconds. If nothing is heard from the
   amplifier for eight seconds, consider the connection lost.
7. To disconnect send ``F1 7F`` and ``F0 7F 00 26 00``.

The amplifier marks most frames ``FD 32 E2`` but some ``AD 21 56`` (its ``EC``
announcement, as seen on hardware); both are accepted, and the latter are
acknowledged when they carry a sequence number.

Commands the original sends through its session sender end with a "device
number" byte (1 for the first amplifier found); parameter commands do not.
What several of these commands mean to the amplifier is not known; the
sequence is replayed as found in the binary.
"""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import Enum

from . import commands, protocol
from .protocol import DEVICE_ID_LENGTH, Direction, Frame, SequenceCounter
from .settings import DeviceSettings, parse_dump
from .transport import SerialLink

ACK_TIMEOUT_SCALE = 1.0  # tests shorten the waiting times with this
MAX_TRANSMISSIONS = 3
MAX_PAYLOAD_LENGTH = 0xFFFE
WATCHDOG_S = 8.0
FRAME_GAP_S = 0.03
HEARTBEAT_IDLE_S = 2.0
PRESET_STEP_DELAY_S = 0.1
PRESET_NAME_DELAY_S = 0.5
DISCONNECT_STEP_DELAY_S = 0.05
CLOSE_TIMEOUT_S = 3.0

DEVICE_NUMBER = 1  # the original numbers discovered amplifiers from 1

# Replies (first byte after the device ID).
_REPLY_ANNOUNCE = 0xEC
_REPLY_STATUS = 0xF1
_REPLY_SETTINGS = 0xF2
_REPLY_NAME = 0xFB
_STATUS_OK = 0x7F

# Session commands; these get the device number appended.
_ATTACH = bytes([0xF1, 0x7F])
_HOLD = bytes([0xF5, 0x00])  # sent by the original before bulk operations
_RELEASE = bytes([0xF5, 0x7F])  # ... and after them
_REQUEST_NAME = bytes([0xFF, 0xFB])
_REQUEST_SETTINGS = bytes([0xFF, 0xF2, 0x00])
_HEARTBEAT = bytes([0xFA])
# Commands without device number.
_CONNECT = bytes([0xED])
_DISCONNECT = bytes([0xF0, 0x7F, 0x00, 0x26, 0x00])

# Status replies have the form ``F1 <subject> <result>``.
_SUBJECT_SESSION = 0xF0  # ``F1 F0 01 7F`` connected, ``F1 F0 00 ..`` closed
_SUBJECT_CONNECT = 0xED
_SUBJECT_PROGRESS = 0xFE  # ``F1 FE n 7E/7F``: transfer progress, nothing to do
_RELOAD_AFTER = (_SUBJECT_CONNECT, 0x00, 0xF3)  # the original then re-reads all settings
_RELEASE_AFTER = (0xF2, 0x0C)  # ... and answers these with ``F5 7F``
_MAY_FAIL = (0xF2, 0xF3)  # the original reports result 00 for these as a failed import


def ack_timeout_s(payload: bytes) -> float:
    """How long the original waits for an acknowledgement before repeating a frame."""
    if len(payload) <= DEVICE_ID_LENGTH:
        return 1.0
    command, argument = payload[DEVICE_ID_LENGTH], payload[DEVICE_ID_LENGTH + 1 : DEVICE_ID_LENGTH + 2]
    broadcast = payload[:3] == b"\xff\xff\xff"
    if command == _CONNECT[0]:
        return 0.4
    if command == _HEARTBEAT[0]:
        return 0.3
    if command in (0xF0, 0xF1) and argument == bytes([_STATUS_OK]):
        return 1.0
    return 0.5 if broadcast else 1.0


class EventKind(Enum):
    SENT = "tx"
    RECEIVED = "rx"
    UNPARSED = "raw"
    INFO = "info"
    DEVICE_FOUND = "device"
    DEVICE_NAME = "name"
    SETTINGS = "settings"
    PORT_ERROR = "error"


@dataclass(frozen=True)
class Event:
    kind: EventKind
    text: str
    settings: DeviceSettings | None = None


@dataclass(frozen=True)
class _Outgoing:
    payload: bytes
    expect_ack: bool = True
    delay_after_s: float = FRAME_GAP_S
    transmissions: int = MAX_TRANSMISSIONS
    quiet: bool = False  # do not report a missing acknowledgement


class AmplifierSession:
    """Owns the serial link. ``on_event`` is called from background threads."""

    def __init__(self, device_path: str, on_event: Callable[[Event], None]) -> None:
        self._on_event = on_event
        self._device_id: bytes | None = None
        self._outbox: queue.Queue[_Outgoing | None] = queue.Queue()
        self._sequence = SequenceCounter()
        self._ack_received = threading.Event()
        self._awaited_sequence: int | None = None
        self._state_lock = threading.Lock()  # guards adopting a device against closing
        self._closing = False
        self._connected = False
        self._last_heard = time.monotonic()
        self._link = SerialLink(device_path, self._handle_received, self._handle_port_error)
        self._sender = threading.Thread(target=self._send_loop, daemon=True)
        self._sender.start()

    @property
    def device_id(self) -> bytes | None:
        return self._device_id

    # --- public operations ----------------------------------------------------

    def scan(self) -> None:
        """Look for an amplifier; the reply arrives as a DEVICE_FOUND event."""
        self._outbox.put(_Outgoing(protocol.SCAN_PAYLOAD, expect_ack=False,
                                   delay_after_s=protocol.SCAN_TO_QUERY_DELAY_S))
        self._outbox.put(_Outgoing(protocol.QUERY_PAYLOAD, expect_ack=False))

    def send_commands(self, bodies: Iterable[bytes]) -> None:
        """Queue parameter commands for the amplifier."""
        for body in bodies:
            self._queue_command(body)

    def request_settings(self) -> None:
        self._queue_session_command(_REQUEST_SETTINGS)

    def recall_preset(self, number: int) -> None:
        """Load a stored preset; the amplifier's reply triggers a settings reload."""
        body = commands.preset_recall(number)
        self._queue_session_command(_HOLD, PRESET_STEP_DELAY_S)
        self._queue_command(body, PRESET_STEP_DELAY_S)
        self._queue_session_command(_RELEASE)

    def store_preset(self, number: int, name: str) -> None:
        """Save the current settings into a preset slot and name it."""
        bodies = commands.preset_store(number), commands.preset_name(number, name)
        self._queue_command(bodies[0], PRESET_NAME_DELAY_S)
        self._queue_command(bodies[1])  # the amplifier's reply to the store triggers a reload

    def factory_reset(self) -> None:
        self._queue_command(commands.factory_reset())
        self.request_settings()

    def rename_device(self, name: str) -> None:
        self._queue_command(commands.device_name(DEVICE_NUMBER, name))
        self.request_settings()

    def send_raw(self, payload: bytes, expect_ack: bool) -> None:
        """Queue a payload exactly as given (no device ID is added)."""
        if len(payload) > MAX_PAYLOAD_LENGTH:
            raise ValueError(f"Payload too long: {len(payload)} bytes")
        self._outbox.put(_Outgoing(payload, expect_ack))

    def close(self) -> None:
        """Tell the amplifier goodbye (if one was found) and release the port."""
        with self._state_lock:
            self._closing = True
            if self._device_id is not None and self._sender.is_alive():
                self._queue_session_command(_ATTACH, DISCONNECT_STEP_DELAY_S, transmissions=1, quiet=True)
                self._outbox.put(_Outgoing(self._device_id + _DISCONNECT, transmissions=1, quiet=True))
            self._outbox.put(None)
        self._sender.join(CLOSE_TIMEOUT_S)
        self._link.close()

    # --- queueing ---------------------------------------------------------------

    def _require_device(self) -> bytes:
        if self._device_id is None:
            raise RuntimeError("No amplifier found yet - run a scan first")
        return self._device_id

    def _queue_command(self, body: bytes, delay_after_s: float = FRAME_GAP_S) -> None:
        self._outbox.put(_Outgoing(self._require_device() + body, delay_after_s=delay_after_s))

    def _queue_session_command(self, body: bytes, delay_after_s: float = FRAME_GAP_S,
                               **options: bool | int) -> None:
        payload = self._require_device() + body + bytes([DEVICE_NUMBER])
        self._outbox.put(_Outgoing(payload, delay_after_s=delay_after_s, **options))

    # --- sending (sender thread) ------------------------------------------------

    def _send_loop(self) -> None:
        while True:
            try:
                item = self._outbox.get(timeout=HEARTBEAT_IDLE_S)
            except queue.Empty:
                self._check_watchdog()
                if self._device_id is not None:
                    # Unlike other commands a lost heartbeat is not repeated: whether the
                    # amplifier acknowledges it at all is unknown.
                    self._queue_session_command(_HEARTBEAT, transmissions=1, quiet=True)
                continue
            if item is None:
                return
            try:
                acknowledged = self._transmit(item)
            except Exception as error:  # a dead sender must never go unnoticed
                self._awaited_sequence = None
                self._on_event(Event(EventKind.PORT_ERROR, str(error) or repr(error)))
                return
            if not acknowledged and not item.quiet:
                self._abandon_queue()
            self._check_watchdog()
            time.sleep(item.delay_after_s)

    def _check_watchdog(self) -> None:
        if self._connected and time.monotonic() - self._last_heard > WATCHDOG_S:
            self._connected = False
            self._on_event(Event(EventKind.INFO, f"nothing heard from the amplifier for {WATCHDOG_S:g} s"))

    def _transmit(self, item: _Outgoing) -> bool:
        """Send one frame, repeating it until it is acknowledged; False if it never was."""
        sequence = self._sequence.next() if item.expect_ack else 0
        frame = Frame(Direction.TO_DEVICE, sequence, item.payload)
        for _attempt in range(item.transmissions):
            self._ack_received.clear()
            self._awaited_sequence = sequence if item.expect_ack else None
            self._link.write(frame)
            self._on_event(Event(EventKind.SENT, protocol.describe(frame, incoming=False)))
            timeout = ack_timeout_s(item.payload) * ACK_TIMEOUT_SCALE
            if not item.expect_ack or self._ack_received.wait(timeout):
                self._awaited_sequence = None
                return True
        self._awaited_sequence = None
        return False

    def _abandon_queue(self) -> None:
        """Like the original: after an unanswered command drop what is still waiting."""
        dropped = 0
        while True:
            try:
                item = self._outbox.get_nowait()
            except queue.Empty:
                break
            if item is None:  # keep a pending shutdown request
                self._outbox.put(None)
                break
            dropped += 1
        suffix = f"; dropped {dropped} queued command(s)" if dropped else ""
        self._on_event(Event(EventKind.INFO, f"amplifier did not acknowledge{suffix}"))

    # --- receiving (reader thread) ----------------------------------------------

    def _handle_received(self, item: Frame | bytes) -> None:
        if isinstance(item, bytes):
            self._on_event(Event(EventKind.UNPARSED, protocol.format_hex(item)))
            return
        self._on_event(Event(EventKind.RECEIVED, protocol.describe(item, incoming=True)))
        if item.direction is Direction.FROM_DEVICE:
            if item.sequence == self._awaited_sequence:
                self._ack_received.set()
        elif item.sequence:
            self._acknowledge(item)
        if item.payload[:DEVICE_ID_LENGTH] == self._device_id and \
                item.payload[DEVICE_ID_LENGTH + 1 : DEVICE_ID_LENGTH + 2] != _HEARTBEAT:
            self._last_heard = time.monotonic()  # heartbeat replies do not count, as in the original
        if len(item.payload) > DEVICE_ID_LENGTH:
            sender = item.payload[:DEVICE_ID_LENGTH]
            self._handle_reply(sender, item.payload[DEVICE_ID_LENGTH], item.payload[DEVICE_ID_LENGTH + 1 :])

    def _acknowledge(self, frame: Frame) -> None:
        """Confirm a numbered host-style frame from the amplifier, as the original does."""
        try:
            self._link.write_bytes(protocol.acknowledgement_for(frame))
        except OSError as error:
            self._on_event(Event(EventKind.PORT_ERROR, str(error)))
            return
        self._on_event(Event(EventKind.SENT, f"-> seq={frame.sequence:3d} ack"))

    def _handle_reply(self, sender: bytes, command: int, data: bytes) -> None:
        if command == _REPLY_ANNOUNCE:
            if self._device_id is None:
                self._adopt_device(sender)
        elif sender != self._device_id:
            return
        elif command == _REPLY_STATUS:
            self._handle_status(data)
        elif command == _REPLY_SETTINGS and data[:1] == b"\x00":
            self._handle_settings(data[1:])
        elif command == _REPLY_NAME and len(data) > 2:
            name = data[2:].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
            self._on_event(Event(EventKind.DEVICE_NAME, name))

    def _adopt_device(self, device_id: bytes) -> None:
        with self._state_lock:
            if self._closing:
                return
            self._device_id = device_id
            for body in (_ATTACH, _HOLD, _REQUEST_NAME):
                self._queue_session_command(body)
            self._queue_command(_CONNECT)
        self._on_event(Event(EventKind.DEVICE_FOUND, protocol.format_hex(device_id)))

    def _handle_status(self, data: bytes) -> None:
        """React to ``F1 <subject> <result>`` the way the original does; ignore the rest."""
        if len(data) < 2:
            return
        subject, result = data[0], data[1]
        if subject == _SUBJECT_SESSION:
            if result == 0x00:
                self._connected = False
                self._on_event(Event(EventKind.INFO, "amplifier closed the session"))
            elif data[1:3] == bytes([0x01, _STATUS_OK]):
                self.request_settings()
        elif subject == _SUBJECT_PROGRESS:
            return
        elif result == _STATUS_OK:
            if subject == _SUBJECT_CONNECT:
                self._connected = True
                self._last_heard = time.monotonic()
            if subject in _RELOAD_AFTER:
                self.request_settings()
            elif subject in _RELEASE_AFTER:
                self._queue_session_command(_RELEASE)
        elif result == 0x00 and subject in _MAY_FAIL:
            self._on_event(Event(EventKind.INFO, f"amplifier reported a failure: {protocol.format_hex(data)}"))

    def _handle_settings(self, dump: bytes) -> None:
        self._queue_session_command(_RELEASE)
        try:
            settings = parse_dump(dump)
        except ValueError as error:
            self._on_event(Event(EventKind.INFO, str(error)))
        else:
            self._on_event(Event(EventKind.SETTINGS, f"received settings ({len(dump)} bytes)", settings))

    def _handle_port_error(self, error: Exception) -> None:
        self._on_event(Event(EventKind.PORT_ERROR, str(error)))
