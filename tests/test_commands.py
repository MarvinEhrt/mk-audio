import unittest

from mk_audio import commands
from mk_audio.commands import CHANNELS, CrossoverType, PeqType

IN_A, IN_B, OUT_1, OUT_2 = CHANNELS


class CommandEncodingTest(unittest.TestCase):
    def test_level_is_tenths_of_db_offset_by_700(self):
        self.assertEqual(commands.level(OUT_2, 0.0).hex(), "01010102bc")
        self.assertEqual(commands.level(IN_A, -70.0).hex(), "0100000000")
        self.assertEqual(commands.level(IN_A, 99).hex(), "0100000320")  # clamped to +10 dB
        self.assertEqual(commands.level(IN_B, None).hex(), "0100010000")

    def test_mute_and_phase(self):
        self.assertEqual(commands.mute(OUT_1, True).hex(), "0201007f")
        self.assertEqual(commands.mute(OUT_1, False).hex(), "02010000")
        self.assertEqual(commands.phase(IN_B, inverted=True).hex(), "08000100")
        self.assertEqual(commands.phase(IN_B, inverted=False).hex(), "08000101")

    def test_delay_is_two_bytes_for_outputs_and_one_for_inputs(self):
        self.assertEqual(commands.delay(OUT_1, 30.0).hex(), "070100012c")
        self.assertEqual(commands.delay(IN_A, 2.5).hex(), "07000019")
        self.assertEqual(commands.delay(IN_A, 30.0).hex(), "070000ff")

    def test_crossover(self):
        bodies = commands.high_pass(OUT_1, CrossoverType.LINKWITZ_24, 80)
        self.assertEqual([b.hex() for b in bodies], ["0402010009", "040401000050"])
        bodies = commands.low_pass(OUT_1, CrossoverType.BYPASS, 20000)
        self.assertEqual([b.hex() for b in bodies], ["0403010000", "040501004e20"])

    def test_peq_band(self):
        body = commands.peq_band(OUT_2, 14, PeqType.PEQ, 1000, -3.0, 1.4)
        self.assertEqual(body.hex(), "040601010e005a0e03e8")
        self.assertEqual(commands.peq_band_bypass(IN_A, 6, True).hex(), "040800000601")
        with self.assertRaises(ValueError):
            commands.peq_band(IN_A, 7, PeqType.PEQ, 1000, 0, 1)

    def test_dynamics(self):
        bodies = commands.compressor(OUT_1, True, -20, 4, 10, 50)
        self.assertEqual([b.hex() for b in bodies],
                         ["0502010046", "0503010004", "050401000a", "0505010032", "0501010001"])
        bodies = commands.noise_gate(IN_A, False, -80, 5, 100)
        self.assertEqual([b.hex() for b in bodies],
                         ["0602000037", "0603000005", "0605000064", "0601000000"])


if __name__ == "__main__":
    unittest.main()
