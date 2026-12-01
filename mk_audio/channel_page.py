"""One notebook page with the controls of a single input or output channel.

Nothing is transmitted while values are edited; each row has its own Send
button so that only deliberate changes reach the amplifier. ``show`` fills the
controls from settings read from the amplifier or a file, ``collect`` reads
them back.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox, ttk

from . import commands
from .eq_graph import EqGraphWindow
from .commands import Channel, CrossoverType, FirMode, FirWindow, PeqType
from .settings import ChannelSettings, Compressor, Crossover, Fir, NoiseGate, PeqBand
from .widgets import ChoiceField, NumberChoiceField, NumberField, Toggle, grid_row

SendCallback = Callable[[list[bytes]], None]
Builder = Callable[[], list[bytes]]

_MILLISECONDS = "ms"
_DELAY_UNITS = {_MILLISECONDS: 0.0, "m": 1.0, "ft": commands.METRES_PER_FOOT}  # metres per unit
_DELAY_ENTRY_MAX = 100.0
_TEMPERATURE_C_RANGE = (-20, 50)
_DEFAULT_TEMPERATURE_C = 20
LIVE_POLL_MS = 250


class _Section:
    """A titled group of controls belonging to one channel."""

    title = ""

    def __init__(self, parent: tk.Misc, channel: Channel, send_button: Callable[[tk.Misc, Builder], ttk.Button],
                 transmit: Callable[[Builder], None]):
        self.channel = channel
        self.box = ttk.LabelFrame(parent, text=self.title, padding=6)
        self._send_button = send_button  # creates a row's Send button; the row then also takes part in live mode
        self._transmit = transmit
        self.build()

    def build(self) -> None:
        raise NotImplementedError

    def show(self, settings: ChannelSettings) -> None:
        raise NotImplementedError

    def collect(self, settings: ChannelSettings) -> None:
        """Store this section's values in ``settings``; raises ValueError on bad input."""
        raise NotImplementedError

    def commands(self) -> list[bytes]:
        """Everything needed to transmit this section."""
        raise NotImplementedError

    def _label(self, text: str) -> ttk.Label:
        return ttk.Label(self.box, text=text)


