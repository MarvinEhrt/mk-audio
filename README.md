# MK-Audio for Linux (KA-1800 DSP amplifier)

Python/Tk replacement for the serial-port functions of `MK-Audio.exe` V1.0.0.0.
The protocol was recovered from the Windows binary by static analysis and
re-derived a second time independently; the code was then reviewed against
those findings.

**Hardware status:** on a real KA-1800 the scan and the amplifier's
announcement have been observed and match the protocol notes below. Everything
after that (connect, reading settings, every command) is still untested. Try
it first with the speakers disconnected or the amplifier turned down, and
compare the result on the amplifier's own display.

![Out 1 page of the tool](docs/screenshot.png)

![Device page of the tool](docs/screenshot-device.png)

![EQ response graph](docs/screenshot-eq-graph.png)

## Run

```bash
sudo usermod -aG dialout $USER     # once, then log out and in again
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m mk_audio
.venv/bin/python -m unittest discover -s tests -t .
```

## Use

1. The tool opens on the **Device** page. Pick the CH340 port there and press
   **Connect**. The tool scans for the
   amplifier, replays the original program's connect sequence and reads the
   amplifier's settings into all pages. The status line shows "Amplifier
   found" and then "Controls show the amplifier's settings". **Scan** repeats
   the search.
2. On a channel page (In A, In B, Out 1, Out 2) change values and press the
   **Send** button of that row, or **Send whole page...** for every row.
   Nothing is transmitted while you edit, unless you switch on live mode:
   - **Live** sends a row by itself once its values have stopped changing for
     about half a second, so half-typed numbers never reach the amplifier.
     Switching it on sends nothing; values read from the amplifier or a file
     are not sent back.
   - **Link with ...** mirrors every change to the partner channel (In A and
     In B, Out 1 and Out 2). With live mode on for both, both are sent.
   - **Copy from ...** and **Flat EQ** change the page only.
   - Each EQ band has a **Bypass** box with its own Send. The amplifier does
     not report these switches, so after reading settings they show "off".
   - **Delay** can be entered in ms, m or ft (with the air temperature).

   **Show graph...** in the Parametric EQ box opens the response graph:
   - magnitude and phase of the channel's EQ and crossover; optionally with
     volume, polarity and delay included;
   - on outputs, **Sum with ...** adds the other output and the sum of both,
     which is the view for aligning a crossover (it assumes the same signal
     goes into both outputs);
   - drag a band dot to change frequency and gain, turn the wheel over it for
     Q. This changes the values on the page; sending follows the page (Send
     button or live mode). Pointing at a dot shows its values, including the
     bandwidth in octaves.
   - EQ bands are calculated with the formulas the original program draws
     with; the crossover is a generic textbook model; the FIR filter is not
     included.
3. The **Device** page renames the amplifier, switches the input-to-output
   routing, recalls and stores the eight presets, resets to factory settings
   and saves or loads all settings as a file.
4. The **Traffic** page shows every frame in both directions, can save the
   log, and can send a raw payload.

A settings file is this tool's own JSON format, not the original's `.dr`/`.dw`.
Loading one only fills the controls; nothing is sent until you press Send.
**Export as CSV...** writes the same values as a table (channel, group, item,
parameter, value, unit) for documentation or a spreadsheet. Where a field on
screen combines a name and a number, the table keeps them apart: a crossover
is written as family (`Linkwitz`) and slope (`24`, `dB/oct`), a preset as its
number and its name. It cannot be
loaded back; use the JSON file for that.

## What is implemented

| Function | Channels | Notes |
| --- | --- | --- |
| Volume, mute, polarity | all | -69.9 ... +10 dB in 0.1 dB steps, or off |
| Delay | all | 0-30 ms on outputs, 0-20 ms on inputs, 0.1 ms steps |
| High pass / low pass | all | Butterworth, Bessel, Linkwitz, 12-48 dB/oct, 20-20000 Hz |
| Parametric EQ | 7 bands on inputs, 15 on outputs | PEQ / low shelf / high shelf, +/-12 dB, Q 0.3-15, bypass per band and for the whole EQ |
| Noise gate | inputs | threshold -135 ... -30 dB, attack and release 0-255 ms |
| Compressor | outputs | threshold -90 ... +15 dB, ratio 0-100, attack and release 0-255 ms |
| FIR filter | outputs | type, 256-512 taps, window, corner frequencies, bypass |
| Routing | In A / In B to Out 1 / Out 2 | |
| Presets | 8 slots | recall, store with a name (20 bytes), factory reset |
| Device name | | up to 10 printable ASCII characters |
| Reading settings | | on connect, after a preset recall, and on request |

Not implemented, on purpose:

- **Firmware upgrade.** The original does not validate the image; a mistake
  can leave the amplifier unusable.
- **The original's `.dr`/`.dw` files, FIR coefficient upload, linking inside
  the amplifier** (the Link box mirrors on the PC only), **the sine test
  generator**. Either the amplifier's replies
  are unknown, or one frame would write a block of unverified data.
