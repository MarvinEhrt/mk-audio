"""Notebook page for everything that is not tied to one channel:
device name, presets, input-to-output routing and settings files."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from tkinter import messagebox, ttk

from . import commands
from .commands import INPUTS, OUTPUTS, PRESET_COUNT
from .settings import DeviceSettings
from .widgets import Toggle, grid_row

PAGE_TITLE = "Device"


@dataclass(frozen=True)
class DeviceActions:
    """What the page can ask the application to do."""

    send: Callable[[list[bytes]], None]
    read_settings: Callable[[], None]
    rename: Callable[[str], None]
    recall_preset: Callable[[int], None]
    store_preset: Callable[[int, str], None]
    factory_reset: Callable[[], None]
    save_file: Callable[[], None]
    load_file: Callable[[], None]
    export_csv: Callable[[], None]


class DevicePage(ttk.Frame):
    def __init__(self, parent: tk.Misc, actions: DeviceActions,
                 build_connection_box: Callable[[tk.Misc], tk.Widget]) -> None:
        super().__init__(parent, padding=8)
        self._actions = actions
        self._preset_names = [""] * PRESET_COUNT
        self._active_preset = 0  # as last reported by the amplifier or a file; 0 = unknown
        self._device_name = tk.StringVar()
        self._current_preset = tk.StringVar(value="Active preset: unknown")
        self._preset_choice = tk.StringVar()
        self._store_name = tk.StringVar()
        self._routes: dict[tuple[int, int], Toggle] = {}

        build_connection_box(self).pack(fill="x", pady=(0, 8))
        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        left = ttk.Frame(body)
        left.pack(side="left", fill="y", anchor="n")
        self._build_amplifier(left)
        self._build_routing(left)
        self._build_files(left)
        self._build_presets(body)
        self._refresh_preset_list()

    # --- layout ---------------------------------------------------------------

    @staticmethod
    def _section(parent: tk.Misc, title: str) -> ttk.LabelFrame:
        box = ttk.LabelFrame(parent, text=title, padding=6)
        box.pack(fill="x", pady=(0, 8))
        return box

    def _build_amplifier(self, parent: tk.Misc) -> None:
        box = self._section(parent, "Amplifier")
        entry = ttk.Entry(box, textvariable=self._device_name, width=commands.DEVICE_NAME_BYTES + 4)
        grid_row(0, ttk.Label(box, text="Name"), entry,
                 ttk.Button(box, text="Send", width=6, command=self._rename))
        grid_row(1, None, ttk.Button(box, text="Read settings from amplifier",
                                     command=self._actions.read_settings))

    def _build_routing(self, parent: tk.Misc) -> None:
        box = self._section(parent, "Routing (input to output)")
        for row, output in enumerate(OUTPUTS):
            for source in INPUTS:
                toggle = Toggle(box, f"{source.name} \N{RIGHTWARDS ARROW} {output.name}")
                self._routes[(source.index, output.index)] = toggle
                send = ttk.Button(box, text="Send", width=6,
                                  command=lambda s=source, o=output, t=toggle:
                                  self._actions.send([commands.matrix_route(s, o, t.value())]))
                toggle.widget.grid(row=row, column=2 * source.index, sticky="w", padx=3, pady=2)
                send.grid(row=row, column=2 * source.index + 1, sticky="w", padx=(3, 12), pady=2)

    def _build_files(self, parent: tk.Misc) -> None:
        box = self._section(parent, "Settings file")
        grid_row(0, ttk.Button(box, text="Save to file...", command=self._actions.save_file),
                 ttk.Button(box, text="Load from file...", command=self._actions.load_file))
        ttk.Label(box, text="Loading only fills the controls;\nnothing is sent until you press Send.",
                  justify="left").grid(row=1, column=0, columnspan=2, sticky="w", padx=3)
        grid_row(2, ttk.Button(box, text="Export as CSV...", command=self._actions.export_csv))

    def _build_presets(self, parent: tk.Misc) -> None:
        box = ttk.LabelFrame(parent, text="Presets (stored in the amplifier)", padding=6)
        box.pack(side="left", fill="both", expand=True, padx=(8, 0), anchor="n")
        ttk.Label(box, textvariable=self._current_preset).grid(row=0, column=0, columnspan=3, sticky="w", padx=3)
        self._preset_box = ttk.Combobox(box, textvariable=self._preset_choice, state="readonly", width=30)
        self._preset_box.bind("<<ComboboxSelected>>", lambda _event: self._fill_store_name())
        grid_row(1, ttk.Label(box, text="Slot"), self._preset_box,
                 ttk.Button(box, text="Recall", command=self._recall))
        grid_row(2, ttk.Label(box, text="Store as"),
                 ttk.Entry(box, textvariable=self._store_name, width=commands.PRESET_NAME_BYTES + 4),
                 ttk.Button(box, text="Store", command=self._store))
        ttk.Separator(box).grid(row=3, column=0, columnspan=3, sticky="ew", pady=8)
        ttk.Button(box, text="Factory reset...", command=self._factory_reset).grid(
            row=4, column=0, columnspan=2, sticky="w", padx=3)

    # --- settings in and out --------------------------------------------------

    def show(self, settings: DeviceSettings) -> None:
        self._device_name.set(settings.device_name)
        self._preset_names = list(settings.preset_names)
        self._refresh_preset_list()
        active = self._active_preset = settings.current_preset
        self._current_preset.set(f"Active preset: {active}" if active else "Active preset: unknown")
        if 1 <= active <= PRESET_COUNT:
            self._preset_box.current(active - 1)
        self._fill_store_name()
        for output in OUTPUTS:
            fed_by = settings.channels[len(INPUTS) + output.index].fed_by_inputs or [False] * len(INPUTS)
            for source in INPUTS:
                self._routes[(source.index, output.index)].set(fed_by[source.index])

    def show_name(self, name: str) -> None:
        self._device_name.set(name)

    def collect(self, settings: DeviceSettings) -> None:
        """Store this page's values in ``settings``."""
        settings.device_name = self._device_name.get()
        settings.current_preset = self._active_preset
        settings.preset_names = list(self._preset_names)
        for output in OUTPUTS:
            settings.channels[len(INPUTS) + output.index].fed_by_inputs = [
                self._routes[(source.index, output.index)].value() for source in INPUTS
            ]

    def _refresh_preset_list(self) -> None:
        selected = self._preset_box.current()
        self._preset_box["values"] = [
            f"{number}: {name}" if name else f"{number}"
            for number, name in enumerate(self._preset_names, start=1)
        ]
        self._preset_box.current(max(selected, 0))

    def _fill_store_name(self) -> None:
        """Offer the slot's current name, so that storing does not silently erase it."""
        self._store_name.set(self._preset_names[self._preset_box.current()])

    # --- actions ----------------------------------------------------------------

    def _selected_preset(self) -> int:
        return self._preset_box.current() + 1

    def _rename(self) -> None:
        self._guarded(lambda: self._actions.rename(self._device_name.get().strip()))

    def _recall(self) -> None:
        number = self._selected_preset()
        question = f"Recall preset {number}? The amplifier's current settings are replaced."
        if messagebox.askokcancel(PAGE_TITLE, question):
            self._guarded(lambda: self._actions.recall_preset(number))

    def _store(self) -> None:
        number = self._selected_preset()
        question = f"Store the amplifier's current settings in preset {number}, replacing what is there?"
        if messagebox.askokcancel(PAGE_TITLE, question):
            self._guarded(lambda: self._actions.store_preset(number, self._store_name.get().strip()))

    def _factory_reset(self) -> None:
        question = "Reset the amplifier to its factory settings? This cannot be undone."
        if messagebox.askokcancel(PAGE_TITLE, question, icon="warning", default="cancel"):
            self._guarded(self._actions.factory_reset)

    @staticmethod
    def _guarded(action: Callable[[], None]) -> None:
        try:
            action()
        except ValueError as error:
            messagebox.showwarning(PAGE_TITLE, str(error))