class _LevelSection(_Section):
    title = "Level"

    def build(self) -> None:
        self.level = NumberField(self.box, commands.LEVEL_DB_RANGE, step=0.5)
        self.off = Toggle(self.box, "Off")
        self.muted = Toggle(self.box, "Muted")
        self.inverted = Toggle(self.box, "180\N{DEGREE SIGN}")
        self.delay = NumberField(self.box, (0.0, _DELAY_ENTRY_MAX), step=0.1)
        self.delay_unit = tk.StringVar(value=_MILLISECONDS)
        self.temperature = NumberField(self.box, _TEMPERATURE_C_RANGE, whole=True)
        self.temperature.set(_DEFAULT_TEMPERATURE_C)
        unit_box = ttk.Combobox(self.box, textvariable=self.delay_unit, values=list(_DELAY_UNITS),
                                state="readonly", width=4)
        unit_box.bind("<<ComboboxSelected>>", lambda _event: self._convert_delay_entry())
        self._shown_unit = _MILLISECONDS
        grid_row(0, self._label("Volume (dB)"), self.level.widget, self.off.widget,
                 self._send_button(self.box, lambda: [self._level()]))
        grid_row(1, self._label("Mute"), self.muted.widget, None,
                 self._send_button(self.box, lambda: [self._mute()]))
        grid_row(2, self._label("Polarity"), self.inverted.widget, None,
                 self._send_button(self.box, lambda: [self._polarity()]))
        grid_row(3, self._label("Delay"), self.delay.widget, unit_box,
                 self._send_button(self.box, lambda: [self._delay()]))
        grid_row(4, self._label("Air (\N{DEGREE SIGN}C)"), self.temperature.widget)

    def _level(self) -> bytes:
        return commands.level(self.channel, None if self.off.value() else self.level.value())

    def _mute(self) -> bytes:
        return commands.mute(self.channel, self.muted.value())

    def _polarity(self) -> bytes:
        return commands.polarity(self.channel, self.inverted.value())

    def _delay(self) -> bytes:
        return commands.delay(self.channel, self._delay_ms())

    def _delay_ms(self) -> float:
        """The delay field as time, whatever unit it is shown in."""
        entered, unit = self.delay.value(), self.delay_unit.get()
        if unit == _MILLISECONDS:
            milliseconds = entered
        else:
            milliseconds = commands.delay_ms_for_distance(entered * _DELAY_UNITS[unit], self.temperature.value())
        if milliseconds > self.channel.delay_ms_max + 1e-9:
            raise ValueError(f"Delay of {milliseconds:.1f} ms is more than the {self.channel.delay_ms_max:g} ms "
                             f"{self.channel.name} can do")
        return round(milliseconds, 1)

    def _show_delay(self, milliseconds: float) -> None:
        unit = self.delay_unit.get()
        if unit == _MILLISECONDS:
            self.delay.set(milliseconds)
        else:
            metres_per_ms = 1 / commands.delay_ms_for_distance(1.0, self._temperature_or_default())
            self.delay.set(round(milliseconds * metres_per_ms / _DELAY_UNITS[unit], 3))
        self._shown_unit = unit

    def _temperature_or_default(self) -> float:
        try:
            return self.temperature.value()
        except ValueError:
            return _DEFAULT_TEMPERATURE_C

    def _convert_delay_entry(self) -> None:
        """The unit was switched: keep the delay, show it in the new unit."""
        new_unit = self.delay_unit.get()
        self.delay_unit.set(self._shown_unit)
        try:
            milliseconds = self._delay_ms()
        except ValueError:
            milliseconds = 0.0
        self.delay_unit.set(new_unit)
        self._show_delay(milliseconds)

    def show(self, settings: ChannelSettings) -> None:
        self.off.set(settings.level_db is None)
        self.level.set(settings.level_db if settings.level_db is not None else commands.LEVEL_DB_RANGE[0])
        self.muted.set(settings.muted)
        self.inverted.set(settings.inverted)
        self._show_delay(settings.delay_ms)

    def collect(self, settings: ChannelSettings) -> None:
        settings.level_db = None if self.off.value() else self.level.value()
        settings.muted = self.muted.value()
        settings.inverted = self.inverted.value()
        settings.delay_ms = self._delay_ms()

    def commands(self) -> list[bytes]:
        return [self._level(), self._mute(), self._polarity(), self._delay()]


class _CrossoverSection(_Section):
    title = "Crossover"

    def build(self) -> None:
        self.high_kind, self.high_hz = self._row(0, "High pass", commands.high_pass)
        self.low_kind, self.low_hz = self._row(1, "Low pass", commands.low_pass)

    def _row(self, row: int, title: str, build) -> tuple[ChoiceField, NumberField]:
        kind = ChoiceField(self.box, CrossoverType, width=18)
        frequency = NumberField(self.box, commands.FREQUENCY_HZ_RANGE, step=10, whole=True)
        grid_row(row, self._label(title), kind.widget, frequency.widget, self._label("Hz"),
                 self._send_button(self.box, lambda: build(self.channel, kind.value(), frequency.value())))
        return kind, frequency

    def show(self, settings: ChannelSettings) -> None:
        self.high_kind.set(settings.high_pass.kind)
        self.high_hz.set(settings.high_pass.frequency_hz)
        self.low_kind.set(settings.low_pass.kind)
        self.low_hz.set(settings.low_pass.frequency_hz)

    def collect(self, settings: ChannelSettings) -> None:
        settings.high_pass = Crossover(self.high_kind.raw(), self.high_hz.value())
        settings.low_pass = Crossover(self.low_kind.raw(), self.low_hz.value())

    def commands(self) -> list[bytes]:
        return (commands.high_pass(self.channel, self.high_kind.value(), self.high_hz.value())
                + commands.low_pass(self.channel, self.low_kind.value(), self.low_hz.value()))


