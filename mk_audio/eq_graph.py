"""A window that draws the frequency response of one channel's EQ settings.

Display only: it reads the values currently on the channel page and redraws
when they change. Nothing can be edited here and nothing is sent.
"""

from __future__ import annotations

import math
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from . import response
from .commands import FREQUENCY_HZ_RANGE, CrossoverType
from .settings import ChannelSettings

REFRESH_INTERVAL_MS = 400
POINTS_PER_OCTAVE = 72  # the original program samples its curve at this density
DB_RANGE = (-24.0, 18.0)
DB_GRID_STEP = 6
FREQUENCY_GRID_HZ = (20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000)
MARGIN_LEFT, MARGIN_RIGHT, MARGIN_TOP, MARGIN_BOTTOM = 48, 16, 16, 30
MARKER_RADIUS = 9
CROSSOVER_GRAB_PX = 5

BACKGROUND = "#1e1e24"
GRID = "#3a3a44"
ZERO_LINE = "#6c6c7a"
AXIS_TEXT = "#b8b8c4"
CURVE = "#4fc3f7"
MARKER = "#ffb74d"
MARKER_INACTIVE = "#6c6c7a"
MARKER_TEXT = "#1e1e24"
CROSSOVER = "#ef9a9a"

NOTE = "EQ bands as the original program draws them; the crossover is a generic model."


