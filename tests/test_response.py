import unittest

from mk_audio import response
from mk_audio.commands import CrossoverType, PeqType
from mk_audio.settings import ChannelSettings, Crossover, PeqBand


class BandTest(unittest.TestCase):
    def test_peaking_band_reaches_its_gain_at_the_centre_and_fades_out(self):
        band = PeqBand(PeqType.PEQ, 1000, 6.0, 3.0)
        self.assertAlmostEqual(response.band_db(band, 1000), 6.0, places=3)
        self.assertLess(abs(response.band_db(band, 50)), 0.1)
        self.assertLess(abs(response.band_db(band, 15000)), 0.1)
        self.assertAlmostEqual(response.band_db(PeqBand(PeqType.PEQ, 1000, -9.0, 1.0), 1000), -9.0, places=3)

    def test_narrow_band_is_narrower_than_a_wide_one(self):
        wide, narrow = PeqBand(PeqType.PEQ, 1000, 6.0, 0.5), PeqBand(PeqType.PEQ, 1000, 6.0, 10.0)
        self.assertGreater(response.band_db(wide, 2000), response.band_db(narrow, 2000) + 2)

    def test_shelves_lift_one_side_only(self):
        low, high = PeqBand(PeqType.LOW_SHELF, 200, 6.0, 0.7), PeqBand(PeqType.HIGH_SHELF, 5000, -6.0, 0.7)
        self.assertAlmostEqual(response.band_db(low, 20), 6.0, delta=0.1)
        self.assertAlmostEqual(response.band_db(low, 200), 3.0, places=3)  # half the gain at the corner
        self.assertAlmostEqual(response.band_db(low, 10000), 0.0, delta=0.1)
        self.assertAlmostEqual(response.band_db(high, 20000), -6.0, delta=0.1)
        self.assertAlmostEqual(response.band_db(high, 5000), -3.0, places=3)
        self.assertAlmostEqual(response.band_db(high, 100), 0.0, delta=0.1)

    def test_bands_are_symmetric_on_a_log_axis_up_to_the_top_of_the_range(self):
        """The original's analogue formulas do not squeeze high bands towards a sample rate."""
        band = PeqBand(PeqType.PEQ, 16000, 6.0, 3.0)
        self.assertAlmostEqual(response.band_db(band, 8000), response.band_db(band, 32000), places=6)
        low, high = PeqBand(PeqType.LOW_SHELF, 1000, 6.0, 0.7), PeqBand(PeqType.HIGH_SHELF, 1000, 6.0, 0.7)
        for hz in (100, 700, 3000):
            self.assertAlmostEqual(response.band_db(low, hz), response.band_db(high, 1000 * 1000 / hz), places=6)

    def test_matches_values_computed_from_the_original_formulas(self):
        # Peaking: |1 - x^2 + j x A/Q| / |1 - x^2 + j x/(A Q)| with x = 2, A = 10^(6/40), Q = 3
        self.assertAlmostEqual(response.band_db(PeqBand(PeqType.PEQ, 1000, 6.0, 3.0), 2000), 0.3019, places=3)
        self.assertAlmostEqual(response.band_db(PeqBand(PeqType.PEQ, 1000, -12.0, 4.0), 1100), -7.3803, places=3)

    def test_flat_and_unknown_bands_contribute_nothing(self):
        self.assertEqual(response.band_db(PeqBand(PeqType.PEQ, 1000, 0.0, 3.0), 1000), 0.0)
        self.assertEqual(response.band_db(PeqBand(7, 1000, 6.0, 3.0), 1000), 0.0)


