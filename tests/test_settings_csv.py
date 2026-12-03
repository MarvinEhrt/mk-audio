import csv
import os
import tempfile
import unittest

from mk_audio import settings, settings_csv
from tests import dump_builder


class CsvExportTest(unittest.TestCase):
    def setUp(self):
        self.device = settings.parse_dump(dump_builder.build())
        self.device.channels[3].fir.mode = 5  # a value this tool has no name for
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "settings.csv")
            settings_csv.export_file(path, self.device)
            with open(path, encoding="utf-8-sig", newline="") as file:
                self.table = list(csv.reader(file))

    def value(self, channel, group, band, parameter):
        matches = [row for row in self.table if row[:4] == [channel, group, band, parameter]]
        self.assertEqual(len(matches), 1, f"{channel}/{group}/{band}/{parameter}")
        return matches[0][4:]

    def test_header_and_size(self):
        self.assertEqual(self.table[0], list(settings_csv.HEADER))
        self.assertTrue(all(len(row) == len(settings_csv.HEADER) for row in self.table))
        eq_rows = [row for row in self.table if row[1] == "EQ" and row[2]]
        self.assertEqual(len([row for row in self.table if row[1] == "Crossover"]), 4 * 2 * 3)
        self.assertEqual(len(eq_rows), (7 + 7 + 15 + 15) * 5)

    def test_values_are_written_in_user_units_and_by_name(self):
        self.assertEqual(self.value("Device", "Amplifier", "", "name"), [dump_builder.DEVICE_NAME, ""])
        self.assertEqual(self.value("Device", "Presets", "8", "name"), ["Käse", ""])
        self.assertEqual(self.value("Device", "Presets", "", "active preset"), ["2", ""])
        self.assertEqual(self.value("In A", "Level", "", "volume"), ["0.0", "dB"])
        self.assertEqual(self.value("In A", "Level", "", "muted"), ["yes", ""])
        self.assertEqual(self.value("In B", "Crossover", "high pass", "family"), ["Linkwitz", ""])
        self.assertEqual(self.value("In B", "Crossover", "high pass", "slope"), ["24", "dB/oct"])
        self.assertEqual(self.value("In B", "Crossover", "high pass", "frequency"), ["80", "Hz"])
        self.assertEqual(self.value("In B", "Crossover", "low pass", "family"), ["Butterworth", ""])
        self.assertEqual(self.value("In B", "Crossover", "low pass", "slope"), ["48", "dB/oct"])
        self.assertEqual(self.value("In B", "Noise gate", "", "threshold"), ["-80", "dB"])
        self.assertEqual(self.value("Out 2", "Level", "", "polarity"), ["180", "deg"])
        self.assertEqual(self.value("Out 2", "Level", "", "delay"), ["12.3", "ms"])
        self.assertEqual(self.value("Out 2", "EQ", "15", "gain"), ["1.4", "dB"])
        self.assertEqual(self.value("Out 2", "EQ", "15", "type"), ["High shelf", ""])
        self.assertEqual(self.value("Out 1", "Compressor", "", "ratio"), ["40", "0-100"])
        self.assertEqual(self.value("Out 1", "FIR", "", "window"), ["Kaiser", ""])
        self.assertEqual(self.value("Out 1", "Routing", "In A", "connected"), ["yes", ""])
        self.assertEqual(self.value("Out 1", "Routing", "In B", "connected"), ["no", ""])

    def test_unknown_and_switched_off_values_stay_visible(self):
        self.assertEqual(self.value("Out 2", "FIR", "", "type"), ["unknown (5)", ""])
        self.device.channels[0].level_db = None
        self.assertIn(("In A", "Level", "", "volume", "off", "dB"), list(settings_csv.rows(self.device)))

    def test_no_value_mixes_a_name_with_a_number(self):
        """Names and numbers that share a field in the user interface get rows of their own."""
        import re
        for row in self.table[1:]:
            value = row[4]
            if row[3] == "name" or value.startswith("unknown ("):
                continue  # free text typed by the user; the raw number of an unknown selector value
            self.assertIsNone(re.search(r"[A-Za-z].*\d|\d.*[A-Za-z]", value), row)

    def test_bypassed_and_unknown_crossover_have_no_slope(self):
        self.device.channels[0].high_pass.kind = 0
        self.device.channels[0].low_pass.kind = 99
        table = {row[:4]: row[4:] for row in settings_csv.rows(self.device)}
        self.assertEqual(table[("In A", "Crossover", "high pass", "family")], ("Bypass", ""))
        self.assertEqual(table[("In A", "Crossover", "high pass", "slope")], ("", "dB/oct"))
        self.assertEqual(table[("In A", "Crossover", "low pass", "family")], ("unknown (99)", ""))
        self.assertEqual(table[("In A", "Crossover", "low pass", "slope")], ("", "dB/oct"))

    def test_parts_a_channel_does_not_have_are_left_out(self):
        groups = lambda channel: {row[1] for row in self.table if row[0] == channel}  # noqa: E731
        self.assertEqual(groups("In A"), {"Level", "Crossover", "EQ", "Noise gate"})
        self.assertEqual(groups("Out 1"), {"Level", "Crossover", "EQ", "Compressor", "FIR", "Routing"})


if __name__ == "__main__":
    unittest.main()