class EqGraphWindow(tk.Toplevel):
    """Shows the response for the settings ``read_settings`` returns."""

    def __init__(self, parent: tk.Misc, title: str, read_settings: Callable[[], ChannelSettings]) -> None:
        super().__init__(parent)
        self.title(f"EQ response - {title}")
        self.minsize(640, 360)
        self.geometry("900x480")
        self._read_settings = read_settings
        self._drawn: tuple | None = None
        self._settings: ChannelSettings | None = None
        self._summary = ""
        self._message = tk.StringVar()

        self._canvas = tk.Canvas(self, background=BACKGROUND, highlightthickness=0)
        self._canvas.pack(fill="both", expand=True)
        ttk.Label(self, textvariable=self._message, padding=(8, 4)).pack(fill="x")
        ttk.Label(self, text=NOTE, padding=(8, 0, 8, 6), foreground="#5e5c64").pack(fill="x")
        self._canvas.bind("<Configure>", lambda _event: self._redraw(force=True))
        self._canvas.bind("<Motion>", lambda event: self._show_details(event.x, event.y))
        self._canvas.bind("<Leave>", lambda _event: self._message.set(self._summary))
        self._refresh()

    # --- keeping up with the channel page -------------------------------------

    def _refresh(self) -> None:
        self._redraw()
        self.after(REFRESH_INTERVAL_MS, self._refresh)

    def _redraw(self, force: bool = False) -> None:
        try:
            settings = self._read_settings()
        except ValueError as error:
            self._message.set(f"Cannot draw: {error}")
            return
        size = self._canvas.winfo_width(), self._canvas.winfo_height()
        state = (repr(settings), size)
        if force or state != self._drawn:
            self._drawn = state
            self._draw(settings, *size)

    # --- coordinates ------------------------------------------------------------

    def _x(self, hz: float, width: int) -> float:
        low, high = (math.log10(limit) for limit in FREQUENCY_HZ_RANGE)
        span = width - MARGIN_LEFT - MARGIN_RIGHT
        return MARGIN_LEFT + span * (math.log10(hz) - low) / (high - low)

    def _y(self, db: float, height: int) -> float:
        low, high = DB_RANGE
        span = height - MARGIN_TOP - MARGIN_BOTTOM
        return MARGIN_TOP + span * (high - min(max(db, low), high)) / (high - low)

    # --- drawing ----------------------------------------------------------------

    def _draw(self, settings: ChannelSettings, width: int, height: int) -> None:
        canvas = self._canvas
        canvas.delete("all")
        if width <= MARGIN_LEFT + MARGIN_RIGHT or height <= MARGIN_TOP + MARGIN_BOTTOM:
            return
        self._draw_grid(width, height)
        self._draw_crossover_marks(settings, width, height)
        self._draw_curve(settings, width, height)
        self._draw_band_markers(settings, width, height)
        self._settings = settings
        self._summary = self._describe(settings)
        self._message.set(self._summary)

    def _draw_grid(self, width: int, height: int) -> None:
        canvas, bottom = self._canvas, height - MARGIN_BOTTOM
        for hz in FREQUENCY_GRID_HZ:
            x = self._x(hz, width)
            canvas.create_line(x, MARGIN_TOP, x, bottom, fill=GRID)
            label = f"{hz // 1000}k" if hz >= 1000 else str(hz)
            canvas.create_text(x, bottom + 12, text=label, fill=AXIS_TEXT)
        db = math.ceil(DB_RANGE[0] / DB_GRID_STEP) * DB_GRID_STEP
        while db <= DB_RANGE[1]:
            y = self._y(db, height)
            canvas.create_line(MARGIN_LEFT, y, width - MARGIN_RIGHT, y, fill=ZERO_LINE if db == 0 else GRID)
            canvas.create_text(MARGIN_LEFT - 8, y, text=f"{db:+d}" if db else "0 dB", fill=AXIS_TEXT, anchor="e")
            db += DB_GRID_STEP

    def _draw_curve(self, settings: ChannelSettings, width: int, height: int) -> None:
        low, high = FREQUENCY_HZ_RANGE
        steps = math.ceil(math.log2(high / low) * POINTS_PER_OCTAVE)
        points: list[float] = []
        for step in range(steps + 1):
            hz = min(low * 2 ** (step / POINTS_PER_OCTAVE), high)
            points += [self._x(hz, width), self._y(response.channel_response_db(settings, hz), height)]
        self._canvas.create_line(*points, fill=CURVE, width=2, smooth=True)

    def _draw_crossover_marks(self, settings: ChannelSettings, width: int, height: int) -> None:
        for crossover in (settings.high_pass, settings.low_pass):
            if crossover.kind != CrossoverType.BYPASS:
                x = self._x(min(max(crossover.frequency_hz, FREQUENCY_HZ_RANGE[0]), FREQUENCY_HZ_RANGE[1]), width)
                self._canvas.create_line(x, MARGIN_TOP, x, height - MARGIN_BOTTOM, fill=CROSSOVER, dash=(4, 4))

    def _draw_band_markers(self, settings: ChannelSettings, width: int, height: int) -> None:
        """One numbered dot per band at its frequency and gain."""
        active = not settings.eq_bypassed
        for number, band in enumerate(settings.bands, start=1):
            hz = min(max(band.frequency_hz, FREQUENCY_HZ_RANGE[0]), FREQUENCY_HZ_RANGE[1])
            x, y = self._x(hz, width), self._y(band.gain_db, height)
            fill = MARKER if active and response.is_known(band) else MARKER_INACTIVE
            self._canvas.create_oval(x - MARKER_RADIUS, y - MARKER_RADIUS, x + MARKER_RADIUS, y + MARKER_RADIUS,
                                     fill=fill, outline=BACKGROUND)
            self._canvas.create_text(x, y, text=str(number), fill=MARKER_TEXT, font=("TkDefaultFont", 8, "bold"))

    # --- details under the pointer ----------------------------------------------

    def _show_details(self, x: float, y: float) -> None:
        """Like the original's tooltip: name what the pointer is on."""
        self._message.set(self._details_at(x, y) or self._summary)

    def _details_at(self, x: float, y: float) -> str | None:
        settings = self._settings
        if settings is None:
            return None
        width, height = self._canvas.winfo_width(), self._canvas.winfo_height()
        for number, band in reversed(list(enumerate(settings.bands, start=1))):  # topmost dot first
            hz = min(max(band.frequency_hz, FREQUENCY_HZ_RANGE[0]), FREQUENCY_HZ_RANGE[1])
            if math.hypot(x - self._x(hz, width), y - self._y(band.gain_db, height)) <= MARKER_RADIUS:
                return (f"Band {number} (Gain: {band.gain_db:g} dB, Q: {band.q:g}, "
                        f"Freq: {band.frequency_hz:g} Hz)")
        for name, crossover in (("High pass", settings.high_pass), ("Low pass", settings.low_pass)):
            if crossover.kind == CrossoverType.BYPASS:
                continue
            hz = min(max(crossover.frequency_hz, FREQUENCY_HZ_RANGE[0]), FREQUENCY_HZ_RANGE[1])
            if abs(x - self._x(hz, width)) <= CROSSOVER_GRAB_PX:
                known = crossover.kind in set(CrossoverType)
                kind = CrossoverType(crossover.kind).label if known else f"unknown type {crossover.kind}"
                return f"{name} ({kind}, Freq: {crossover.frequency_hz:g} Hz)"
        return None

    @staticmethod
    def _describe(settings: ChannelSettings) -> str:
        notes = []
        if settings.eq_bypassed:
            notes.append("EQ is bypassed: the bands (grey) do not contribute")
        unknown = [str(number) for number, band in enumerate(settings.bands, start=1)
                   if not response.is_known(band)]
        if unknown:
            notes.append(f"band {', '.join(unknown)}: unknown filter type, not drawn")
        if settings.high_pass.kind != CrossoverType.BYPASS or settings.low_pass.kind != CrossoverType.BYPASS:
            notes.append("dashed lines: crossover frequencies")
        notes.append("point at a dot or dashed line for its values")
        return "; ".join(notes)
