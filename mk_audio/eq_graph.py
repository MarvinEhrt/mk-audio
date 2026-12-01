"""A window that draws, and lets you shape, the response of one channel's EQ.

It always shows the values currently on the channel page. Dragging a band dot
or turning the wheel over it changes that band *on the page*; whether that is
sent is decided there (Send button or live mode), never here.
"""

from __future__ import annotations

import math
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from . import commands, response
from .commands import FREQUENCY_HZ_RANGE, CrossoverType
from .settings import ChannelSettings

REFRESH_INTERVAL_MS = 300
POINTS_PER_OCTAVE = 72  # the original program samples its curve at this density
DB_RANGE = (-24.0, 18.0)
DB_GRID_STEP = 6
PHASE_RANGE = (-180.0, 180.0)
FREQUENCY_GRID_HZ = (20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000)
MARGIN_LEFT, MARGIN_RIGHT, MARGIN_TOP, MARGIN_BOTTOM = 48, 48, 16, 30
MARKER_RADIUS = 9
CROSSOVER_GRAB_PX = 5
Q_WHEEL_FACTOR = 1.1

BACKGROUND = "#1e1e24"
GRID = "#3a3a44"
ZERO_LINE = "#6c6c7a"
AXIS_TEXT = "#b8b8c4"
CURVE = "#4fc3f7"
PARTNER_CURVE = "#7986cb"
SUM_CURVE = "#ffffff"
PHASE_CURVE = "#ba68c8"
MARKER = "#ffb74d"
MARKER_INACTIVE = "#6c6c7a"
MARKER_TEXT = "#1e1e24"
CROSSOVER = "#ef9a9a"

NOTE = "EQ bands as the original program draws them; crossover: generic model; the FIR filter is not included."

BandWriter = Callable[[int, float, float, float], None]  # band index, Hz, dB, Q
Reader = Callable[[], ChannelSettings]
Curve = Callable[[float], complex]


