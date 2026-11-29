"""Small reusable input widgets for the settings pages."""

from __future__ import annotations

import tkinter as tk
from enum import IntEnum
from tkinter import ttk

NUMBER_WIDTH = 8


class NumberField:
    """A spin box bound to a numeric range."""

    def __init__(self, parent: tk.Misc, limits: tuple[float, float], step: float = 1.0,
                 whole: bool = False) -> None:
        self._limits = limits
        self._whole = whole
        self._variable = tk.StringVar()
        self.widget = ttk.Spinbox(parent, from_=limits[0], to=limits[1], increment=step,
                                  textvariable=self._variable, width=NUMBER_WIDTH)
        self.set(limits[0])

    def set(self, number: float) -> None:
        self._variable.set(f"{number:g}")

    def set_enabled(self, enabled: bool) -> None:
        self.widget.state(["!disabled"] if enabled else ["disabled"])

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
        return round(number) if self._whole else number


class ChoiceField:
    """A drop-down for an enumerated wire value.

    Values reported by the amplifier that this tool does not know are shown as
    "unknown (n)" and refused when sending, instead of being silently replaced.
    """

    def __init__(self, parent: tk.Misc, choices: type[IntEnum], width: int = 16) -> None:
        self._by_label = {choice.label: choice for choice in choices}
        self._variable = tk.StringVar()
        self._unknown_raw: int | None = None
        self.widget = ttk.Combobox(parent, textvariable=self._variable, values=list(self._by_label),
                                   state="readonly", width=width)
        self.set(next(iter(choices)))

    def set(self, raw: int) -> None:
        label = next((label for label, choice in self._by_label.items() if choice == raw), None)
        self._unknown_raw = None if label is not None else int(raw)
        self._variable.set(label if label is not None else f"unknown ({raw})")

    def raw(self) -> int:
        """The wire number on display, even an unknown one - for saving, never for sending."""
        choice = self._by_label.get(self._variable.get())
        if choice is not None:
            return int(choice)
        if self._unknown_raw is None:
            raise ValueError(f"'{self._variable.get()}' is not a known setting")
        return self._unknown_raw

    def value(self) -> IntEnum:
        try:
            return self._by_label[self._variable.get()]
        except KeyError:
            raise ValueError(f"Cannot send '{self._variable.get()}': not a known setting") from None

    def on_change(self, callback) -> None:
        self.widget.bind("<<ComboboxSelected>>", lambda _event: callback())


class NumberChoiceField:
    """A drop-down of plain numbers (e.g. FIR tap counts)."""

    def __init__(self, parent: tk.Misc, numbers: tuple[int, ...]) -> None:
        self._variable = tk.StringVar(value=str(numbers[0]))
        self.widget = ttk.Combobox(parent, textvariable=self._variable, state="readonly",
                                   values=[str(number) for number in numbers], width=NUMBER_WIDTH)

    def set(self, number: int) -> None:
        self._variable.set(str(number))

    def value(self) -> int:
        return int(self._variable.get())


class Toggle:
    """A check box with its own boolean variable."""

    def __init__(self, parent: tk.Misc, text: str = "") -> None:
        self._variable = tk.BooleanVar(value=False)
        self.widget = ttk.Checkbutton(parent, text=text, variable=self._variable)

    def set(self, value: bool) -> None:
        self._variable.set(bool(value))

    def value(self) -> bool:
        return self._variable.get()


def grid_row(row: int, *widgets: tk.Widget | None) -> None:
    """Place widgets left to right in one grid row; ``None`` leaves a cell empty."""
    for column, widget in enumerate(widgets):
        if widget is not None:
            widget.grid(row=row, column=column, sticky="w", padx=3, pady=2)
