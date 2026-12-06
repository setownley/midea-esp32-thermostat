# Midea AC thermostat on an ESP32-C3 (MicroPython, local network only)

An ESP32-C3 reads a DHT11, decides when the room needs cooling, and switches a
Midea air conditioner on and off **directly over the local network**. No cloud,
no Home Assistant, no PC in the loop.

The useful part for other projects is [`midea_lan.py`](midea_lan.py): a single-file
MicroPython port of the Midea V3 ("8370") LAN protocol, about 300 lines, using only
`socket`, `struct`, `hashlib` and `cryptolib`. It also runs unchanged under CPython.

Why not just use the AC's own thermostat? On the portable unit this was built for,
the AC's thermostat stops the compressor but leaves the fan running. This switches
the whole unit off.

## Tested with

| Part | Details |
|---|---|
| AC | Midea MPPA26C portable, Wi-Fi module speaking protocol V3 on port 6444, device type `0xAC` |
| Board | ESP32-C3 SuperMini with 0.42" SSD1306 OLED (72x40 visible) |
| Firmware | MicroPython 1.28.0, `ESP32_GENERIC_C3` |
| Sensor | DHT11 on GPIO3 |
| Reference | [msmart-ng](https://github.com/mill1000/midea-msmart) 2026.11.1 |

Other Midea-built air conditioners that msmart-ng can control with a token and key
should work, but only the unit above has been tested.

## How it behaves

- AC **on** (Cool) when the room reaches `ON`; **fully off** at `OFF = ON - 1`.
- `ON` is chosen with the BOOT button (20..28 C), saved to flash 2 s after the last
  press, and survives a reboot. First boot: 26.
- The AC setpoint is `SET = OFF - 3` (never below 16), so the AC's own thermostat
  never stops the compressor first.
- The AC is not switched within 3 minutes of its last on/off change, nor in the
  first 3 minutes after the board boots.
- Every exchange with the AC is a fresh authenticated session that is closed
  afterwards (state read every 60 s, plus commands). Failures retry with a
  doubling delay, 10 s up to 5 min.

Screen, 9 characters by 5 rows (optional: with no OLED fitted the firmware still
runs and the same rows are on the HTTP page):

```
NOW 25C     room temperature
DONE        status (see below)
ON 26       switch-on temperature
SET 22      setpoint sent to the AC
ON  -74dB   AC state as the AC reports it, then the board's Wi-Fi signal (dBm)
```

| Status | Meaning |
|---|---|
| `ERR SENS` | no good DHT11 reading for 10 s |
| `ERR AC` | three failures in a row reaching, authenticating with or commanding the AC |
| `WAIT m:ss` | a change is held by the 3-minute minimum on/off time |
| `CALL YES` / `CALL NO` | switching the AC on / off (sending or retrying) |
| `DONE` | the AC confirmed it is in the wanted state |

The signal reading refreshes every 5 s and shows `--` when Wi-Fi is down.

`GET http://<board-ip>/` returns the same information as JSON (read-only).

## Setup

1. **Get the AC's token and key.** They come from the Midea cloud once, then
   everything is local. With `msmart-ng` installed on a PC:

   ```
   pip install msmart-ng
   python get_midea_token.py <AC_IP_ADDRESS>
   ```

2. **Create your private settings.** Copy `ac_secrets.example.py` to `ac_secrets.py`
   and fill in Wi-Fi, AC IP, device ID, token and key. This file is in `.gitignore`.

3. **Flash MicroPython** on the ESP32-C3 and copy the files. You also need
   `ssd1306.py` from [micropython-lib](https://github.com/micropython/micropython-lib/tree/master/micropython/drivers/display/ssd1306).

   ```
   pip install mpremote
   mpremote connect <PORT> cp ssd1306.py :ssd1306.py + cp midea_lan.py :midea_lan.py + cp ac_secrets.py :ac_secrets.py + cp main.py :main.py + reset
   ```

Wiring: DHT11 data on GPIO3; OLED on I2C0 (SCL GPIO6, SDA GPIO5, address 0x3C);
BOOT button on GPIO9. Pins and limits are constants at the top of `main.py`.

## Using `midea_lan.py` on its own

```python
import midea_lan as ml

ac = ml.MideaAC("192.168.1.50", DEVICE_ID, TOKEN_HEX, KEY_HEX)
st = ac.query()                           # dict: power, mode, temp, indoor, fan, ...
ac.set(True, mode=ml.MODE_COOL, temp=22)  # on; other settings are kept as they are
ac.set(False)                             # off
ac.close()
```

Any failure raises `MideaError` and closes the socket; the next call reconnects
and re-authenticates. The AC usually accepts one local connection at a time, so
close the session if another tool needs to talk to it.

## Tests

| File | What it does | Needs |
|---|---|---|
| `test_golden.py` | Byte-for-byte comparison with msmart-ng: frames, CRC, packet encryption and signing, handshake, state parsing. About 2,500 cases. | PC, `msmart-ng` |
| `test_vectors.py` | Prints digests of fixed test vectors. Run it on the PC and on the board; the output must be identical. | PC and board |
| `stage2_pc_test.py` | Query / on / off against the real AC from the PC, cross-checked with `msmart-ng query`. | PC, AC |
| `stage3_esp_test.py` | The same from the board, with free-RAM readings. | board, AC |
| `watch_esp.py` | Logs the board's status changes and cross-checks each AC switch with `msmart-ng`. | PC, board, AC |

## Known limits

- If the DHT11 stops working the screen shows `ERR SENS`, but the AC stays in its
  last state. There is no fail-safe.
- With a 1 C gap between `ON` and `OFF` and a sensor that reads whole degrees, the
  AC can cycle as often as the 3-minute limit allows.
- The token and key sit in plain text on the board's flash.
- Running without an OLED is implemented but has not been tested on hardware yet.
- `ac_thermostat.py` is the older arrangement (a PC polling the board and running
  `msmart-ng`). It is kept as a fallback and is not needed.

## Credits and licence

MIT, see [LICENSE](LICENSE). `midea_lan.py` is a port of code from
[msmart-ng](https://github.com/mill1000/midea-msmart) by Tucker Kern and earlier
contributors, whose copyright notices are kept in the licence file.

Not affiliated with or endorsed by Midea. The protocol is undocumented and may
change with a firmware update. Use at your own risk.
