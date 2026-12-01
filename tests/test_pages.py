"""Behaviour of the channel pages and the graph; needs a display (e.g. ``xvfb-run``)."""

import tkinter as tk
import unittest
from tkinter import messagebox

from mk_audio import channel_page, commands, settings
from mk_audio.channel_page import ChannelPage
from mk_audio.commands import CHANNELS

try:
    _probe = tk.Tk()
    _probe.destroy()
    HAVE_DISPLAY = True
except tk.TclError:
    HAVE_DISPLAY = False

IN_A, IN_B, OUT_1, OUT_2 = CHANNELS


@unittest.skipUnless(HAVE_DISPLAY, "no display")
class PageTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.sent: list[str] = []
        self.connected = True
        self.pages = [
            ChannelPage(self.root, channel, lambda bodies: self.sent.extend(b.hex() for b in bodies),
                        lambda: self.connected)
            for channel in CHANNELS
        ]
        for first, second in ((0, 1), (2, 3)):
            self.pages[first].set_partner(self.pages[second])
            self.pages[second].set_partner(self.pages[first])
        for page, channel in zip(self.pages, CHANNELS):
            page.show(settings.default_channel_settings(channel))
        self._asked = messagebox.askokcancel
        messagebox.askokcancel = lambda *args, **kwargs: True
        self.addCleanup(setattr, messagebox, "askokcancel", self._asked)
        self.addCleanup(self.root.destroy)

    def polls(self, count: int = 3) -> None:
        """Let the pages' timers run ``count`` times."""
        for _ in range(count):
            self.root.after(channel_page.LIVE_POLL_MS + 30, self.root.quit)
            self.root.mainloop()

    # --- live mode ---------------------------------------------------------------

    def test_nothing_is_sent_without_live_mode(self):
        self.pages[2].set_band(3, 1000, 6.0, 2.0)
        self.polls()
        self.assertEqual(self.sent, [])

    def test_live_mode_sends_a_settled_change_once(self):
        page = self.pages[2]
        page._live.set(True)
        page._reset_baseline()
        self.polls()
        self.assertEqual(self.sent, [], "switching live mode on sends nothing")
        page.set_band(3, 1000, 6.0, 2.0)
        self.polls(4)
        self.assertEqual(self.sent, [commands.peq_band(OUT_1, 3, commands.PeqType.PEQ, 1000, 6.0, 2.0).hex()])

    def test_live_mode_waits_while_a_value_keeps_changing(self):
        page = self.pages[2]
        page._live.set(True)
        for gain in (1.0, 2.0, 3.0, 4.0):  # changes on every poll, like typing or dragging
            page.set_band(0, 50, gain, 3.0)
            self.polls(1)
        self.assertEqual(self.sent, [])
        self.polls(3)
        self.assertEqual(self.sent, [commands.peq_band(OUT_1, 0, commands.PeqType.PEQ, 50, 4.0, 3.0).hex()])

    def test_live_mode_does_not_send_invalid_or_amplifier_values(self):
        page = self.pages[0]
        page._live.set(True)
        page._sections[0].level._variable.set("abc")
        self.polls()
        loaded = settings.default_channel_settings(IN_A)
        loaded.level_db = -12.0
        page.show(loaded)  # e.g. settings just read from the amplifier
        self.polls()
        self.assertEqual(self.sent, [])

    def test_live_mode_does_not_queue_changes_while_disconnected(self):
        page = self.pages[2]
        page._live.set(True)
        self.connected = False
        page.set_band(1, 80, 3.0, 3.0)
        self.polls()
        self.connected = True
        self.polls()
        self.assertEqual(self.sent, [])

    def test_sine_generator_is_never_sent_by_live_mode(self):
        page = self.pages[0]
        page._live.set(True)
        page._sections[-2].sine.set(True) if hasattr(page._sections[-2], "sine") else self.fail("no source section")
        self.polls(4)
        self.assertEqual(self.sent, [])
        page._sections[-2]._send()
        self.assertEqual(self.sent, ["d4000001", "01000000c8"])  # source first, then -50 dB

    # --- link, copy, flat ------------------------------------------------------------

    def test_link_mirrors_changes_and_the_partner_sends_them_live(self):
        out_1, out_2 = self.pages[2], self.pages[3]
        out_1._live.set(True)
        out_2._live.set(True)
        out_1._linked.set(True)
        out_1._link_changed()
        self.assertTrue(out_2._linked.value())
        self.polls()
        self.sent.clear()
        out_1.set_band(2, 120, -3.0, 1.5)
        self.polls(5)
        self.assertEqual(out_2.collect().bands[2], settings.PeqBand(0, 120, -3.0, 1.5))
        self.assertCountEqual(self.sent, [
            commands.peq_band(OUT_1, 2, commands.PeqType.PEQ, 120, -3.0, 1.5).hex(),
            commands.peq_band(OUT_2, 2, commands.PeqType.PEQ, 120, -3.0, 1.5).hex(),
        ])
        out_2.set_band(5, 700, 2.0, 3.0)  # the link works in both directions
        self.polls(3)
        self.assertEqual(out_1.collect().bands[5].gain_db, 2.0)

    def test_copy_and_flat_change_the_page_only(self):
        in_a, in_b = self.pages[0], self.pages[1]
        in_a.set_band(1, 90, 5.0, 2.0)
        in_b._copy_from_partner()
        self.assertEqual(in_b.collect().bands[1], settings.PeqBand(0, 90, 5.0, 2.0))
        in_b._peq.flatten()
        self.assertEqual([band.gain_db for band in in_b.collect().bands], [0.0] * 7)
        self.polls()
        self.assertEqual(self.sent, [])

    # --- single rows ---------------------------------------------------------------

    def test_band_bypass_has_its_own_send(self):
        page = self.pages[0]
        row = page._peq.rows[4]
        row.bypassed.set(True)
        self.assertEqual([body.hex() for body in [row.command()]],
                         [commands.peq_band(IN_A, 4, commands.PeqType.PEQ, 512, 0.0, 3.0).hex()])
        self.assertEqual(row.bypass_command().hex(), "040800000401")

    def test_delay_can_be_entered_as_a_distance(self):
        level = self.pages[2]._sections[0]
        level.delay_unit.set("m")
        level._convert_delay_entry()
        level.delay.set(3.43)
        self.assertAlmostEqual(self.pages[2].collect().delay_ms, 10.0, places=1)  # 343 m/s at 20 C
        level.temperature.set(0)
        self.assertAlmostEqual(self.pages[2].collect().delay_ms, 10.4, places=1)  # sound is slower in the cold
        level.delay_unit.set("ms")
        level._convert_delay_entry()
        self.assertAlmostEqual(level.delay.value(), 10.4, places=1)
        level.delay_unit.set("m")
        level._convert_delay_entry()
        level.delay.set(50)
        with self.assertRaises(ValueError):
            self.pages[2].collect()

    # --- graph ---------------------------------------------------------------------

    def _graph(self, index: int):
        page = self.pages[index]
        page._show_graph()
        graph = page._graph
        graph.geometry("900x500+0+0")
        for _ in range(4):
            self.root.update()
        graph._redraw()
        return page, graph

    def test_dragging_a_dot_moves_the_band_on_the_page(self):
        page, graph = self._graph(2)
        width, height = graph._canvas.winfo_width(), graph._canvas.winfo_height()
        band = page.collect().bands[6]
        graph._start_drag(graph._x(band.frequency_hz, width), graph._y(band.gain_db, height))
        graph._drag(graph._x(2500, width), graph._y(-6.0, height))
        graph._end_drag()
        moved = page.collect().bands[6]
        self.assertAlmostEqual(moved.frequency_hz, 2500, delta=30)
        self.assertAlmostEqual(moved.gain_db, -6.0, delta=0.2)
        self.assertEqual(moved.q, band.q)
        graph._drag(10, 10)  # no button down any more: nothing moves
        self.assertEqual(page.collect().bands[6], moved)
        self.polls()
        self.assertEqual(self.sent, [], "dragging alone sends nothing")

    def test_wheel_changes_q_and_drag_is_limited_to_the_gain_range(self):
        page, graph = self._graph(0)
        width, height = graph._canvas.winfo_width(), graph._canvas.winfo_height()
        band = page.collect().bands[0]
        x, y = graph._x(band.frequency_hz, width), graph._y(band.gain_db, height)
        graph._turn_wheel(x, y, True)
        self.assertAlmostEqual(page.collect().bands[0].q, 3.3)
        graph._turn_wheel(x, y, False)
        graph._turn_wheel(x, y, False)
        self.assertAlmostEqual(page.collect().bands[0].q, 2.7)
        graph._start_drag(x, y)
        graph._drag(x, 0)
        self.assertEqual(page.collect().bands[0].gain_db, 12.0)

    def test_sum_view_is_offered_for_outputs_only(self):
        _page, output_graph = self._graph(2)
        _page, input_graph = self._graph(0)
        self.assertIsNotNone(output_graph._read_partner)
        self.assertIsNone(input_graph._read_partner)
        output_graph._show_sum.set(True)
        output_graph._redraw()
        self.assertIn("their sum", output_graph._message.get())


if __name__ == "__main__":
    unittest.main()
