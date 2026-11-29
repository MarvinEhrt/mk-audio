"""Serial port access: port discovery, writing frames, background reading."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass

import serial
from serial.tools import list_ports

from .protocol import BAUD_RATE, Direction, Frame, FrameDecoder, SequenceCounter

CH340_VENDOR_ID = 0x1A86
READ_TIMEOUT_S = 0.1
# Unparsed bytes are reported after this many silent read cycles.
IDLE_CYCLES_BEFORE_FLUSH = 3


@dataclass(frozen=True)
class PortInfo:
    device: str
    description: str
    is_ch340: bool

    @property
    def label(self) -> str:
        marker = "  [CH340]" if self.is_ch340 else ""
        return f"{self.device} - {self.description}{marker}"


def list_serial_ports() -> list[PortInfo]:
    """All serial ports, CH340 adapters (what the amplifier uses) first."""
    ports = [
        PortInfo(
            device=port.device,
            description=port.description or "unknown",
            is_ch340=port.vid == CH340_VENDOR_ID or "CH340" in (port.description or ""),
        )
        for port in list_ports.comports()
        if port.hwid != "n/a"  # skip the kernel's placeholder ttyS* entries
    ]
    return sorted(ports, key=lambda port: (not port.is_ch340, port.device))


class SerialLink:
    """An open connection to the amplifier.

    Received data is decoded on a background thread and handed to
    ``on_receive`` (a ``Frame`` or raw ``bytes``); ``on_error`` is called once
    if the port fails. Both callbacks run on the reader thread.
    """

    def __init__(
        self,
        device: str,
        on_receive: Callable[[Frame | bytes], None],
        on_error: Callable[[Exception], None],
    ) -> None:
        self._on_receive = on_receive
        self._on_error = on_error
        self._sequence = SequenceCounter()
        self._write_lock = threading.Lock()
        self._stop = threading.Event()
        self._port = serial.Serial(device, BAUD_RATE, timeout=READ_TIMEOUT_S)
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def send(self, payload: bytes, expect_ack: bool = False) -> Frame:
        """Wrap ``payload`` in a frame, write it and return the frame sent."""
        with self._write_lock:
            sequence = self._sequence.next() if expect_ack else 0
            frame = Frame(Direction.TO_DEVICE, sequence, payload)
            self._port.write(frame.encode())
            self._port.flush()
        return frame

    def close(self) -> None:
        self._stop.set()
        if threading.current_thread() is not self._reader:
            self._reader.join(timeout=1.0)
        self._port.close()

    def _read_loop(self) -> None:
        decoder = FrameDecoder()
        idle_cycles = 0
        while not self._stop.is_set():
            try:
                data = self._port.read(self._port.in_waiting or 1)
            except (serial.SerialException, OSError) as error:
                if not self._stop.is_set():
                    self._on_error(error)
                return
            if data:
                idle_cycles = 0
                for item in decoder.feed(data):
                    self._on_receive(item)
                continue
            idle_cycles += 1
            if idle_cycles == IDLE_CYCLES_BEFORE_FLUSH:
                leftover = decoder.flush()
                if leftover:
                    self._on_receive(leftover)
