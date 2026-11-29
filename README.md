# MK-Audio for Linux (KA-1800 DSP amplifier)

Python/Tk replacement for the serial-port functions of `MK-Audio.exe` V1.0.0.0.
The protocol was recovered from the Windows binary by static analysis.

**Nothing here has been tested against a real amplifier.** Try it first with
the speakers disconnected or the amplifier turned down, and compare the result
on the amplifier's own display.

![Out 1 page of the tool](docs/screenshot.png)

## Run

```bash
sudo usermod -aG dialout $USER     # once, then log out and in again
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m mk_audio
.venv/bin/python -m unittest discover -s tests
```

## Use

1. Pick the CH340 port and press **Connect**. The tool scans for the amplifier
   and replays the original program's handshake; the status line shows the
   amplifier's ID once it answers.
2. Open a channel page (In A, In B, Out 1, Out 2), set values and press the
   **Send** button of that row. Nothing is transmitted until you press Send.
3. The **Traffic** page shows every frame in both directions, can save the
   log, and can send a raw payload.

The controls do **not** show the amplifier's current settings: the tool does
not decode the settings dump the amplifier sends after connecting. Each Send
transmits only that row.

## What is implemented

| Function | Channels | Notes |
| --- | --- | --- |
| Volume, mute, polarity, delay | all | volume -70 ... +10 dB, delay up to 30 ms (25.5 ms on inputs) |
| High pass / low pass | all | Butterworth, Bessel, Linkwitz, 12-48 dB/oct |
| Parametric EQ | 7 bands on inputs, 15 on outputs | +/-12 dB, Q 0.3-15, per-band and global bypass |
| Compressor | outputs | ratio, attack, release as raw slider values |
| Noise gate | inputs | attack, release as raw slider values |

Not implemented: reading settings back, FIR filters, input routing/matrix,
presets (save/recall), device name, password/lock, linking, firmware upgrade,
the UDP and USB-HID transports.

## Known uncertainties

- Mute (`7F` = muted) and polarity (`0` = 180 degrees) follow the original
  program's button states; the polarity default in particular looks inverted.
- PEQ filter type numbering (PEQ, low shelf, high shelf, all pass = 0-3) is
  assumed from the order of the original selector.
- Which compressor byte is ratio, attack or release is assumed from the
  slider order; their units are unknown.
- Input delay is sent as one byte, as in the original encoder.

## Protocol

Serial, 115200 8N1.

```
AD 21 56 | seq | len_hi len_lo | payload | checksum      host -> amplifier
FD 32 E2 | seq | len_hi len_lo | payload | checksum      amplifier -> host
```

`seq` is 0 or a counter 1-201 when a reply is expected; `len` is the payload
length + 1; `checksum` is the low byte of the sum of the payload.
The payload is the 12-byte device ID followed by a command:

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

`io` is 0 for inputs and 1 for outputs, `ch` is 0 or 1.
Handshake: `FF FF` + 10 x `FF`, 500 ms, `FF EC` (both without device ID);
after the `EC` reply: `F1 7F 01`, `F5 00 01`, `FF FB 01`; after `F2 00`: `F5 7F 01`.

Code layout: `protocol.py` (framing), `commands.py` (encodings),
`transport.py` (serial port), `session.py` (handshake, addressing),
`gui.py` / `channel_page.py` (user interface).
