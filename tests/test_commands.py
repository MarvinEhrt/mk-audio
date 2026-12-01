import unittest

from mk_audio import commands
from mk_audio.commands import CHANNELS, CrossoverType, FirMode, FirWindow, PeqType

IN_A, IN_B, OUT_1, OUT_2 = CHANNELS


class CommandEncodingTest(unittest.TestCase):
    def test_level_is_tenths_of_db_offset_by_700(self):
        self.assertEqual(commands.level(OUT_2, 0.0).hex(), "01010102bc")
        self.assertEqual(commands.level(IN_A, -69.9).hex(), "0100000001")
        self.assertEqual(commands.level(IN_A, -70.0).hex(), "0100000001")  # raw 0 is reserved for "off"
        self.assertEqual(commands.level(IN_A, 99).hex(), "0100000320")  # clamped to +10 dB
        self.assertEqual(commands.level(IN_B, None).hex(), "0100010000")

    def test_mute_and_polarity(self):
        self.assertEqual(commands.mute(OUT_1, True).hex(), "0201007f")
        self.assertEqual(commands.mute(OUT_1, False).hex(), "02010000")
        self.assertEqual(commands.polarity(IN_B, inverted=True).hex(), "08000100")
        self.assertEqual(commands.polarity(IN_B, inverted=False).hex(), "08000101")

    def test_delay_is_two_bytes_for_outputs_and_one_for_inputs(self):
        self.assertEqual(commands.delay(OUT_1, 30.0).hex(), "070100012c")
        self.assertEqual(commands.delay(IN_A, 2.5).hex(), "07000019")
        self.assertEqual(commands.delay(IN_A, 30.0).hex(), "070000c8")  # inputs stop at 20 ms
        for channel in (IN_A, OUT_1):
            with self.assertRaises(ValueError):
                commands.delay(channel, -0.1)

    def test_crossover(self):
        bodies = commands.high_pass(OUT_1, CrossoverType.LINKWITZ_24, 80)
        self.assertEqual([b.hex() for b in bodies], ["0402010009", "040401000050"])
        bodies = commands.low_pass(OUT_1, CrossoverType.BYPASS, 20000)
        self.assertEqual([b.hex() for b in bodies], ["0403010000", "040501004e20"])

    def test_peq_band(self):
        body = commands.peq_band(OUT_2, 14, PeqType.PEQ, 1000, -3.0, 1.4)
        self.assertEqual(body.hex(), "040601010e005a0e03e8")
        with self.assertRaises(ValueError):
            commands.peq_band(IN_A, 7, PeqType.PEQ, 1000, 0, 1)

    def test_dynamics(self):
        bodies = commands.compressor(OUT_1, True, -20, 40, 10, 50)
        self.assertEqual([b.hex() for b in bodies],
                         ["0502010046", "0503010028", "050401000a", "0505010032", "0501010001"])
        bodies = commands.compressor(OUT_1, False, 99, 500, 999, -5)  # everything clamped
        self.assertEqual([b.hex() for b in bodies],
                         ["0502010069", "0503010064", "05040100ff", "0505010000", "0501010000"])
        bodies = commands.noise_gate(IN_A, False, -80, 5, 100)
        self.assertEqual([b.hex() for b in bodies],
                         ["0602000037", "0603000005", "0605000064", "0601000000"])
        self.assertEqual(commands.noise_gate(IN_A, True, 0, 0, 0)[0].hex(), "0602000069")  # max -30 dB

    def test_band_bypass_and_signal_source(self):
        self.assertEqual(commands.peq_band_bypass(IN_A, 6, True).hex(), "040800000601")
        self.assertEqual([b.hex() for b in commands.signal_source(IN_B, True)], ["d4000101", "01000100c8"])
        self.assertEqual([b.hex() for b in commands.signal_source(IN_B, False)], ["d4000100"])
        with self.assertRaises(ValueError):
            commands.signal_source(OUT_1, True)

    def test_distance_to_delay(self):
        self.assertAlmostEqual(commands.delay_ms_for_distance(3.4342, 20), 10.0, places=3)
        self.assertAlmostEqual(commands.delay_ms_for_distance(1.0, 0), 3.018, places=3)

    def test_matrix_route(self):
        self.assertEqual(commands.matrix_route(IN_B, OUT_1, True).hex(), "210001010001")
        self.assertEqual(commands.matrix_route(IN_A, OUT_2, False).hex(), "210000010100")
        with self.assertRaises(ValueError):
            commands.matrix_route(OUT_1, OUT_2, True)

    def test_fir(self):
        body = commands.fir_settings(OUT_2, FirMode.BAND_PASS, 512, FirWindow.KAISER, 100, 8000, 60, True)
        self.assertEqual(body.hex(), "f20c0101" + "83" + "0200" + "07" + "0064" + "1f40" + "3c")
        body = commands.fir_settings(OUT_1, FirMode.LOW_PASS, 256, FirWindow.HAMMING, 20, 1000, 99, False)
        self.assertEqual(body.hex(), "f20c0100" + "01" + "0100" + "01" + "0014" + "03e8" + "33")  # fixed 51 dB
        self.assertEqual(commands.fir_bypass(OUT_1, True).hex(), "0d01007f")
        with self.assertRaises(ValueError):
            commands.fir_settings(OUT_1, FirMode.LOW_PASS, 300, FirWindow.HAMMING, 20, 1000, 51, False)
        with self.assertRaises(ValueError):
            commands.fir_bypass(IN_A, True)

    def test_presets_and_names(self):
        self.assertEqual(commands.preset_recall(3).hex(), "f30103")
        self.assertEqual(commands.preset_store(8).hex(), "f30008")
        self.assertEqual(commands.preset_name(2, "Rock").hex(), "da02" + b"Rock".hex() + "00" * 16)
        self.assertEqual(commands.factory_reset().hex(), "f4fa")
        self.assertEqual(commands.device_name(1, "FOH-L").hex(), "fb01" + b"FOH-L".hex() + "00" * 5)
        for bad in (lambda: commands.preset_recall(9), lambda: commands.preset_name(1, "x" * 21),
                    lambda: commands.device_name(1, "elevenchars"), lambda: commands.device_name(1, "Bühne")):
            with self.assertRaises(ValueError):
                bad()

if __name__ == "__main__":
    unittest.main()