class EqGraphWindow(tk.Toplevel):
    def __init__(self, parent: tk.Misc, title: str, read_settings: Reader, write_band: BandWriter | None = None,
                 partner_name: str | None = None, read_partner: Reader | None = None) -> None:
        super().__init__(parent)
        self.title(f"EQ response - {title}")
        self.minsize(680, 400)
        self.geometry("940x520")
        self._channel_name = title
        self._partner_name = partner_name
        self._read_settings = read_settings
        self._read_partner = read_partner
        self._write_band = write_band
        self._drawn: tuple | None = None
        self._settings: ChannelSettings | None = None
        self._dragged_band: int | None = None
        self._summary = ""
        self._message = tk.StringVar()
        self._show_phase = tk.BooleanVar(value=True)
        self._whole_path = tk.BooleanVar(value=False)
        self._show_sum = tk.BooleanVar(value=False)

        options = ttk.Frame(self, padding=(8, 6, 8, 2))
        options.pack(fill="x")
        for text, variable in (("Phase", self._show_phase),
                               ("Include volume, polarity and delay", self._whole_path)):
            ttk.Checkbutton(options, text=text, variable=variable, command=self._redraw).pack(side="left", padx=(0, 12))
        if read_partner is not None:
            ttk.Checkbutton(options, text=f"Sum with {partner_name}", variable=self._show_sum,
                            command=self._redraw).pack(side="left")

        self._canvas = tk.Canvas(self, background=BACKGROUND, highlightthickness=0)
        self._canvas.pack(fill="both", expand=True)
        ttk.Label(self, textvariable=self._message, padding=(8, 4)).pack(fill="x")
        ttk.Label(self, text=NOTE, padding=(8, 0, 8, 6), foreground="#5e5c64").pack(fill="x")
        canvas = self._canvas
        canvas.bind("<Configure>", lambda _event: self._redraw())
        canvas.bind("<Motion>", lambda event: self._show_details(event.x, event.y))
        canvas.bind("<Leave>", lambda _event: self._message.set(self._summary))
        if write_band is not None:
            canvas.bind("<ButtonPress-1>", lambda event: self._start_drag(event.x, event.y))
            canvas.bind("<B1-Motion>", lambda event: self._drag(event.x, event.y))
            canvas.bind("<ButtonRelease-1>", lambda _event: self._end_drag())
            canvas.bind("<MouseWheel>", lambda event: self._turn_wheel(event.x, event.y, event.delta > 0))
            canvas.bind("<Button-4>", lambda event: self._turn_wheel(event.x, event.y, True))  # X11 wheel up
            canvas.bind("<Button-5>", lambda event: self._turn_wheel(event.x, event.y, False))
        self._refresh()

    # --- keeping up with the channel page -------------------------------------

    def _refresh(self) -> None:
        self._redraw()
        self._refresh_job = self.after(REFRESH_INTERVAL_MS, self._refresh)

    def destroy(self) -> None:
        self.after_cancel(self._refresh_job)
        super().destroy()

    def _redraw(self) -> None:
        try:
            settings = self._read_settings()
            partner = self._read_partner() if self._read_partner and self._show_sum.get() else None
        except ValueError as error:
            self._message.set(f"Cannot draw: {error}")
            return
        size = self._canvas.winfo_width(), self._canvas.winfo_height()
        state = (repr(settings), repr(partner), size, self._show_phase.get(), self._whole_path.get())
        if state != self._drawn:
            self._drawn = state
            self._draw(settings, partner, *size)

    # --- coordinates ------------------------------------------------------------

    @staticmethod
    def _clamp(value: float, limits: tuple[float, float]) -> float:
        return min(max(value, limits[0]), limits[1])

    def _x(self, hz: float, width: int) -> float:
        low, high = (math.log10(limit) for limit in FREQUENCY_HZ_RANGE)
        span = width - MARGIN_LEFT - MARGIN_RIGHT
        return MARGIN_LEFT + span * (math.log10(self._clamp(hz, FREQUENCY_HZ_RANGE)) - low) / (high - low)

    def _hz(self, x: float, width: int) -> float:
        low, high = (math.log10(limit) for limit in FREQUENCY_HZ_RANGE)
        span = width - MARGIN_LEFT - MARGIN_RIGHT
        return self._clamp(10 ** (low + (x - MARGIN_LEFT) / span * (high - low)), FREQUENCY_HZ_RANGE)

    def _y(self, value: float, height: int, limits: tuple[float, float] = DB_RANGE) -> float:
        low, high = limits
        span = height - MARGIN_TOP - MARGIN_BOTTOM
        return MARGIN_TOP + span * (high - self._clamp(value, limits)) / (high - low)

    def _db(self, y: float, height: int) -> float:
        low, high = DB_RANGE
        span = height - MARGIN_TOP - MARGIN_BOTTOM
        return high - (y - MARGIN_TOP) / span * (high - low)

    @staticmethod
    def _frequencies() -> list[float]:
        low, high = FREQUENCY_HZ_RANGE
        steps = math.ceil(math.log2(high / low) * POINTS_PER_OCTAVE)
        return [min(low * 2 ** (step / POINTS_PER_OCTAVE), high) for step in range(steps + 1)]

    # --- drawing ----------------------------------------------------------------

    def _draw(self, settings: ChannelSettings, partner: ChannelSettings | None, width: int, height: int) -> None:
        self._canvas.delete("all")
        if width <= MARGIN_LEFT + MARGIN_RIGHT or height <= MARGIN_TOP + MARGIN_BOTTOM:
            return
        # With a partner the comparison only makes sense for the whole signal path.
        whole_path = self._whole_path.get() or partner is not None
        model = response.output_response if whole_path else response.filter_response
        own: Curve = lambda hz: model(settings, hz)  # noqa: E731

        self._draw_grid(width, height)
        self._draw_crossover_marks(settings, width, height)
        if partner is not None:
            other: Curve = lambda hz: response.output_response(partner, hz)  # noqa: E731
            self._draw_magnitude(other, PARTNER_CURVE, 1, width, height)
            self._draw_magnitude(lambda hz: own(hz) + other(hz), SUM_CURVE, 3, width, height)
        if self._show_phase.get():
            self._draw_phase(own, width, height)
        self._draw_magnitude(own, CURVE, 2, width, height)
        self._draw_band_markers(settings, width, height)
        self._settings = settings
        self._summary = self._describe(settings, partner is not None)
        self._message.set(self._summary)

    def _draw_grid(self, width: int, height: int) -> None:
        canvas, bottom, right = self._canvas, height - MARGIN_BOTTOM, width - MARGIN_RIGHT
        for hz in FREQUENCY_GRID_HZ:
            x = self._x(hz, width)
            canvas.create_line(x, MARGIN_TOP, x, bottom, fill=GRID)
            canvas.create_text(x, bottom + 12, text=f"{hz // 1000}k" if hz >= 1000 else str(hz), fill=AXIS_TEXT)
        db = math.ceil(DB_RANGE[0] / DB_GRID_STEP) * DB_GRID_STEP
        while db <= DB_RANGE[1]:
            y = self._y(db, height)
            canvas.create_line(MARGIN_LEFT, y, right, y, fill=ZERO_LINE if db == 0 else GRID)
            canvas.create_text(MARGIN_LEFT - 8, y, text=f"{db:+d}" if db else "0 dB", fill=AXIS_TEXT, anchor="e")
            db += DB_GRID_STEP
        if self._show_phase.get():
            for degrees in (-180, -90, 0, 90, 180):
                canvas.create_text(right + 6, self._y(degrees, height, PHASE_RANGE), text=f"{degrees}\N{DEGREE SIGN}",
                                   fill=PHASE_CURVE, anchor="w")

    def _draw_magnitude(self, curve: Curve, colour: str, line_width: int, width: int, height: int) -> None:
        points: list[float] = []
        for hz in self._frequencies():
            points += [self._x(hz, width), self._y(response.decibels(curve(hz)), height)]
        self._canvas.create_line(*points, fill=colour, width=line_width, smooth=True)

    def _draw_phase(self, curve: Curve, width: int, height: int) -> None:
        """Phase wrapped to +/-180 degrees; the line is broken where it wraps."""
        segment: list[float] = []
        previous: float | None = None
        for hz in self._frequencies():
            degrees = response.phase_degrees(curve(hz))
            if previous is not None and abs(degrees - previous) > 180:
                self._draw_phase_segment(segment)
                segment = []
            segment += [self._x(hz, width), self._y(degrees, height, PHASE_RANGE)]
            previous = degrees
        self._draw_phase_segment(segment)

    def _draw_phase_segment(self, points: list[float]) -> None:
        if len(points) >= 4:
            self._canvas.create_line(*points, fill=PHASE_CURVE, width=1)

    def _draw_crossover_marks(self, settings: ChannelSettings, width: int, height: int) -> None:
        for crossover in (settings.high_pass, settings.low_pass):
            if crossover.kind != CrossoverType.BYPASS:
                x = self._x(crossover.frequency_hz, width)
                self._canvas.create_line(x, MARGIN_TOP, x, height - MARGIN_BOTTOM, fill=CROSSOVER, dash=(4, 4))

    def _draw_band_markers(self, settings: ChannelSettings, width: int, height: int) -> None:
        """One numbered dot per band at its frequency and gain."""
        for number, band in enumerate(settings.bands, start=1):
            x, y = self._x(band.frequency_hz, width), self._y(band.gain_db, height)
            active = not settings.eq_bypassed and not band.bypassed and response.is_known(band)
            self._canvas.create_oval(x - MARKER_RADIUS, y - MARKER_RADIUS, x + MARKER_RADIUS, y + MARKER_RADIUS,
                                     fill=MARKER if active else MARKER_INACTIVE, outline=BACKGROUND)
            self._canvas.create_text(x, y, text=str(number), fill=MARKER_TEXT, font=("TkDefaultFont", 8, "bold"))

    def _describe(self, settings: ChannelSettings, with_partner: bool) -> str:
        notes = []
        if with_partner:
            notes.append(f"blue: {self._channel_name}, violet-blue: {self._partner_name}, white: their sum "
                         "(same signal into both, volume, polarity and delay included)")
        if settings.eq_bypassed:
            notes.append("EQ is bypassed: the bands (grey) do not contribute")
        unknown = [str(number) for number, band in enumerate(settings.bands, start=1)
                   if not response.is_known(band)]
        if unknown:
            notes.append(f"band {', '.join(unknown)}: unknown filter type, not drawn")
        if self._write_band is not None:
            notes.append("drag a dot to move a band, turn the wheel over it for Q")
        return "; ".join(notes)

    # --- pointer: details, dragging, wheel ----------------------------------------

    def _band_at(self, x: float, y: float) -> int | None:
        """Index of the band whose dot is under the pointer (the topmost one)."""
        if self._settings is None:
            return None
        width, height = self._canvas.winfo_width(), self._canvas.winfo_height()
        for index in reversed(range(len(self._settings.bands))):
            band = self._settings.bands[index]
            if math.hypot(x - self._x(band.frequency_hz, width), y - self._y(band.gain_db, height)) <= MARKER_RADIUS:
                return index
        return None

    def _show_details(self, x: float, y: float) -> None:
        self._message.set(self._details_at(x, y) or self._summary)

    def _details_at(self, x: float, y: float) -> str | None:
        settings = self._settings
        if settings is None:
            return None
        index = self._band_at(x, y)
        if index is not None:
            band = settings.bands[index]
            return (f"Band {index + 1} (Gain: {band.gain_db:g} dB, Q: {band.q:g} = "
                    f"{response.bandwidth_octaves(band.q):.2f} oct, Freq: {band.frequency_hz:g} Hz)"
                    + (", bypassed" if band.bypassed else ""))
        width = self._canvas.winfo_width()
        for name, crossover in (("High pass", settings.high_pass), ("Low pass", settings.low_pass)):
            if crossover.kind != CrossoverType.BYPASS and \
                    abs(x - self._x(crossover.frequency_hz, width)) <= CROSSOVER_GRAB_PX:
                known = crossover.kind in set(CrossoverType)
                kind = CrossoverType(crossover.kind).label if known else f"unknown type {crossover.kind}"
                return f"{name} ({kind}, Freq: {crossover.frequency_hz:g} Hz)"
        return None

    def _start_drag(self, x: float, y: float) -> None:
        self._dragged_band = self._band_at(x, y)

    def _drag(self, x: float, y: float) -> None:
        index, settings = self._dragged_band, self._settings
        if index is None or settings is None or self._write_band is None:
            return
        width, height = self._canvas.winfo_width(), self._canvas.winfo_height()
        gain = self._clamp(self._db(y, height), commands.PEQ_GAIN_DB_RANGE)
        self._write_band(index, round(self._hz(x, width)), round(gain, 1), settings.bands[index].q)
        self._redraw()
        self._show_details(x, y)

    def _end_drag(self) -> None:
        self._dragged_band = None

    def _turn_wheel(self, x: float, y: float, up: bool) -> None:
        """Wheel up narrows the band under the pointer, wheel down widens it."""
        index, settings = self._band_at(x, y), self._settings
        if index is None or settings is None or self._write_band is None:
            return
        band = settings.bands[index]
        q = self._clamp(band.q * (Q_WHEEL_FACTOR if up else 1 / Q_WHEEL_FACTOR), commands.PEQ_Q_RANGE)
        if round(q, 1) == band.q:  # make sure small Q values still move in 0.1 steps
            q = self._clamp(band.q + (0.1 if up else -0.1), commands.PEQ_Q_RANGE)
        self._write_band(index, band.frequency_hz, band.gain_db, round(q, 1))
        self._redraw()
        self._show_details(x, y)
