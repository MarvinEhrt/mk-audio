import unittest

from mk_audio.protocol import (
    QUERY_PAYLOAD, SCAN_PAYLOAD, Direction, Frame, FrameDecoder, SequenceCounter, acknowledgement_for,
    describe, parse_hex,
)


class FrameTest(unittest.TestCase):
    def test_scan_frame_matches_original_program(self):
        frame = Frame(Direction.TO_DEVICE, 0, SCAN_PAYLOAD).encode()
        self.assertEqual(frame.hex(), "ad215600000d" + "ff" * 12 + "f4")

    def test_query_frame(self):
        frame = Frame(Direction.TO_DEVICE, 0, QUERY_PAYLOAD).encode()
        self.assertEqual(frame.hex(), "ad2156000003ffeceb")

    def test_sequence_cycles_from_1_to_201(self):
        counter = SequenceCounter()
        values = [counter.next() for _ in range(203)]
        self.assertEqual(values[:2] + values[200:], [1, 2, 201, 1, 2])


class DecoderTest(unittest.TestCase):
    def test_decodes_frames_split_across_reads_and_reports_stray_bytes(self):
        reply = Frame(Direction.FROM_DEVICE, 7, bytes(range(20)))
        stream = b"\x01\x02" + reply.encode() + Frame(Direction.TO_DEVICE, 0, b"\xff\xec").encode()
        decoder = FrameDecoder()
        items = []
        for index in range(0, len(stream), 5):
            items += decoder.feed(stream[index:index + 5])
        self.assertEqual(items, [b"\x01\x02", reply, Frame(Direction.TO_DEVICE, 0, b"\xff\xec")])

    def test_bad_checksum_is_reported_as_raw_bytes(self):
        data = bytearray(Frame(Direction.FROM_DEVICE, 1, b"\x10\x20").encode())
        data[-1] ^= 0xFF
        decoder = FrameDecoder()
        items = decoder.feed(bytes(data)) + [decoder.flush()]
        self.assertEqual(b"".join(items), bytes(data))

    def test_bare_acknowledgement(self):
        decoder = FrameDecoder()
        self.assertEqual(decoder.feed(bytes.fromhex("fd32e2070000")),
                         [Frame(Direction.FROM_DEVICE, 7, b"", is_bare_ack=True)])

    def test_frames_captured_from_a_real_amplifier(self):
        device_id = bytes.fromhex("6c2a0c0000401650 1ca76505")
        scan_reply = Frame(Direction.FROM_DEVICE, 0, device_id)
        announcement = Frame(Direction.TO_DEVICE, 0, device_id + b"\xec")
        decoder = FrameDecoder()
        self.assertEqual(decoder.feed(scan_reply.encode() + announcement.encode()), [scan_reply, announcement])
        self.assertEqual(describe(announcement, incoming=True),
                         "<- seq=  0 len= 13  6C 2A 0C 00 00 40 16 50 1C A7 65 05 EC  [AD 21 56]")
        numbered = Frame(Direction.TO_DEVICE, 5, device_id + b"\xec")
        self.assertEqual(acknowledgement_for(numbered).hex(), "fd32e205000e" + device_id.hex() + "0000")

    def test_parse_hex_accepts_common_notations(self):
        self.assertEqual(parse_hex("0xFF, ec 01"), b"\xff\xec\x01")


if __name__ == "__main__":
    unittest.main()