class CrossoverTest(unittest.TestCase):
    def test_level_at_the_corner_frequency(self):
        for kind, expected in ((CrossoverType.BUTTERWORTH_24, -3.01), (CrossoverType.BESSEL_24, -3.01),
                               (CrossoverType.LINKWITZ_24, -6.02), (CrossoverType.BUTTERWORTH_48, -3.01)):
            for high_pass in (True, False):
                with self.subTest(kind=kind.name, high_pass=high_pass):
                    self.assertAlmostEqual(response.crossover_db(Crossover(kind, 1000), 1000, high_pass),
                                           expected, places=2)

    def test_slope_per_octave(self):
        for kind, slope in ((CrossoverType.BUTTERWORTH_12, 12), (CrossoverType.LINKWITZ_24, 24),
                            (CrossoverType.BUTTERWORTH_48, 48), (CrossoverType.BESSEL_36, 36)):
            low, high = Crossover(kind, 100), Crossover(kind, 10000)
            low_pass_drop = response.crossover_db(low, 800, False) - response.crossover_db(low, 1600, False)
            high_pass_drop = response.crossover_db(high, 1250, True) - response.crossover_db(high, 625, True)
            self.assertAlmostEqual(low_pass_drop, slope, delta=1.0)
            self.assertAlmostEqual(high_pass_drop, slope, delta=1.0)

    def test_pass_band_is_flat_and_bypass_does_nothing(self):
        self.assertAlmostEqual(response.crossover_db(Crossover(CrossoverType.LINKWITZ_48, 80), 5000, True), 0, places=3)
        self.assertEqual(response.crossover_db(Crossover(CrossoverType.BYPASS, 80), 20, True), 0.0)
        self.assertEqual(response.crossover_db(Crossover(99, 80), 20, True), 0.0)


class ChannelTest(unittest.TestCase):
    def test_parts_add_up_and_bypass_removes_the_bands(self):
        settings = ChannelSettings(
            high_pass=Crossover(CrossoverType.LINKWITZ_24, 1000),
            bands=[PeqBand(PeqType.PEQ, 1000, 6.0, 3.0), PeqBand(PeqType.PEQ, 1000, -2.0, 3.0)],
        )
        self.assertAlmostEqual(response.channel_response_db(settings, 1000), -6.02 + 6 - 2, places=2)
        settings.eq_bypassed = True
        self.assertAlmostEqual(response.channel_response_db(settings, 1000), -6.02, places=2)


class PhaseAndPathTest(unittest.TestCase):
    def test_phase_of_textbook_filters_at_the_corner(self):
        phase = lambda kind, high: response.phase_degrees(  # noqa: E731
            response.crossover_response(Crossover(kind, 1000), 1000, high))
        self.assertAlmostEqual(phase(CrossoverType.BUTTERWORTH_12, False), -90, places=3)
        self.assertAlmostEqual(phase(CrossoverType.BUTTERWORTH_12, True), 90, places=3)
        self.assertAlmostEqual(abs(phase(CrossoverType.LINKWITZ_24, False)), 180, places=3)

    def test_linkwitz_riley_crossover_sums_flat(self):
        """The reason this alignment exists: low + high add up to constant level."""
        kind = CrossoverType.LINKWITZ_24
        low = ChannelSettings(low_pass=Crossover(kind, 1000))
        high = ChannelSettings(high_pass=Crossover(kind, 1000))
        for hz in (100, 700, 1000, 1400, 9000):
            total = response.output_response(low, hz) + response.output_response(high, hz)
            self.assertAlmostEqual(response.decibels(total), 0.0, places=6)
        high.inverted = True  # wrong polarity on one driver: a deep notch at the crossover
        total = response.output_response(low, 1000) + response.output_response(high, 1000)
        self.assertLess(response.decibels(total), -60)

    def test_level_delay_mute_and_bypassed_band_enter_the_output_response(self):
        channel = ChannelSettings(level_db=-6.0, delay_ms=0.5, bands=[PeqBand(PeqType.PEQ, 1000, 6.0, 3.0)])
        value = response.output_response(channel, 1000)
        self.assertAlmostEqual(response.decibels(value), 0.0, places=6)          # -6 dB level + 6 dB band
        self.assertAlmostEqual(abs(response.phase_degrees(value)), 180, places=6)  # 0.5 ms = half a period
        channel.bands[0].bypassed = True
        self.assertAlmostEqual(response.decibels(response.output_response(channel, 1000)), -6.0, places=6)
        channel.muted = True
        self.assertEqual(response.output_response(channel, 1000), 0)

    def test_bandwidth_in_octaves(self):
        self.assertAlmostEqual(response.bandwidth_octaves(1.414), 1.0, places=2)
        self.assertAlmostEqual(response.bandwidth_octaves(4.318), 1 / 3, places=2)


if __name__ == "__main__":
    unittest.main()