class _GateSection(_Section):
    title = "Noise gate"

    def build(self) -> None:
        self.enabled = Toggle(self.box, "Enabled")
        self.threshold = NumberField(self.box, commands.GATE_THRESHOLD_DB_RANGE, whole=True)
        self.attack = NumberField(self.box, commands.TIME_MS_RANGE, whole=True)
        self.release = NumberField(self.box, commands.TIME_MS_RANGE, whole=True)
        grid_row(0, self.enabled.widget)
        grid_row(1, self._label("Threshold (dB)"), self.threshold.widget)
        grid_row(2, self._label("Attack (ms)"), self.attack.widget)
        grid_row(3, self._label("Release (ms)"), self.release.widget)
        grid_row(4, None, self._send_button(self.box, self.commands))

    def _read(self) -> NoiseGate:
        return NoiseGate(self.enabled.value(), self.threshold.value(), self.attack.value(), self.release.value())

    def show(self, settings: ChannelSettings) -> None:
        gate = settings.gate or NoiseGate()
        self.enabled.set(gate.enabled)
        self.threshold.set(gate.threshold_db)
        self.attack.set(gate.attack_ms)
        self.release.set(gate.release_ms)

    def collect(self, settings: ChannelSettings) -> None:
        settings.gate = self._read()

    def commands(self) -> list[bytes]:
        gate = self._read()
        return commands.noise_gate(self.channel, gate.enabled, gate.threshold_db, gate.attack_ms, gate.release_ms)


class _SourceSection(_Section):
    title = "Signal source"

    def build(self) -> None:
        self.sine = Toggle(self.box, f"Sine generator (sets volume to {commands.SINE_LEVEL_DB:g} dB)")
        # Deliberately not a live row: a test tone must never start by itself.
        button = ttk.Button(self.box, text="Send", width=6, command=self._send)
        grid_row(0, self.sine.widget, button)

    def _send(self) -> None:
        question = (f"Switch {self.channel.name} to the built-in sine generator?\n\n"
                    "A test tone will play through every output this input feeds.")
        if not self.sine.value() or messagebox.askokcancel(self.channel.name, question, icon="warning"):
            self._transmit(self.commands)

    def show(self, settings: ChannelSettings) -> None:
        self.sine.set(bool(settings.sine_source))

    def collect(self, settings: ChannelSettings) -> None:
        settings.sine_source = self.sine.value()

    def commands(self) -> list[bytes]:
        return commands.signal_source(self.channel, self.sine.value())


class _CompressorSection(_Section):
    title = "Compressor"

    def build(self) -> None:
        self.enabled = Toggle(self.box, "Enabled")
        self.threshold = NumberField(self.box, commands.COMPRESSOR_THRESHOLD_DB_RANGE, whole=True)
        self.ratio = NumberField(self.box, commands.COMPRESSOR_RATIO_RANGE, whole=True)
        self.attack = NumberField(self.box, commands.TIME_MS_RANGE, whole=True)
        self.release = NumberField(self.box, commands.TIME_MS_RANGE, whole=True)
        grid_row(0, self.enabled.widget, None, None, self._send_button(self.box, self.commands))
        grid_row(1, self._label("Threshold (dB)"), self.threshold.widget,
                 self._label("Ratio (0-100)"), self.ratio.widget)
        grid_row(2, self._label("Attack (ms)"), self.attack.widget,
                 self._label("Release (ms)"), self.release.widget)

    def _read(self) -> Compressor:
        return Compressor(self.enabled.value(), self.threshold.value(), self.ratio.value(),
                          self.attack.value(), self.release.value())

    def show(self, settings: ChannelSettings) -> None:
        compressor = settings.compressor or Compressor()
        self.enabled.set(compressor.enabled)
        self.threshold.set(compressor.threshold_db)
        self.ratio.set(compressor.ratio)
        self.attack.set(compressor.attack_ms)
        self.release.set(compressor.release_ms)

    def collect(self, settings: ChannelSettings) -> None:
        settings.compressor = self._read()

    def commands(self) -> list[bytes]:
        c = self._read()
        return commands.compressor(self.channel, c.enabled, c.threshold_db, c.ratio, c.attack_ms, c.release_ms)


