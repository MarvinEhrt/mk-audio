import os
import tempfile
import unittest

from mk_audio import commands, settings
from tests import dump_builder


class DumpTest(unittest.TestCase):
    def setUp(self):
        self.device = settings.parse_dump(dump_builder.build())

    def test_device_level_fields(self):
        self.assertEqual(self.device.device_name, dump_builder.DEVICE_NAME)
        self.assertEqual(self.device.current_preset, 2)
        self.assertEqual(self.device.preset_names, dump_builder.PRESET_NAMES)
        self.assertEqual(len(self.device.channels), 4)

    def test_input_channel(self):
        channel = self.device.channels[1]
        self.assertEqual((channel.level_db, channel.muted, channel.inverted, channel.delay_ms),
                         (0.0, True, False, 2.5))
        self.assertEqual(channel.high_pass, settings.Crossover(commands.CrossoverType.LINKWITZ_24, 80))
        self.assertEqual(channel.low_pass, settings.Crossover(commands.CrossoverType.BUTTERWORTH_48, 16000))
        self.assertTrue(channel.eq_bypassed)
        self.assertEqual(len(channel.bands), 7)
        self.assertEqual(channel.bands[6], settings.PeqBand(kind=0, frequency_hz=700, gain_db=0.6, q=3.0))
        self.assertEqual(channel.gate, settings.NoiseGate(True, -80, 5, 100))
        self.assertIsNone(channel.compressor)

    def test_output_channel(self):
        channel = self.device.channels[3]
        self.assertEqual((channel.level_db, channel.inverted, channel.delay_ms), (-5.0, True, 12.3))
        self.assertEqual(len(channel.bands), 15)
        self.assertAlmostEqual(channel.bands[14].gain_db, 1.4)
        self.assertEqual(channel.bands[14].frequency_hz, 1500)
        self.assertEqual(channel.compressor, settings.Compressor(True, -20, 40, 10, 50))
        self.assertEqual(channel.fed_by_inputs, [True, False])
        self.assertEqual(channel.fir, settings.Fir(mode=commands.FirMode.BAND_PASS, taps=512,
                                                   window=commands.FirWindow.KAISER, low_hz=100,
                                                   high_hz=8000, min_db=60, bypassed=True))

    def test_decoded_values_encode_back_to_the_same_bytes(self):
        out = commands.CHANNELS[3]
        channel = self.device.channels[3]
        self.assertEqual(commands.level(out, channel.level_db).hex(), "010101028a")
        self.assertEqual(commands.delay(out, channel.delay_ms).hex(), "070101007b")
        band = channel.bands[14]
        body = commands.peq_band(out, 14, commands.PeqType(band.kind), band.frequency_hz, band.gain_db, band.q)
        self.assertEqual(body.hex(), "040601010e02861e05dc")

    def test_short_dump_is_rejected(self):
        with self.assertRaises(ValueError):
            settings.parse_dump(dump_builder.build()[:0x153])

    def test_dump_without_preset_names_is_accepted(self):
        device = settings.parse_dump(dump_builder.build()[:0x154])
        self.assertEqual(device.preset_names, [""] * 8)

    def test_cut_off_preset_name_is_not_shown_as_a_fragment(self):
        device = settings.parse_dump(dump_builder.build()[:0x154 + 20 + 3])
        self.assertEqual(device.preset_names, ["Rock"] + [""] * 7)

    def test_level_off(self):
        dump = bytearray(dump_builder.build())
        dump[0:2] = b"\x00\x00"
        self.assertIsNone(settings.parse_dump(bytes(dump)).channels[0].level_db)


class SettingsFileTest(unittest.TestCase):
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "settings.json")
            settings.save_file(path, self.device)
            self.assertEqual(settings.load_file(path), self.device)

    def setUp(self):
        self.device = settings.parse_dump(dump_builder.build())

    def _load_text(self, text: str):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "file.json")
            with open(path, "w", encoding="utf-8") as file:
                file.write(text)
            return settings.load_file(path)

    def test_file_of_the_previous_format_still_loads(self):
        import dataclasses
        import json
        plain = dataclasses.asdict(self.device)
        for channel in plain["channels"]:
            for band in channel["bands"]:
                del band["bypassed"]
        loaded = self._load_text(json.dumps({"format": "mk-audio-settings/1", "settings": plain}))
        self.assertEqual(loaded, self.device)

    def test_file_with_the_removed_signal_source_field_still_loads(self):
        import dataclasses
        import json
        plain = dataclasses.asdict(self.device)
        for index, channel in enumerate(plain["channels"]):
            channel["sine_source"] = False if index < 2 else None  # written by an earlier version
        loaded = self._load_text(json.dumps({"format": "mk-audio-settings/2", "settings": plain}))
        self.assertEqual(loaded, self.device)

    def test_foreign_file_is_rejected(self):
        for text in ('{"hello": 1}', "[]", "not json", "[" * 100000):
            with self.assertRaises(ValueError):
                self._load_text(text)

    def test_damaged_files_are_rejected_before_anything_is_shown(self):
        import dataclasses
        import json
        good = {"format": "mk-audio-settings/2", "settings": dataclasses.asdict(self.device)}

        def damaged(change):
            document = json.loads(json.dumps(good))
            change(document["settings"])
            return json.dumps(document)

        changes = {
            "bands missing": lambda s: s["channels"][0].update(bands=None),
            "too few bands": lambda s: s["channels"][2].update(bands=s["channels"][2]["bands"][:3]),
            "text for number": lambda s: s["channels"][0]["bands"][0].update(q="abc"),
            "null number": lambda s: s["channels"][0]["bands"][0].update(q=None),
            "bool for number": lambda s: s["channels"][0].update(delay_ms=True),
            "number for bool": lambda s: s["channels"][0].update(muted=1),
            "missing crossover": lambda s: s["channels"][0].update(high_pass=None),
            "missing field": lambda s: s["channels"][0].pop("muted"),
            "short route list": lambda s: s["channels"][2].update(fed_by_inputs=[True]),
            "channels reversed": lambda s: s["channels"].reverse(),
            "preset as text": lambda s: s.update(current_preset="3"),
            "preset names as text": lambda s: s.update(preset_names="abc"),
            "seven presets": lambda s: s.update(preset_names=[""] * 7),
        }
        for name, change in changes.items():
            with self.subTest(name), self.assertRaises(ValueError):
                self._load_text(damaged(change))
        self.assertEqual(self._load_text(json.dumps(good)), self.device)


if __name__ == "__main__":
    unittest.main()
