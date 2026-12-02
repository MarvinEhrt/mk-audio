"""Main window: connection bar, one page per channel and a traffic page."""

from __future__ import annotations

import queue
import tkinter as tk
from collections.abc import Callable
from datetime import datetime
from tkinter import filedialog, messagebox, ttk

from . import protocol, settings, settings_csv
from .channel_page import ChannelPage
from .commands import CHANNELS
from .device_page import PAGE_TITLE as DEVICE_PAGE_TITLE
from .device_page import DeviceActions, DevicePage
from .session import AmplifierSession, Event, EventKind
from .settings import DeviceSettings
from .transport import PortInfo, list_serial_ports

POLL_INTERVAL_MS = 50
LOG_FONT = ("DejaVu Sans Mono", 10)
APP_TITLE = "MK-Audio (KA-1800)"

_LOG_PREFIX = {
    EventKind.SENT: "",
    EventKind.RECEIVED: "",
    EventKind.UNPARSED: "<- unparsed          ",
    EventKind.INFO: "",
    EventKind.DEVICE_FOUND: "amplifier found, ID ",
    EventKind.DEVICE_NAME: "amplifier name: ",
    EventKind.SETTINGS: "",
    EventKind.PORT_ERROR: "port error: ",
}


class MainWindow(ttk.Frame):
    def __init__(self, root: tk.Tk) -> None:
        super().__init__(root, padding=8)
        self._window = root
        self._session: AmplifierSession | None = None
        self._ports: list[PortInfo] = []
        # Background threads only touch this queue; Tk is used from the main thread.
        self._events: queue.Queue[Event] = queue.Queue()

        self._port_choice = tk.StringVar()
        self._payload_text = tk.StringVar()
        self._expect_ack = tk.BooleanVar(value=False)
        self._status = tk.StringVar(value="Disconnected")

        pages = ttk.Notebook(self)
        pages.pack(fill="both", expand=True)
        self._channel_pages = [ChannelPage(pages, channel, self._send_commands, self._amplifier_ready)
                               for channel in CHANNELS]
        for first, second in ((0, 1), (2, 3)):  # In A <-> In B, Out 1 <-> Out 2
            self._channel_pages[first].set_partner(self._channel_pages[second])
            self._channel_pages[second].set_partner(self._channel_pages[first])
        for page in self._channel_pages:
            pages.add(page, text=page.channel.name)
        self._device_page = DevicePage(pages, DeviceActions(
            send=self._send_commands,
            read_settings=lambda: self._with_amplifier(lambda session: session.request_settings()),
            rename=lambda name: self._with_amplifier(lambda session: session.rename_device(name)),
            recall_preset=lambda number: self._with_amplifier(lambda session: session.recall_preset(number)),
            store_preset=lambda number, name: self._with_amplifier(
                lambda session: session.store_preset(number, name)),
            factory_reset=lambda: self._with_amplifier(lambda session: session.factory_reset()),
            save_file=self._save_settings_file,
            load_file=self._load_settings_file,
            export_csv=self._export_settings_csv,
        ), self._build_connection_box)
        pages.add(self._device_page, text=DEVICE_PAGE_TITLE)
        pages.add(self._build_traffic_page(pages), text="Traffic")
        pages.select(self._device_page)  # connecting comes first
        self._show_settings(settings.default_device_settings())
        ttk.Label(self, textvariable=self._status, anchor="w").pack(fill="x", pady=(6, 0))

        self.pack(fill="both", expand=True)
        self._refresh_ports()
        self._update_controls()
        self._window.protocol("WM_DELETE_WINDOW", self._on_close)
        self._window.after(POLL_INTERVAL_MS, self._process_events)

    # --- layout -----------------------------------------------------------------

    def _build_connection_box(self, parent: tk.Misc) -> ttk.LabelFrame:
        """The port selection; it lives on the Device page."""
        row = ttk.LabelFrame(parent, text="Serial port", padding=6)
        self._port_box = ttk.Combobox(row, textvariable=self._port_choice, state="readonly", width=50)
        self._port_box.pack(side="left", fill="x", expand=True)
        self._refresh_button = ttk.Button(row, text="Refresh", command=self._refresh_ports)
        self._refresh_button.pack(side="left", padx=(6, 0))
        self._connect_button = ttk.Button(row, text="Connect", command=self._toggle_connection)
        self._connect_button.pack(side="left", padx=(6, 0))
        self._scan_button = ttk.Button(row, text="Scan", command=self._scan)
        self._scan_button.pack(side="left", padx=(6, 0))
        return row

    def _build_traffic_page(self, parent: tk.Misc) -> ttk.Frame:
        page = ttk.Frame(parent, padding=8)

        sender = ttk.LabelFrame(page, text="Send raw payload (hex; framing and checksum are added)",
                                padding=6)
        sender.pack(fill="x")
        entry = ttk.Entry(sender, textvariable=self._payload_text, font=LOG_FONT)
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<Return>", lambda _event: self._send_raw())
        ttk.Checkbutton(sender, text="Expect ack", variable=self._expect_ack).pack(side="left", padx=(6, 0))
        self._send_button = ttk.Button(sender, text="Send", command=self._send_raw)
        self._send_button.pack(side="left", padx=(6, 0))

        buttons = ttk.Frame(page)
        buttons.pack(fill="x", side="bottom", pady=(6, 0))
        ttk.Button(buttons, text="Clear", command=self._clear_log).pack(side="left")
        ttk.Button(buttons, text="Save log...", command=self._save_log).pack(side="left", padx=(6, 0))

        scrollbar = ttk.Scrollbar(page)
        scrollbar.pack(side="right", fill="y", pady=(8, 0))
        self._log = tk.Text(page, height=20, width=100, font=LOG_FONT, state="disabled",
                            wrap="none", yscrollcommand=scrollbar.set)
        self._log.pack(fill="both", expand=True, pady=(8, 0))
        scrollbar.config(command=self._log.yview)
        self._log.tag_config(EventKind.SENT.value, foreground="#1a5fb4")
        self._log.tag_config(EventKind.RECEIVED.value, foreground="#26a269")
        for kind in (EventKind.DEVICE_FOUND, EventKind.DEVICE_NAME, EventKind.SETTINGS):
            self._log.tag_config(kind.value, foreground="#26a269")
        self._log.tag_config(EventKind.UNPARSED.value, foreground="#a51d2d")
        self._log.tag_config(EventKind.PORT_ERROR.value, foreground="#a51d2d")
        self._log.tag_config(EventKind.INFO.value, foreground="#5e5c64")
        return page

    # --- connection ---------------------------------------------------------------

    def _refresh_ports(self) -> None:
        self._ports = list_serial_ports()
        labels = [port.label for port in self._ports]
        self._port_box["values"] = labels
        if self._port_choice.get() not in labels:
            self._port_choice.set(labels[0] if labels else "")
        if not labels:
            self._status.set("No serial ports found - plug in the USB adapter and press Refresh")

    def _toggle_connection(self) -> None:
        if self._session is not None:
            self._disconnect("Disconnected")
            return
        port = next((p for p in self._ports if p.label == self._port_choice.get()), None)
        if port is None:
            messagebox.showwarning(APP_TITLE, "Select a serial port first.")
            return
        try:
            self._session = AmplifierSession(port.device, self._events.put)
        except (OSError, ValueError) as error:
            messagebox.showerror(APP_TITLE, f"Cannot open {port.device}:\n{error}")
            return
        self._status.set(f"Connected to {port.device} at {protocol.BAUD_RATE} baud - scanning")
        self._append_log(f"opened {port.device}", EventKind.INFO)
        self._update_controls()
        self._scan()

    def _disconnect(self, status: str) -> None:
        if self._session is not None:
            self._session.close()
            self._session = None
        self._status.set(status)
        self._append_log(status.lower(), EventKind.INFO)
        self._update_controls()

    def _update_controls(self) -> None:
        connected = self._session is not None
        self._connect_button.config(text="Disconnect" if connected else "Connect")
        self._port_box.config(state="disabled" if connected else "readonly")
        self._refresh_button.config(state="disabled" if connected else "normal")
        for widget in (self._scan_button, self._send_button):
            widget.config(state="normal" if connected else "disabled")

    # --- sending ------------------------------------------------------------------

    def _scan(self) -> None:
        if self._session is not None:
            self._session.scan()

    def _send_commands(self, bodies: list[bytes]) -> None:
        self._with_amplifier(lambda session: session.send_commands(bodies))

    def _amplifier_ready(self) -> bool:
        return self._session is not None and self._session.device_id is not None

    def _with_amplifier(self, action: Callable[[AmplifierSession], None]) -> None:
        """Run ``action`` if an amplifier has answered; otherwise tell the user why not."""
        if self._session is None:
            messagebox.showwarning(APP_TITLE, "Connect to the amplifier first.")
        elif self._session.device_id is None:
            messagebox.showwarning(APP_TITLE, "No amplifier has answered yet. Press Scan and check the "
                                              "Traffic page.")
        else:
            action(self._session)

    # --- settings ---------------------------------------------------------------

    def _show_settings(self, device: DeviceSettings) -> None:
        for page, channel_settings in zip(self._channel_pages, device.channels):
            page.show(channel_settings)
        self._device_page.show(device)

    def _collect_settings(self) -> DeviceSettings:
        device = DeviceSettings(channels=[page.collect() for page in self._channel_pages])
        self._device_page.collect(device)
        return device

    def _save_settings_file(self) -> None:
        self._write_settings(".json", settings.save_file, "saved")

    def _export_settings_csv(self) -> None:
        self._write_settings(".csv", settings_csv.export_file, "exported")

    def _write_settings(self, extension: str, write: Callable[[str, DeviceSettings], None], done: str) -> None:
        """Ask for a file name and write what is on the pages with ``write``."""
        try:
            device = self._collect_settings()
        except ValueError as error:
            messagebox.showwarning(APP_TITLE, str(error))
            return
        path = filedialog.asksaveasfilename(defaultextension=extension,
                                            initialfile=f"mk-audio-settings{extension}")
        if path and self._written(path, lambda: write(path, device)):
            self._status.set(f"Settings {done} to {path}")

    @staticmethod
    def _written(path: str, write: Callable[[], None]) -> bool:
        """Run a file-writing action; tell the user if it fails."""
        try:
            write()
        except OSError as error:
            messagebox.showerror(APP_TITLE, f"Cannot save {path}:\n{error}")
            return False
        return True

    def _load_settings_file(self) -> None:
        path = filedialog.askopenfilename(filetypes=[("Settings", "*.json"), ("All files", "*")])
        if not path:
            return
        try:
            device = settings.load_file(path)
        except (OSError, ValueError) as error:
            messagebox.showerror(APP_TITLE, f"Cannot load {path}:\n{error}")
            return
        self._show_settings(device)
        self._status.set(f"Loaded {path} - nothing has been sent to the amplifier")

    def _send_raw(self) -> None:
        try:
            payload = protocol.parse_hex(self._payload_text.get())
        except ValueError:
            messagebox.showwarning(APP_TITLE, "The payload is not valid hex, e.g. 'FF EC'.")
            return
        if payload and self._session is not None:
            try:
                self._session.send_raw(payload, self._expect_ack.get())
            except ValueError as error:
                messagebox.showwarning(APP_TITLE, str(error))

    # --- events and log -----------------------------------------------------------

    def _process_events(self) -> None:
        while True:
            try:
                event = self._events.get_nowait()
            except queue.Empty:
                break
            self._append_log(_LOG_PREFIX[event.kind] + event.text, event.kind)
            if event.kind is EventKind.DEVICE_FOUND:
                self._status.set(f"Amplifier found, ID {event.text}")
            elif event.kind is EventKind.DEVICE_NAME:
                self._device_page.show_name(event.text)
            elif event.kind is EventKind.SETTINGS and event.settings is not None:
                self._show_settings(event.settings)
                self._status.set("Controls show the amplifier's settings")
            elif event.kind is EventKind.PORT_ERROR and self._session is not None:
                self._disconnect(f"Port error: {event.text}")
        self._window.after(POLL_INTERVAL_MS, self._process_events)

    def _append_log(self, text: str, kind: EventKind) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        self._log.config(state="normal")
        self._log.insert("end", f"{timestamp}  {text}\n", kind.value)
        self._log.config(state="disabled")
        self._log.see("end")

    def _clear_log(self) -> None:
        self._log.config(state="normal")
        self._log.delete("1.0", "end")
        self._log.config(state="disabled")

    def _save_log(self) -> None:
        path = filedialog.asksaveasfilename(defaultextension=".log", initialfile="mk-audio-traffic.log")
        if path:
            text = self._log.get("1.0", "end")
            self._written(path, lambda: self._write_text(path, text))

    @staticmethod
    def _write_text(path: str, text: str) -> None:
        with open(path, "w", encoding="utf-8") as file:
            file.write(text)

    def _on_close(self) -> None:
        if self._session is not None:
            self._session.close()
        self._window.destroy()


def run() -> None:
    root = tk.Tk()
    root.title(APP_TITLE)
    root.minsize(1240, 800)
    MainWindow(root)
    root.mainloop()