class _FirSection(_Section):
    title = "FIR filter"

    def build(self) -> None:
        self.mode = ChoiceField(self.box, FirMode, width=12)
        self.taps = NumberChoiceField(self.box, commands.FIR_TAP_COUNTS)
        self.window = ChoiceField(self.box, FirWindow, width=12)
        self.low_hz = NumberField(self.box, commands.FREQUENCY_HZ_RANGE, step=10, whole=True)
        self.high_hz = NumberField(self.box, commands.FREQUENCY_HZ_RANGE, step=10, whole=True)
        self.min_db = NumberField(self.box, commands.FIR_MIN_DB_RANGE, whole=True)
        self.bypassed = Toggle(self.box, "Bypass")
        self.window.on_change(self._apply_window_attenuation)
        grid_row(0, self._label("Type"), self.mode.widget, self._label("Taps"), self.taps.widget)
        grid_row(1, self._label("Window"), self.window.widget, self._label("Min. dB"), self.min_db.widget)
        grid_row(2, self._label("Low (Hz)"), self.low_hz.widget, self._label("High (Hz)"), self.high_hz.widget)
        grid_row(3, self.bypassed.widget, self._send_button(self.box, lambda: [self._bypass()]),
                 self._label("Filter:"), self._send_button(self.box, lambda: [self._settings()]))

    def _apply_window_attenuation(self) -> None:
        """Like the original: every window except Kaiser has a fixed attenuation."""
        if self.window.value().fixed_min_db is None:
            self.min_db.set(commands.KAISER_DEFAULT_MIN_DB)
        self._sync_min_db()

    def _sync_min_db(self) -> None:
        """Show the attenuation that will be sent; it is only editable for Kaiser."""
        fixed = FirWindow(self.window.raw()).fixed_min_db if self.window.raw() in set(FirWindow) else None
        if fixed is not None:
            self.min_db.set(fixed)
        self.min_db.set_enabled(fixed is None)

    def _read(self) -> Fir:
        return Fir(self.mode.raw(), self.taps.value(), self.window.raw(), self.low_hz.value(),
                   self.high_hz.value(), self.min_db.value(), self.bypassed.value())

    def _settings(self) -> bytes:
        return commands.fir_settings(
            self.channel, self.mode.value(), self.taps.value(), self.window.value(), self.low_hz.value(),
            self.high_hz.value(), self.min_db.value(), self.bypassed.value())

    def _bypass(self) -> bytes:
        return commands.fir_bypass(self.channel, self.bypassed.value())

    def show(self, settings: ChannelSettings) -> None:
        fir = settings.fir or Fir()
        self.mode.set(fir.mode)
        self.taps.set(fir.taps)
        self.window.set(fir.window)
        self.low_hz.set(fir.low_hz)
        self.high_hz.set(fir.high_hz)
        self.min_db.set(fir.min_db)
        self.bypassed.set(fir.bypassed)
        self._sync_min_db()

    def collect(self, settings: ChannelSettings) -> None:
        settings.fir = self._read()

    def commands(self) -> list[bytes]:
        return [self._settings(), self._bypass()]


class _PeqRow:
    """The controls of one parametric band."""

    def __init__(self, section: _PeqSection, band: int) -> None:
        box, self._channel, self._band = section.box, section.channel, band
        self.kind = ChoiceField(box, PeqType, width=10)
        self.frequency = NumberField(box, commands.FREQUENCY_HZ_RANGE, step=10, whole=True)
        self.gain = NumberField(box, commands.PEQ_GAIN_DB_RANGE, step=0.5)
        self.q = NumberField(box, commands.PEQ_Q_RANGE, step=0.1)
        self.bypassed = Toggle(box)
        grid_row(band + 2, ttk.Label(box, text=str(band + 1)), self.kind.widget, self.frequency.widget,
                 self.gain.widget, self.q.widget, section.send_button(box, lambda: [self.command()]),
                 self.bypassed.widget, section.send_button(box, lambda: [self.bypass_command()]))

    def read(self) -> PeqBand:
        return PeqBand(self.kind.raw(), self.frequency.value(), self.gain.value(), self.q.value(),
                       self.bypassed.value())

    def show(self, band: PeqBand) -> None:
        self.kind.set(band.kind)
        self.frequency.set(band.frequency_hz)
        self.gain.set(band.gain_db)
        self.q.set(band.q)
        self.bypassed.set(band.bypassed)

    def bypass_command(self) -> bytes:
        return commands.peq_band_bypass(self._channel, self._band, self.bypassed.value())

    def command(self) -> bytes:
        return commands.peq_band(self._channel, self._band, self.kind.value(), self.frequency.value(),
                                 self.gain.value(), self.q.value())


