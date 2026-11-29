"""One notebook page with the controls of a single input or output channel.

Nothing is transmitted while values are edited; each row has its own Send
button so that only deliberate changes reach the amplifier.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox, ttk

from . import commands
from .commands import Channel, CrossoverType, PeqType

SendCallback = Callable[[list[bytes]], None]

_CROSSOVER_BY_LABEL = {kind.label: kind for kind in CrossoverType}
_PEQ_TYPE_BY_LABEL = {kind.label: kind for kind in PeqType}
_NUMBER_WIDTH = 8


class NumberField:
    """A spin box bound to a numeric range."""

    def __init__(self, parent: tk.Misc, limits: tuple[float, float], initial: float,
                 step: float = 1.0) -> None:
        self._limits = limits
        self._variable = tk.StringVar(value=f"{initial:g}")
        self.widget = ttk.Spinbox(parent, from_=limits[0], to=limits[1], increment=step,
                                  textvariable=self._variable, width=_NUMBER_WIDTH)

    def value(self) -> float:
        """The entered number; raises ValueError with a readable message."""
        text = self._variable.get().replace(",", ".")
        try:
            number = float(text)
        except ValueError:
            raise ValueError(f"'{text}' is not a number") from None
        low, high = self._limits
        if not low <= number <= high:
            raise ValueError(f"{number:g} is outside {low:g} ... {high:g}")
        return number


class ChannelPage(ttk.Frame):
    def __init__(self, parent: tk.Misc, channel: Channel, send: SendCallback) -> None:
        super().__init__(parent, padding=8)
        self._channel = channel
        self._send = send

        left = ttk.Frame(self)
        left.pack(side="left", fill="y", anchor="n")
        self._build_level(left)
        self._build_crossover(left)
        if channel.is_output:
            self._build_compressor(left)
        else:
            self._build_gate(left)
        self._build_peq(self)

    # --- helpers --------------------------------------------------------------

    def _section(self, parent: tk.Misc, title: str) -> ttk.LabelFrame:
        box = ttk.LabelFrame(parent, text=title, padding=6)
        box.pack(fill="x", pady=(0, 8))
        return box

    def _send_button(self, parent: tk.Misc, build: Callable[[], list[bytes]]) -> ttk.Button:
        return ttk.Button(parent, text="Send", width=6, command=lambda: self._transmit(build))

    def _transmit(self, build: Callable[[], list[bytes]]) -> None:
        try:
            bodies = build()
        except ValueError as error:
            messagebox.showwarning(self._channel.name, str(error))
            return
        self._send(bodies)

    @staticmethod
    def _grid_row(row: int, *widgets: tk.Widget | None) -> None:
        for column, widget in enumerate(widgets):
            if widget is not None:
                widget.grid(row=row, column=column, sticky="w", padx=3, pady=2)

    # --- level, mute, polarity, delay -------------------------------------------

    def _build_level(self, parent: tk.Misc) -> None:
        box = self._section(parent, "Level")
        channel = self._channel

        level = NumberField(box, commands.LEVEL_DB_RANGE, 0.0, step=0.5)
        off = tk.BooleanVar(value=False)
        self._grid_row(
            0, ttk.Label(box, text="Volume (dB)"), level.widget,
            ttk.Checkbutton(box, text="Off", variable=off),
            self._send_button(box, lambda: [commands.level(channel, None if off.get() else level.value())]),
        )

        muted = tk.BooleanVar(value=False)
        self._grid_row(
            1, ttk.Label(box, text="Mute"), ttk.Checkbutton(box, text="Muted", variable=muted), None,
            self._send_button(box, lambda: [commands.mute(channel, muted.get())]),
        )

        inverted = tk.BooleanVar(value=False)
        self._grid_row(
            2, ttk.Label(box, text="Polarity"),
            ttk.Checkbutton(box, text="180\N{DEGREE SIGN}", variable=inverted), None,
            self._send_button(box, lambda: [commands.phase(channel, inverted.get())]),
        )

        delay_max = commands.DELAY_MS_RANGE[1] if channel.is_output else commands.INPUT_DELAY_MS_MAX
        delay = NumberField(box, (0.0, delay_max), 0.0, step=0.1)
        self._grid_row(
            3, ttk.Label(box, text="Delay (ms)"), delay.widget, None,
            self._send_button(box, lambda: [commands.delay(channel, delay.value())]),
        )

    # --- crossover ----------------------------------------------------------------

    def _build_crossover(self, parent: tk.Misc) -> None:
        box = self._section(parent, "Crossover")
        low_hz, high_hz = commands.FREQUENCY_HZ_RANGE
        self._crossover_row(box, 0, "High pass", low_hz, commands.high_pass)
        self._crossover_row(box, 1, "Low pass", high_hz, commands.low_pass)

    def _crossover_row(self, box: tk.Misc, row: int, title: str, default_hz: int,
                       build: Callable[[Channel, CrossoverType, float], list[bytes]]) -> None:
        kind = tk.StringVar(value=CrossoverType.BYPASS.label)
        selector = ttk.Combobox(box, textvariable=kind, values=list(_CROSSOVER_BY_LABEL),
                                state="readonly", width=18)
        frequency = NumberField(box, commands.FREQUENCY_HZ_RANGE, default_hz, step=10)
        self._grid_row(
            row, ttk.Label(box, text=title), selector, frequency.widget, ttk.Label(box, text="Hz"),
            self._send_button(
                box, lambda: build(self._channel, _CROSSOVER_BY_LABEL[kind.get()], frequency.value())
            ),
        )

    # --- dynamics -----------------------------------------------------------------

    def _build_compressor(self, parent: tk.Misc) -> None:
        box = self._section(parent, "Compressor")
        enabled = tk.BooleanVar(value=False)
        threshold = NumberField(box, commands.COMPRESSOR_THRESHOLD_DB_RANGE, 0)
        ratio = NumberField(box, commands.RAW_BYTE_RANGE, 0)
        attack = NumberField(box, commands.RAW_BYTE_RANGE, 0)
        release = NumberField(box, commands.RAW_BYTE_RANGE, 0)
        self._grid_row(0, ttk.Checkbutton(box, text="Enabled", variable=enabled))
        self._grid_row(1, ttk.Label(box, text="Threshold (dB)"), threshold.widget)
        self._grid_row(2, ttk.Label(box, text="Ratio (raw)"), ratio.widget)
        self._grid_row(3, ttk.Label(box, text="Attack (raw)"), attack.widget)
        self._grid_row(4, ttk.Label(box, text="Release (raw)"), release.widget)
        self._grid_row(5, None, self._send_button(box, lambda: commands.compressor(
            self._channel, enabled.get(), threshold.value(),
            int(ratio.value()), int(attack.value()), int(release.value()),
        )))

    def _build_gate(self, parent: tk.Misc) -> None:
        box = self._section(parent, "Noise gate")
        enabled = tk.BooleanVar(value=False)
        threshold = NumberField(box, commands.GATE_THRESHOLD_DB_RANGE, commands.GATE_THRESHOLD_DB_RANGE[0])
        attack = NumberField(box, commands.RAW_BYTE_RANGE, 0)
        release = NumberField(box, commands.RAW_BYTE_RANGE, 0)
        self._grid_row(0, ttk.Checkbutton(box, text="Enabled", variable=enabled))
        self._grid_row(1, ttk.Label(box, text="Threshold (dB)"), threshold.widget)
        self._grid_row(2, ttk.Label(box, text="Attack (raw)"), attack.widget)
        self._grid_row(3, ttk.Label(box, text="Release (raw)"), release.widget)
        self._grid_row(4, None, self._send_button(box, lambda: commands.noise_gate(
            self._channel, enabled.get(), threshold.value(), int(attack.value()), int(release.value()),
        )))

    # --- parametric EQ --------------------------------------------------------------

    def _build_peq(self, parent: tk.Misc) -> None:
        box = ttk.LabelFrame(parent, text="Parametric EQ", padding=6)
        box.pack(side="left", fill="both", expand=True, padx=(8, 0), anchor="n")

        bypass_all = tk.BooleanVar(value=False)
        self._grid_row(
            0, ttk.Checkbutton(box, text="Bypass all", variable=bypass_all), None, None, None, None, None,
            self._send_button(box, lambda: [commands.eq_bypass(self._channel, bypass_all.get())]),
        )
        headings = ("Band", "Type", "Freq (Hz)", "Gain (dB)", "Q", "Bypass")
        self._grid_row(1, *(ttk.Label(box, text=text) for text in headings))
        for band in range(self._channel.peq_band_count):
            self._peq_row(box, band)

    def _peq_row(self, box: tk.Misc, band: int) -> None:
        channel = self._channel
        default_hz = commands.DEFAULT_OUTPUT_PEQ_FREQUENCIES_HZ[band] if channel.is_output else 1000
        kind = tk.StringVar(value=PeqType.PEQ.label)
        selector = ttk.Combobox(box, textvariable=kind, values=list(_PEQ_TYPE_BY_LABEL),
                                state="readonly", width=10)
        frequency = NumberField(box, commands.FREQUENCY_HZ_RANGE, default_hz, step=10)
        gain = NumberField(box, commands.PEQ_GAIN_DB_RANGE, 0.0, step=0.5)
        q = NumberField(box, commands.PEQ_Q_RANGE, commands.DEFAULT_PEQ_Q, step=0.1)
        bypassed = tk.BooleanVar(value=False)

        def build() -> list[bytes]:
            return [
                commands.peq_band(channel, band, _PEQ_TYPE_BY_LABEL[kind.get()],
                                  frequency.value(), gain.value(), q.value()),
                commands.peq_band_bypass(channel, band, bypassed.get()),
            ]

        self._grid_row(
            band + 2, ttk.Label(box, text=str(band + 1)), selector, frequency.widget, gain.widget,
            q.widget, ttk.Checkbutton(box, variable=bypassed), self._send_button(box, build),
        )