- **Level meters.** The original program contains no decoder for them.
- **UDP and USB-HID transports.** Whether the amplifier uses them as coded in
  the original could not be established.
- **Lock / password.** In the original this is a password stored on the PC.

## Known uncertainties

- Mute (`7F` = muted) follows the state of the original's button.
- Polarity is sent as the original labels it: `0` = "180 degrees", `1` =
  "0 degrees". The original's own start-up value is `0`, so check this one on
  the amplifier first.
- Per-band bypass (`04 08`) was read from the original's encoder once and not
  re-checked like the other commands.
- The compressor ratio is the original's 0-100 slider value. Its drawing
  suggests 0 = no compression and 100 = limiter; what the amplifier does with
  it is not known.
- The FIR settings are what the original sends; that the amplifier designs
  the filter from them is assumed.
- The amplifier's replies (acknowledgements, status frames, the settings
  block) are known only from how the original program reads them.
- A lost heartbeat is not repeated, unlike in the original, because it is not
  known whether the amplifier acknowledges it.

## Protocol

Serial, 115200 8N1.

```
AD 21 56 | seq | len_hi len_lo | payload | checksum      host -> amplifier
FD 32 E2 | seq | len_hi len_lo | payload | checksum      amplifier -> host
FD 32 E2 | seq | 00 00                                   bare acknowledgement
```

The amplifier sends some frames with the host marker `AD 21 56` (observed: its
`EC` announcement). Such a frame with a sequence number is acknowledged with
`FD 32 E2 seq 00 0E <device id> 00 00`, as the original does. The Traffic page
tags these frames `[AD 21 56]`.

`seq` is 0, or a counter 1-201 when an acknowledgement is expected; `len` is
the payload length + 1; `checksum` is the low byte of the sum of the payload.
An unacknowledged frame is sent up to three times (waiting 0.3-1 s each),
then the queue is dropped. The payload is the 12-byte device ID followed by a
command:

| Command | Bytes after the device ID |
| --- | --- |
| Volume | `01 io ch hi lo` (raw = dB x 10 + 700, 0 = off) |
| Mute | `02 io ch 7F/00` |
| Delay | `07 io ch [hi] lo` (raw = ms x 10; `hi` only for outputs) |
| Polarity | `08 io ch 00/01` |
| EQ bypass | `04 01 io ch 00/01` |
| High / low pass type | `04 02` / `04 03` `io ch type` |
| High / low pass frequency | `04 04` / `04 05` `io ch hi lo` (Hz) |
| PEQ band | `04 06 io ch band type gain q hi lo` (gain = (dB + 12) x 10, q = Q x 10) |
| PEQ band bypass | `04 08 io ch band 00/01` |
| Compressor | `05 01..05 io ch value` (enable, threshold = dB + 90, ratio, attack, release) |
| Noise gate | `06 01/02/03/05 io ch value` (enable, threshold = dB + 135, attack, release) |
| Routing | `21 00 in 01 out 00/01` |
| FIR settings | `F2 0C 01 ch type taps_hi taps_lo window low_hi low_lo high_hi high_lo min_dB` (type + `80` when bypassed) |
| FIR bypass | `0D 01 ch 7F/00` |
| Preset recall / store | `F3 01 n` / `F3 00 n` (n = 1-8) |
| Preset name | `DA n` + 20 bytes UTF-8, zero padded |
| Factory reset | `F4 FA` |
| Device name | `FB 01` + 10 bytes, zero padded |

`io` is 0 for inputs and 1 for outputs, `ch` is 0 or 1.

Session (`n` = device number, 1 for the first amplifier found):

| Step | Sent | Amplifier |
| --- | --- | --- |
| Scan | `FF` x 12, 500 ms, `FF EC` (no device ID) | `ID` after the first, `ID EC` after the second |
| Discovery | `F1 7F n`, `F5 00 n`, `FF FB n` | name: `FB d x name` |
| Connect | `ED` | `F1 ED 7F` |
| Read settings | `FF F2 00 n` | `F2 00` + settings block |
| ... done | `F5 7F n` | |
| Idle | `FA n` every 2 s | |
| Preset recall | `F5 00 n`, `F3 01 k`, `F5 7F n` | `F1 F3 7F`, then settings are read again |
| Disconnect | `F1 7F n`, 50 ms, `F0 7F 00 26 00` | |

The settings block holds two 53-byte input records, two 105-byte output
records, then the active preset, device name and preset names; see
`settings.py` for the layout.

Code layout: `protocol.py` (framing), `commands.py` (encodings),
`settings.py` (settings model, block decoder, files), `settings_csv.py`
(CSV export), `transport.py` (serial
port), `session.py` (connect sequence, acknowledgements), `response.py` (response
model for the graph), `gui.py`, `channel_page.py`, `device_page.py`,
`eq_graph.py`, `widgets.py` (user interface).
