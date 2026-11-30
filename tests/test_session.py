import os
import pty
import threading
import time
import tty
import unittest

from mk_audio import commands, session
from mk_audio.commands import CHANNELS
from mk_audio.protocol import Direction, Frame, FrameDecoder
from mk_audio.session import AmplifierSession, EventKind
from tests import dump_builder

DEVICE_ID = bytes(range(0x10, 0x1C))


class FakeAmplifier(threading.Thread):
    """Behaves as the original program expects the amplifier to behave."""

    def __init__(self, master_fd: int, acknowledge: bool = True) -> None:
        super().__init__(daemon=True)
        self._fd = master_fd
        self._acknowledge = acknowledge
        self.received: list[Frame] = []
        self.replies: dict[bytes, bytes] = {}  # extra reactions: command -> reply data
        self.raw_reply_to: dict[bytes, bytes] = {}  # command -> bytes to write as they are
        self.raw_received = b""

    def run(self) -> None:
        decoder = FrameDecoder()
        while True:
            try:
                data = os.read(self._fd, 4096)
            except OSError:
                return
            self.raw_received += data
            for frame in decoder.feed(data):
                if isinstance(frame, Frame) and frame.direction is Direction.TO_DEVICE:
                    self.received.append(frame)
                    self._react(frame)

    def _react(self, frame: Frame) -> None:
        if frame.payload == b"\xff" * 12:
            self._reply(0, b"")  # as seen on hardware: the bare device ID
        if frame.payload == b"\xff\xec":
            # As seen on hardware: the announcement carries the host marker AD 21 56.
            os.write(self._fd, Frame(Direction.TO_DEVICE, 0, DEVICE_ID + b"\xec").encode())
        if frame.sequence and self._acknowledge:
            os.write(self._fd, Frame(Direction.FROM_DEVICE, frame.sequence, b"", is_bare_ack=True).encode())
        command = frame.payload[len(DEVICE_ID):]
        if command == b"\xed":
            self._reply(0, b"\xf1\xed\x7f")
        elif command == b"\xff\xf2\x00\x01":
            self._reply(0, b"\xf2\x00" + dump_builder.build())
        elif command[:1] == b"\xf3":
            self._reply(0, b"\xf1\xf3\x7f")
        elif command in self.replies:
            self._reply(0, self.replies[command])
        elif command in self.raw_reply_to:
            os.write(self._fd, self.raw_reply_to[command])
        elif command == b"\xff\xfb\x01":
            self._reply(0, b"\xfb\x01\x00" + dump_builder.DEVICE_NAME.encode())

    def _reply(self, sequence: int, data: bytes) -> None:
        os.write(self._fd, Frame(Direction.FROM_DEVICE, sequence, DEVICE_ID + data).encode())


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.master, slave = pty.openpty()
        tty.setraw(self.master)
        self.slave_path = os.ttyname(slave)
        self.events = []

    def _start(self, acknowledge: bool = True) -> tuple[FakeAmplifier, AmplifierSession]:
        amplifier = FakeAmplifier(self.master, acknowledge)
        amplifier.start()
        return amplifier, AmplifierSession(self.slave_path, self.events.append)

    def _wait_for(self, kind: EventKind, count: int = 1, timeout: float = 4.0) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if sum(event.kind is kind for event in self.events) >= count:
                return
            time.sleep(0.02)
        self.fail(f"no {kind} event; got {[e.kind.name + ':' + e.text for e in self.events][-8:]}")

    @staticmethod
    def _commands(amplifier: FakeAmplifier) -> list[str]:
        return [frame.payload[len(DEVICE_ID):].hex() if frame.payload.startswith(DEVICE_ID)
                else "broadcast:" + frame.payload.hex() for frame in amplifier.received]

    def test_connect_reads_settings_and_disconnect_says_goodbye(self):
        amplifier, link = self._start()
        try:
            link.scan()
            self._wait_for(EventKind.SETTINGS)
            self._wait_for(EventKind.DEVICE_NAME)
            link.send_commands([commands.mute(CHANNELS[2], True)])
            time.sleep(0.3)
        finally:
            link.close()
        time.sleep(0.1)

        self.assertEqual(self._commands(amplifier), [
            "broadcast:" + "ff" * 12, "broadcast:ffec",
            "f17f01", "f50001", "fffb01", "ed",   # discovery, connect
            "fff20001", "f57f01",                 # read settings, done
            "0201007f",                           # the user's command
            "f17f01", "f07f002600",               # disconnect
        ])
        self.assertEqual([frame.sequence for frame in amplifier.received], [0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9])
        settings_event = next(e for e in self.events if e.kind is EventKind.SETTINGS)
        self.assertEqual(settings_event.settings.device_name, dump_builder.DEVICE_NAME)
        self.assertEqual(settings_event.settings.channels[3].delay_ms, 12.3)
        self.assertFalse([e.text for e in self.events if e.kind is EventKind.INFO])

    def test_preset_recall_reloads_settings(self):
        amplifier, link = self._start()
        try:
            link.scan()
            self._wait_for(EventKind.SETTINGS)
            link.recall_preset(3)
            self._wait_for(EventKind.SETTINGS, count=2)
        finally:
            link.close()
        self.assertEqual(self._commands(amplifier)[8:13], ["f50001", "f30103", "f57f01", "fff20001", "f57f01"])

    def test_preset_store_names_the_slot(self):
        amplifier, link = self._start()
        try:
            link.scan()
            self._wait_for(EventKind.SETTINGS)
            link.store_preset(2, "Rock")
            self._wait_for(EventKind.SETTINGS, count=2)
        finally:
            link.close()
        self.assertEqual(self._commands(amplifier)[8:12],
                         ["f30002", "da02" + b"Rock".hex() + "00" * 16, "fff20001", "f57f01"])
        self.assertEqual(self._commands(amplifier).count("fff20001"), 2)  # one reload, not two

    def test_unacknowledged_command_is_repeated_then_queue_is_dropped(self):
        session.ACK_TIMEOUT_SCALE = 0.1
        self.addCleanup(setattr, session, "ACK_TIMEOUT_SCALE", 1.0)
        amplifier, link = self._start(acknowledge=False)
        try:
            link.scan()
            self._wait_for(EventKind.INFO)
        finally:
            link.close()
        sent = self._commands(amplifier)
        self.assertEqual(sent[:5], ["broadcast:" + "ff" * 12, "broadcast:ffec", "f17f01", "f17f01", "f17f01"])
        self.assertNotIn("f50001", sent)
        self.assertIn("dropped 3 queued command(s)", next(e.text for e in self.events if e.kind is EventKind.INFO))

    def test_numbered_host_style_frame_from_the_amplifier_is_acknowledged(self):
        amplifier, link = self._start()
        mute = commands.mute(CHANNELS[0], True)
        try:
            link.scan()
            self._wait_for(EventKind.SETTINGS)
            amplifier.raw_reply_to[mute] = Frame(Direction.TO_DEVICE, 9, DEVICE_ID + b"\x02\x00\x00\x7f").encode()
            link.send_commands([mute])
            time.sleep(0.4)
        finally:
            link.close()
        self.assertIn(bytes.fromhex("fd32e209000e") + DEVICE_ID + b"\x00\x00", amplifier.raw_received)

    def test_heartbeat_is_sent_while_idle(self):
        session.HEARTBEAT_IDLE_S = 0.2
        self.addCleanup(setattr, session, "HEARTBEAT_IDLE_S", 2.0)
        amplifier, link = self._start()
        try:
            link.scan()
            self._wait_for(EventKind.SETTINGS)
            time.sleep(0.7)
        finally:
            link.close()
        sent = self._commands(amplifier)
        self.assertIn("fa01", sent)
        self.assertGreater(sent.index("fa01"), sent.index("ed"))
        heartbeat = next(f for f in amplifier.received if f.payload.endswith(b"\xfa\x01"))
        self.assertNotEqual(heartbeat.sequence, 0)

    def test_status_replies_are_answered_like_the_original(self):
        amplifier, link = self._start()
        fir = commands.fir_bypass(CHANNELS[2], True)
        amplifier.replies[fir] = b"\xf1\x0c\x7f"                                  # -> F5 7F
        amplifier.replies[commands.mute(CHANNELS[0], True)] = b"\xf1\xf2\x00"       # -> failure
        amplifier.replies[commands.mute(CHANNELS[1], True)] = b"\xf1\xed\x00\x7f"   # -> ignored
        amplifier.replies[commands.mute(CHANNELS[2], True)] = b"\xf1\xf0\x00\x00"   # -> closed
        try:
            link.scan()
            self._wait_for(EventKind.SETTINGS)
            link.send_commands([fir] + [commands.mute(CHANNELS[index], True) for index in range(3)])
            self._wait_for(EventKind.INFO, count=2)
            time.sleep(0.2)
        finally:
            link.close()
        sent = self._commands(amplifier)
        self.assertEqual(sent[sent.index(fir.hex()) :][:5],
                         [fir.hex(), "0200007f", "0200017f", "0201007f", "f57f01"])
        self.assertEqual(sent.count("fff20001"), 1)
        notes = [event.text for event in self.events if event.kind is EventKind.INFO]
        self.assertEqual(notes, ["amplifier reported a failure: F2 00", "amplifier closed the session"])

    def test_acknowledgement_timeouts_follow_the_original(self):
        timeout = lambda body: session.ack_timeout_s(DEVICE_ID + body)  # noqa: E731
        self.assertEqual(timeout(commands.preset_recall(1)), 1.0)
        self.assertEqual(timeout(b"\xff\xf2\x00\x01"), 1.0)
        self.assertEqual(timeout(b"\xed"), 0.4)
        self.assertEqual(timeout(b"\xfa\x01"), 0.3)
        self.assertEqual(session.ack_timeout_s(b"\xff" * 12 + b"\x01\x00\x00"), 0.5)

    def test_commands_need_a_discovered_amplifier(self):
        _amplifier, link = self._start()
        try:
            with self.assertRaises(RuntimeError):
                link.send_commands([commands.mute(CHANNELS[0], True)])
        finally:
            link.close()


if __name__ == "__main__":
    unittest.main()