class _PeqSection(_Section):
    title = "Parametric EQ"

    def build(self) -> None:
        self.send_button = self._send_button
        self.bypass_all = Toggle(self.box, "Bypass all")
        grid_row(0, self.bypass_all.widget, None, None, None, None,
                 self._send_button(self.box, lambda: [self._bypass()]))
        headings = ("Band", "Type", "Freq (Hz)", "Gain (dB)", "Q", "", "Bypass")
        grid_row(1, *(self._label(text) for text in headings))
        self.rows = [_PeqRow(self, band) for band in range(self.channel.peq_band_count)]

    def _bypass(self) -> bytes:
        return commands.eq_bypass(self.channel, self.bypass_all.value())

    def show(self, settings: ChannelSettings) -> None:
        self.bypass_all.set(settings.eq_bypassed)
        for row, band in zip(self.rows, settings.bands):
            row.show(band)

    def collect(self, settings: ChannelSettings) -> None:
        settings.eq_bypassed = self.bypass_all.value()
        settings.bands = [row.read() for row in self.rows]

    def commands(self) -> list[bytes]:
        return [self._bypass()] + [body for row in self.rows for body in (row.command(), row.bypass_command())]

    def flatten(self) -> None:
        """Set every band to 0 dB (on the page only)."""
        for row in self.rows:
            row.gain.set(0.0)


