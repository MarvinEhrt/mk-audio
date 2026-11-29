import os
import pty
import threading
import time
import tty
import unittest

from mk_audio import commands
from mk_audio.commands import CHANNELS
from mk_audio.protocol import Direction, Frame, FrameDecoder
from mk_audio.session import AmplifierSession, EventKind

DEVICE_ID = bytes(range(0x10, 0x1C))


class FakeAmplifier(threading.Thread):
    """Answers the device query and acknowledges every numbered frame."""

    def __init__(self, master_fd: int) -> None:
        super().__init__(daemon=True)
        self._fd = master_fd
        self.received: list[Frame] = []

    def run(self) -> None:
        decoder = FrameDecoder()
        while True:
            try:
                data = os.read(self._fd, 256)
            except OSError:
                return
            for frame in decoder.feed(data):
                self.received.append(frame)
                if frame.payload == b"\xff\xec":
                    self._reply(0, DEVICE_ID + b"\xec\x01")
                elif frame.sequence:
                    self._reply(frame.sequence, frame.payload)

    def _reply(self, sequence: int, payload: bytes) -> None:
        os.write(self._fd, Frame(Direction.FROM_DEVICE, sequence, payload).encode())


class SessionTest(unittest.TestCase):
    def test_scan_handshake_and_addressed_commands(self):
        master, slave = pty.openpty()
        tty.setraw(master)
        amplifier = FakeAmplifier(master)
        amplifier.start()
        events = []
        session = AmplifierSession(os.ttyname(slave), events.append)
        try:
            session.scan()
            deadline = time.time() + 3
            while session.device_id is None and time.time() < deadline:
                time.sleep(0.02)
            self.assertEqual(session.device_id, DEVICE_ID)
            session.send_commands([commands.mute(CHANNELS[2], True)])
            time.sleep(0.6)
        finally:
            session.close()

        payloads = [frame.payload.hex() for frame in amplifier.received]
        device = DEVICE_ID.hex()
        self.assertEqual(payloads, [
            "ff" * 12, "ffec",
            device + "f17f01", device + "f50001", device + "fffb01",
            device + "0201007f",
        ])
        sequences = [frame.sequence for frame in amplifier.received]
        self.assertEqual(sequences, [0, 0, 1, 2, 3, 4])
        kinds = [event.kind for event in events]
        self.assertIn(EventKind.DEVICE_FOUND, kinds)
        self.assertFalse([e.text for e in events if e.kind is EventKind.INFO], "every frame was acknowledged")


if __name__ == "__main__":
    unittest.main()