class ChannelPage(ttk.Frame):
    """All controls of one channel.

    Besides the per-row Send buttons the page offers:

    * live mode - a row is sent by itself once its values have stopped
      changing for two polls (about half a second), so half-typed numbers
      never reach the amplifier;
    * link - every change is mirrored to the partner channel's page;
    * copy from the partner, and a flat EQ, both on the page only.
    """

    def __init__(self, parent: tk.Misc, channel: Channel, send: SendCallback,
                 can_send: Callable[[], bool]) -> None:
        super().__init__(parent, padding=8)
        self.channel = channel
        self._send = send
        self._can_send = can_send
        self._partner: ChannelPage | None = None
        self._rows: list[Builder] = []  # one per Send button, in creation order
        self._sent: list[tuple | None] = []  # what the amplifier is assumed to have, per row
        self._pending: list[tuple | None] = []  # row values seen at the previous poll
        self._mirrored = ""  # the settings last exchanged with a linked partner
        self._graph: EqGraphWindow | None = None

        left = ttk.Frame(self)
        left.pack(side="left", fill="y", anchor="n")
        extra = (_CompressorSection, _FirSection) if channel.is_output else (_GateSection, _SourceSection)
        self._sections: list[_Section] = [
            kind(left, channel, self._send_button, self._transmit)
            for kind in (_LevelSection, _CrossoverSection, *extra)
        ]
        for section in self._sections:
            section.box.pack(fill="x", pady=(0, 8))
        self._build_tools(left)

        self._peq = _PeqSection(self, channel, self._send_button, self._transmit)
        self._peq.box.pack(side="left", fill="both", expand=True, padx=(8, 0), anchor="n")
        self._sections.append(self._peq)
        tools = ttk.Frame(self._peq.box)
        tools.grid(row=0, column=1, columnspan=4, sticky="w", padx=3)
        ttk.Button(tools, text="Show graph...", command=self._show_graph).pack(side="left")
        ttk.Button(tools, text="Flat EQ", command=self._peq.flatten).pack(side="left", padx=(6, 0))
        self._reset_baseline()
        self._poll_job = self.after(LIVE_POLL_MS, self._poll)

    def destroy(self) -> None:
        self.after_cancel(self._poll_job)
        super().destroy()

    def _build_tools(self, parent: tk.Misc) -> None:
        tools = ttk.Frame(parent)
        tools.pack(fill="x")
        self._live = Toggle(tools, "Live: send changes after 0.5 s")
        self._live.widget.configure(command=self._reset_baseline)
        self._live.widget.pack(anchor="w")
        row = ttk.Frame(tools)
        row.pack(fill="x", pady=(4, 0))
        ttk.Button(row, text="Send whole page...", command=self._send_everything).pack(side="left")
        self._copy_button = ttk.Button(row, text="Copy from ...", command=self._copy_from_partner)
        self._copy_button.pack(side="left", padx=(6, 0))
        self._linked = Toggle(row, "Link")
        self._linked.widget.configure(command=self._link_changed)
        self._linked.widget.pack(side="left", padx=(6, 0))

    def set_partner(self, partner: ChannelPage) -> None:
        """The other channel of the same kind (In A <-> In B, Out 1 <-> Out 2)."""
        self._partner = partner
        self._copy_button.configure(text=f"Copy from {partner.channel.name}")
        self._linked.widget.configure(text=f"Link with {partner.channel.name}")

    # --- settings in and out ----------------------------------------------------

    def show(self, settings: ChannelSettings) -> None:
        """Display settings that came from the amplifier or a file; they are not sent."""
        self._fill(settings)
        self._reset_baseline()

    def _fill(self, settings: ChannelSettings) -> None:
        for section in self._sections:
            section.show(settings)

    def collect(self) -> ChannelSettings:
        """All values on the page; raises ValueError naming the channel on bad input."""
        settings = ChannelSettings()
        try:
            for section in self._sections:
                section.collect(settings)
        except ValueError as error:
            raise ValueError(f"{self.channel.name}: {error}") from None
        return settings

    def set_band(self, band: int, frequency_hz: float, gain_db: float, q: float) -> None:
        """Change one EQ band on the page (used by the graph)."""
        row = self._peq.rows[band]
        row.frequency.set(round(frequency_hz))
        row.gain.set(round(gain_db, 1))
        row.q.set(round(q, 1))

    def set_muted(self, muted: bool) -> None:
        self._sections[0].muted.set(muted)

    # --- sending ------------------------------------------------------------------

    def _send_button(self, parent: tk.Misc, build: Builder) -> ttk.Button:
        self._rows.append(build)
        return ttk.Button(parent, text="Send", width=6, command=lambda: self._transmit(build))

    def _transmit(self, build: Builder) -> None:
        try:
            bodies = build()
        except ValueError as error:
            messagebox.showwarning(self.channel.name, str(error))
            return
        self._send(bodies)

    def _send_everything(self) -> None:
        question = f"Send every setting on the {self.channel.name} page to the amplifier?"
        if messagebox.askokcancel(self.channel.name, question):
            self._transmit(lambda: [body for build in self._rows for body in build()])

    # --- live mode and link ---------------------------------------------------------

    def _row_values(self) -> list[tuple | None]:
        """What each row would send right now; None where the input is not valid."""
        values: list[tuple | None] = []
        for build in self._rows:
            try:
                values.append(tuple(build()))
            except ValueError:
                values.append(None)
        return values

    def _reset_baseline(self) -> None:
        """Treat what is on the page as already known to the amplifier."""
        self._sent = self._row_values()
        self._pending = list(self._sent)

    def _poll(self) -> None:
        self._mirror_to_partner()
        current = self._row_values()
        if self._live.value() and self._can_send():
            for index, value in enumerate(current):
                settled = value is not None and value == self._pending[index]
                if settled and value != self._sent[index]:
                    self._send(list(value))
                    self._sent[index] = value
        else:
            self._sent = [value if value is not None else old for value, old in zip(current, self._sent)]
        self._pending = current
        self._poll_job = self.after(LIVE_POLL_MS, self._poll)

    def _link_changed(self) -> None:
        """Linking is mutual; the page it is switched on from is the one that gets copied."""
        partner = self._partner
        if partner is None:
            return
        partner._linked.set(self._linked.value())
        self._mirrored = partner._mirrored = ""
        self._mirror_to_partner()

    def _mirror_to_partner(self) -> None:
        partner = self._partner
        if partner is None or not self._linked.value():
            return
        try:
            settings = self.collect()
        except ValueError:
            return
        state = repr(settings)
        if state != self._mirrored:
            self._mirrored = partner._mirrored = state
            partner._fill(settings)  # not show(): with live mode on, the partner sends the change

    def _copy_from_partner(self) -> None:
        if self._partner is None:
            return
        try:
            self._fill(self._partner.collect())
        except ValueError as error:
            messagebox.showwarning(self.channel.name, str(error))

    # --- graph ------------------------------------------------------------------------

    def _show_graph(self) -> None:
        """Open the response graph for this channel, or bring it to the front."""
        if self._graph is None or not self._graph.winfo_exists():
            partner = self._partner if self.channel.is_output else None
            self._graph = EqGraphWindow(
                self, self.channel.name, self.collect, write_band=self.set_band,
                partner_name=partner.channel.name if partner else None,
                read_partner=partner.collect if partner else None,
            )
        self._graph.lift()
