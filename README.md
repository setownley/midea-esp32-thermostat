# ESP32-C3 thermostat for Midea portable air conditioners

Turns the AC **fully off** (compressor and fan) at your temperature, using its own sensor. It talks to the AC directly over your home Wi-Fi: no cloud and no PC once it is set up. Runs MicroPython.

<p align="center">
  <img src="docs/board.jpg" width="380" alt="ESP32-C3 with 0.42 inch OLED running the controller, DHT11 sensor on a mini breadboard, and a wire antenna added">
</p>

**In this page:** [What it's for](#what-its-for) · [Setup guide](#setup-guide) · [Troubleshooting](#troubleshooting) · [The screen](#the-screen) · [Control from the PC](#control-from-the-pc) · [What's in this repo](#whats-in-this-repo) · [What's changed](#whats-changed) · [Upgrades and help wanted](#upgrades-and-help-wanted) · [Credits and licence](#credits-and-licence)

## What it's for

**The problem.** On our Midea portable AC (MPPA26C), in Cool mode, reaching the set temperature stops the compressor but **not the fan**. The fan keeps circulating air until the room warms past the unit's restart point, and then the compressor starts again. The unit has no setting to make the fan stop as well. Using the iSense ("Follow Me") remote doesn't change this: it only changes *where* the temperature is measured, not what the unit does when it gets there.

**What this does.** A small ESP32-C3 board with its own temperature sensor sits where you are and acts as the thermostat:

- **Room at or above ON:** it switches the AC **on** in Cool.
- **Room at or below OFF:** it switches the AC **fully off**, compressor **and** fan.
- **Choose ON** with the board's BOOT button: 20–28 °C. OFF is always ON − 1. The choice is saved and kept after power cuts.
- **Hold BOOT for 1.5 seconds** to switch the controller off, and again to switch it back on. Going off switches the AC off straight away and then leaves it alone.
- **SET** (the target sent to the AC) is kept below OFF, so the AC's own thermostat never stops the compressor first and leaves the fan running.
- **Minimum on and off times of 2 minutes 30 seconds** protect the compressor.
- **A small screen** shows the room temperature, what the controller is doing, your settings, and the AC's state.
- **No cloud:** it talks to the AC directly over your home Wi-Fi. Midea's cloud is only needed once, during setup, to get the AC's token and key.

**Why you might use it:**
- you want the AC fully off, not fan-only, once the room is cool enough
- you want it to react to the temperature where you are, not at the unit
- you want a physical controller with a screen, with no phone, app or cloud in the loop

---

## Setup guide

This guide takes you from a new Midea AC and a blank ESP32-C3 to the controller running on its own.

When we set this up, most of our time went on getting three values out of Midea, not on the ESP32. This guide records what worked for us:
- the AC's **IP address**
- its **device ID**
- its **token and key** (needed to send it encrypted local commands)

Follow the steps in order. Each step has a check, so you know it worked before moving on.

> Tested on a Midea **MPPA26C** portable (Australia, SmartHome app) and an ESP32-C3 "SuperMini" with a 0.42" 72x40 OLED, using Windows 11, Python 3.12 and MicroPython. Other Midea V3 units should behave the same, but this hasn't been tested.

---

## Two kinds of Python

This project uses both:

| Runs on | Language | What runs there | How it's installed |
|---|---|---|---|
| **Your PC** | Regular Python 3 (python.org) | msmart-ng, midealan, mpremote, esptool, `get_keys.py`, `acctl.py` | Part A1 |
| **The ESP32-C3** | **MicroPython** | `main.py`, `thermostat.py`, `rescue.py`, `ctl.py`, `midea_lan.py`, `ssd1306.py`, `ac_secrets.py`, `wifi_test.py` | Part B2 (flashed onto the board) |

The ESP32 files are copied onto the board with `mpremote` and run there, not on the PC. `wifi_test.py` is MicroPython too: `mpremote ... run wifi_test.py` sends it to the board and runs it there.

---

## What you need

- A Midea AC with Wi-Fi that works with the **SmartHome** (MSmartHome) app.
- A 2.4 GHz Wi-Fi network. **The ESP32-C3 cannot use 5 GHz.**
- An ESP32-C3 board with a built-in 0.42" 72x40 OLED (on I²C SDA=GPIO5 / SCL=GPIO6), as used by `thermostat.py`, and a USB **data** cable. Charge-only cables don't work.

  *The board we used is in the photo at the top of this page. The wire loop at the top is an antenna added across the ceramic chip antenna, following [Elektor's ESP32-C3 SuperMini antenna mod](https://www.elektormagazine.com/articles/boosting-wifi-range-of-the-esp32c3-supermini-antenna-mod). Optional, but it helps if your Wi-Fi signal is weak (see B3).*
- A **DHT11** temperature sensor: data pin to **GPIO3**, plus 3V3 and GND.
- Optional: a push-to-make switch between **3V3** and **GPIO0**, if you want a button away from the board. No resistor needed. It does the same as BOOT.
- A Windows PC with **Python 3** from python.org. Tick **"Add python.exe to PATH"** when installing.

---

## Part A: Get the AC's IP, ID, token and key (on the PC)

### A1. Install the tools

```powershell
py -m pip install msmart-ng mpremote esptool
py -m pip install https://github.com/wuwentao/midea-lan/archive/refs/heads/main.zip
```

**If `msmart-ng`, `mpremote` or `midealan` give "not recognized":** Python's Scripts folder isn't on your PATH. Add the folder named in pip's yellow **WARNING** to your user PATH, then open a new PowerShell window. Alternatively, run them as `py -m mpremote ...`.

> Why `midea-lan` from GitHub: Midea's cloud now gives tokens only to the **account that owns the AC**, and only via that account's **regional** server. The routing fix that finds the right server is in midea-lan's latest code. msmart-ng's own `discover` logs in to the NetHome Plus cloud, so SmartHome accounts fail there with `3102 account does not exist`.

### A2. Pair the AC in the SmartHome app, using an EMAIL account

1. Install the **SmartHome** app.
2. Create an account with an **email address and a password**.
   - **Don't use a phone-number login.** The token tools reject phone numbers (`3004 value is illegal`).
3. Add the AC in the app, with your phone on the same **2.4 GHz** network you'll use for everything else.
4. Make **one careful attempt.** If you get **error 1383 ("too frequent")**, stop and wait several hours, ideally overnight. Repeated retries seem to extend the block.
   - If the app can't find the unit, put the AC into pairing (AP) mode. On the MPPA26C, hold **POWER for 3 seconds** until the display shows `AP`. Other models differ, so check your manual.
5. **Check:** the AC can be controlled from the app with your phone's Bluetooth **off**. Without that, it may only be talking over Bluetooth and isn't actually on Wi-Fi.

### A3. Find the AC's IP address

1. Open your router's admin page and look at the connected devices. The AC usually appears as **`net_ac_XXXX`** on 2.4 GHz.
2. Note its **IP** and **MAC**.
3. Set a **DHCP reservation** (Address Reservation) for it, so the IP never changes. This is recommended, not essential: if the address does change, the controller finds the AC again by its device ID.

### A4. Make Windows allow the AC's replies

Windows blocks the AC's replies on networks marked **Public**. Check, then change it in an **Administrator** PowerShell if needed:

```powershell
Get-NetConnectionProfile
Set-NetConnectionProfile -InterfaceIndex <index> -NetworkCategory Private
```

### A5. Check the PC can reach the AC

```powershell
Test-NetConnection <AC_IP> -Port 6444
```

**Check:** `TcpTestSucceeded : True`.
- **If `False`:** the PC and AC are on different networks. Common causes are a guest Wi-Fi, an IoT network, or client isolation. Fix that before continuing.

### A6. Get the device ID

```powershell
midealan discover --host <AC_IP> --cloud "SmartHome" --username "you@example.com" --password "yourpassword"
```

Look for the line `Discovered device <DEVICE_ID> at <AC_IP>: type 0xac ...`.
- The command also reads the AC's state. If you see a state dump, the account and cloud routing are working.
- `Authentication failed` warnings at the end are normal: it tries several candidate keys.

### A7. Print the token and key

`midealan` doesn't print them, so save this as `get_keys.py` and run `py get_keys.py <DEVICE_ID>`:

```python
import asyncio, getpass, inspect, sys
import aiohttp
from midealan.cloud import get_midea_cloud

async def maybe_await(x):
    return await x if inspect.isawaitable(x) else x

async def main(device_id: int) -> None:
    account = input("SmartHome email: ").strip()
    password = getpass.getpass("SmartHome password: ")
    async with aiohttp.ClientSession() as session:
        cloud = await maybe_await(get_midea_cloud(
            cloud_name="SmartHome", session=session, account=account, password=password))
        if cloud is None or not await cloud.login():
            print("Login failed.")
            return
        keys = await cloud.get_cloud_keys(device_id)
        for idx, k in (keys or {}).items():
            print(f"Candidate {idx}:\n  Token = {k.get('token')}\n  Key   = {k.get('key')}\n")

asyncio.run(main(int(sys.argv[1])))
```

It usually prints **two candidates**. Only one is right.

### A8. Find the right candidate

Try each candidate pair:

```powershell
msmart-ng query <AC_IP> --id <DEVICE_ID> --token <TOKEN> --key <KEY>
```

**Check:** the correct pair prints `Authentication ... successful` and a device state with `'supported': True`.

Optional control test:

```powershell
msmart-ng control <AC_IP> --id <DEVICE_ID> --token <TOKEN> --key <KEY> power_state=true operational_mode=cool target_temperature=22 beep=0
msmart-ng control <AC_IP> --id <DEVICE_ID> --token <TOKEN> --key <KEY> power_state=false beep=0
```

**Save the working ID, token and key.** Then clear your PowerShell history, because it now contains your password:

```powershell
Clear-History
Remove-Item (Get-PSReadLineOption).HistorySavePath
```

---

## Part B: Set up the ESP32-C3

### B1. Find the board's COM port

```powershell
mpremote devs
```

The ESP32-C3 is the line with VID **`303a`** (Espressif), e.g. `COM71 ... 303a:1001`.

- **If nothing appears:** try a different (data) cable.
- **Port busy:** close BIPES, Thonny, the Arduino IDE, or anything else that might hold the port.

### B2. Install MicroPython (skip if it's already on the board)

1. Download the latest `ESP32_GENERIC_C3-....bin` from https://micropython.org/download/ESP32_GENERIC_C3/
2. Flash it:
   ```powershell
   py -m esptool --port <PORT> erase_flash
   py -m esptool --port <PORT> --baud 460800 write_flash 0 ESP32_GENERIC_C3-<date>-<version>.bin
   ```
   - **If it can't connect:** hold **BOOT**, tap **RESET** (or plug the board in while holding BOOT), release BOOT, and retry.
   - **If it fails partway:** drop `--baud 460800`.

### B3. Test Wi-Fi before anything else

Small ESP32-C3 boards have weak antennas. **A weak signal is reported as `STAT_WRONG_PASSWORD`**, even when the password is right. Run this test first. Save it as `wifi_test.py` with your 2.4 GHz SSID and password:

```python
import network, time
SSID = "your-2.4GHz-ssid"
PASSWORD = "your-password"
names = {getattr(network, n): n for n in dir(network) if n.startswith("STAT_")}
wlan = network.WLAN(network.STA_IF)
wlan.active(True)
wlan.disconnect()
time.sleep(1)
wlan.connect(SSID, PASSWORD)
for i in range(40):
    s = wlan.status()
    print(i, s, names.get(s, "?"))
    if wlan.isconnected():
        print("CONNECTED, IP:", wlan.ifconfig()[0])
        break
    time.sleep(0.5)
```

```powershell
mpremote connect <PORT> run wifi_test.py
```

**What the result means:**
- **`CONNECTED, IP: ...`:** good. A few `STAT_WRONG_PASSWORD` lines before it are normal on a weak signal.
- **Never connects but your phone joins that network with the same password:** it's range.
  - Move the board closer to the router.
  - Or do the antenna mod: solder 31 mm of stiff wire across the ceramic chip antenna, as in the photo at the top of this page. See [Elektor's write-up](https://www.elektormagazine.com/articles/boosting-wifi-range-of-the-esp32c3-supermini-antenna-mod).
  - **Don't add `wlan.config(txpower=...)`.** It made things worse in testing.
- **`STAT_NO_AP_FOUND`:** wrong SSID, or you used the 5 GHz network's name. Many routers use different names for the two bands (e.g. `..._CDE4` for 2.4 GHz and `..._CDE5` for 5 GHz).

### B4. Fill in `ac_secrets.py`

Copy `ac_secrets.example.py` to `ac_secrets.py`, then enter the values from Part A and your Wi-Fi details (see the comments in the file):
- Wi-Fi SSID (2.4 GHz) and password
- AC IP (the starting address; the controller searches for the AC by device ID if it later changes)
- device ID
- token and key

**Control from the PC (optional):** to use `acctl.py` (see [Control from the PC](#control-from-the-pc)), also set `CTL_PASSWORD` to a password of your own. Leave it empty and the board is read-only on the network.

**Fahrenheit:** if you want the screen in °F, change `UNITS = "C"` to `UNITS = "F"` near the top of `thermostat.py` before the next step.

> **Never commit `ac_secrets.py` to GitHub.** Keep it in `.gitignore`. Commit an `ac_secrets.example.py` with placeholders instead.

### B5. Deploy

First install the display driver. This downloads MicroPython's own `ssd1306` driver on the PC and copies it to the board:

```powershell
mpremote connect <PORT> mip install ssd1306
```

Then copy the project files and restart the board:

```powershell
mpremote connect <PORT> cp midea_lan.py :midea_lan.py + cp ctl.py :ctl.py + cp rescue.py :rescue.py + cp thermostat.py :thermostat.py + cp ac_secrets.py :ac_secrets.py + cp main.py :main.py + reset
```

The board runs `main.py` on every power-up. `main.py` starts `thermostat.py`, and falls back to `rescue.py` if the thermostat cannot run.

### B6. Check it's working

1. **Screen:** you should see `WiFi...`, then `WiFi OK` and the IP, then the status screen.
2. **Note the ESP32's IP** (shown on screen, or via `mpremote connect <PORT> repl` then Ctrl+D). Reserve it in your router like the AC.
3. **Stop anything else talking to the AC** (msmart-ng, scripts, Home Assistant). The AC usually accepts only one local connection at a time.
4. **Status line:** for the first 2 minutes 30 seconds after power-up the controller will not switch the AC, and shows `WAIT m:ss` if it wants to. After that it should settle on `DONE`.
5. **Press BOOT once:** the ON temperature appears full screen, for example `27°`. Press again to step it; stop for 2 seconds and it is saved.
6. **Hold BOOT for 1.5 seconds:** the screen shows a full-screen `OFF` and the AC switches off straight away. Hold again for `ON`.
7. **If the unit has a "Follow Me" / iSense remote:** switch the controller off (step 6), then watch the AC for 10 minutes. If it switches back on by itself, disable iSense on the remote.

**To stop using the controller for a while, hold BOOT for 1.5 seconds. Don't unplug the AC to stop it.** While the AC is unplugged the router can hand its address to another device, and the controller shows `ERR AC` until it finds the AC again.

---

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| App pairing: error **1383** "too frequent" | Midea's servers rate-limit pairing attempts | Stop. Wait hours (ideally overnight), then make one careful attempt |
| `msmart-ng discover`: **No devices found** | Windows network set to Public, or a different subnet | A4, A5 |
| `msmart-ng discover`: **3102 this account does not exist** | `discover` uses the NetHome Plus cloud | Use `midealan` (A6–A7) |
| Login **3102** with correct email/password | Account's regional server not found | Use midea-lan's latest code from GitHub (A1) |
| Login **3004 value is illegal** | Phone-number account | Use an email account (A2) |
| `invalid fromhex value` | Token/key placeholders not replaced | Paste the real values |
| ESP32 `STAT_WRONG_PASSWORD`, phone connects fine | Weak signal | B3 |
| ESP32 `Wifi Internal State Error` / `sta is connecting` | Re-ran code while the previous connect attempt was still in progress | Press RESET before running again |
| Screen shows sensor errors | Sensor on a different GPIO than the code expects | Match the wiring to `thermostat.py` |
| AC switches itself back on | iSense/Follow Me remote overriding | Disable iSense on the remote |
| Screen shows `ERR AC` | The AC is unplugged, off the Wi-Fi, or its address changed | Check the AC has power and its Wi-Fi light is on. The controller retries by itself, searching for the AC by device ID; allow up to 5 minutes |
| AC switches on and off every few minutes | The sensor reads whole degrees and ON and OFF are 1 °C apart; worse if the sensor sits in the AC's air stream | Move the board out of the air stream |
| Controller's temperature is 1–2 °C off the AC's remote | Normal for a DHT11, which is rated to about ±2 °C | Choose the ON temperature by how the room feels, not by the number |
| `ImportError: no module named 'ssd1306'` | Display driver not installed | Run the `mip install` line in B5 |

---

## The screen

Five rows of nine characters:

```
NOW 28°C     room temperature
DONE         status (see the table)
ON 27°C      switch-on temperature (OFF is always ON - 1)
SET 23°C     target sent to the AC (OFF - 3, never below 16)
ON  -70dB    AC state as the AC itself reports it, then the board's Wi-Fi signal
```

| Status | Meaning |
|---|---|
| `DONE` | the AC confirmed it is in the wanted state |
| `CALL YES` / `CALL NO` | switching the AC on / off (sending or retrying) |
| `WAIT m:ss` | a change is held by the minimum on/off time of 2 minutes 30 seconds (also for that long after the board boots) |
| `ERR AC` | three failures in a row reaching, authenticating with or commanding the AC |
| `ERR SENS` | no good sensor reading for 10 seconds |

**The BOOT button:**

- **Press once:** the ON temperature is shown full screen, for example `27°`. Nothing changes.
- **Press again:** each press steps it on: 28, 20, 21 … Stop for 2 seconds and the number on screen is saved.
- **Hold for 1.5 seconds:** the controller switches off. The AC is switched off straight away, the screen shows a full-screen `OFF`, and the board then leaves the AC alone, so the AC's own remote still works. Short presses do nothing while it is off.
- **Hold for 1.5 seconds again:** the controller switches back on. The screen shows `ON` for 4 seconds, then normal control resumes with no wait.
- Off or on is saved and kept after power cuts.

**Optional external switch:** wire a push-to-make switch between the board's **3V3** pin and **GPIO0**. No resistor is needed; the firmware uses the chip's built-in pull-down. It does exactly what BOOT does, and both work at any time. Keep the wire short (about a metre); on a long run, add a 10 kΩ resistor from GPIO0 to GND if you see false presses.

**Other things to know:**

- **Fahrenheit:** set `UNITS = "F"` near the top of `thermostat.py` before copying it to the board. The screen then shows °F. The sensor and the AC still work in whole °C, so the nine choices appear as 68, 70, 72, 73, 75, 77, 79, 81 and 82 °F.
- **If the AC's address changes:** after three failed connections the board searches the network for the AC by its device ID, switches to the new address and remembers it.
- **Wi-Fi signal:** closer to zero is stronger. About -60 is good, the -70s are weak but usable, and below about -80 connections start to drop. `--` means no Wi-Fi.
- **Status page:** `http://<board-ip>/` returns the same rows and values as JSON (read-only).
- **No screen fitted:** the firmware carries on without one and the status page still works. This has been tested by making the display fail on a board that has one, not on a board without a screen.

## Control from the PC

Optional. Once `CTL_PASSWORD` is set in `ac_secrets.py` (the same value on the board and on the PC) and `BOARD_IP` is set on the PC, you can run the board from a command line anywhere on your network. No USB cable is needed after the first install.

```powershell
py acctl.py status
py acctl.py set 26
py acctl.py off
py acctl.py on
py acctl.py log
py acctl.py ls
py acctl.py get settings.json
py acctl.py put thermostat.py
py acctl.py restart
```

- **`set`** takes the ON temperature in °C, 20 to 28.
- **`off` / `on`** do the same as holding the button.
- **`log`** shows the board's recent messages, the ones you would otherwise need a USB cable to see.
- **`put`** replaces a file on the board. The upload is checked before the old file is touched, so a damaged transfer changes nothing. New files take effect after `restart`.
- **`status`** needs no password; everything else does.

**If you upload a broken `thermostat.py`:** the board goes into rescue mode. The screen says `RESCUE`, `py acctl.py status` shows the error, and `put` and `restart` still work, so you can send a fixed file. In rescue mode the AC is not controlled. Left alone, the board restarts every 10 minutes to try again.

**Limits:**
- The password and the files travel unencrypted. Use this on a home network you trust, not a shared one.
- `ac_secrets.py` can be replaced over the network but never read back.
- `main.py`, `rescue.py` and `ctl.py` are what keep the board reachable, so `put` refuses to replace them unless you add `--force`. If you break one of those, or the Wi-Fi details in `ac_secrets.py`, you need the USB cable.
- A `thermostat.py` that hangs without crashing is not caught by rescue mode. That also needs USB.

## What's in this repo

| File | What it is |
|---|---|
| `thermostat.py` | The thermostat firmware |
| `main.py` | Start-up file: runs `thermostat.py`, and `rescue.py` if that fails |
| `rescue.py` | Rescue mode: keeps the board reachable over Wi-Fi when `thermostat.py` is broken |
| `ctl.py` | The small web server on the board that `acctl.py` talks to |
| `acctl.py` | Command-line tool for the PC: status, set the temperature, on/off, replace files |
| `midea_lan.py` | The Midea V3 ("8370") local-network protocol in one MicroPython file, about 400 lines. It also runs under regular Python, and can be used on its own (see below) |
| `ac_secrets.example.py` | Template for your private settings |
| `test_golden.py` | Compares `midea_lan.py` byte for byte with msmart-ng: frames, checksums, encryption, signing, handshake and state parsing. About 2,500 cases, no network needed |
| `test_vectors.py` | Fixed test vectors: run it on the PC and on the board and the output must be identical |
| `test_ac_from_pc.py` | Query / on / off against the real AC from the PC, cross-checked with `msmart-ng query` |
| `test_ac_on_board.py` | The same from the board, with free-memory readings |
| `watch_esp.py` | Logs the board's status changes and cross-checks each AC switch with msmart-ng |
| `ac_thermostat.py` | The older arrangement (a PC polling the board and running msmart-ng). Kept as a fallback; not needed |

Using `midea_lan.py` in your own MicroPython project:

```python
import midea_lan as ml

ac = ml.MideaAC("192.168.1.50", DEVICE_ID, TOKEN_HEX, KEY_HEX)
st = ac.query()                           # dict: power, mode, temp, indoor, fan, ...
ac.set(True, mode=ml.MODE_COOL, temp=22)  # on; other settings are left as they are
ac.set(False)                             # off
ac.close()
```

## Known limits

- Tested on one AC model (MPPA26C) and one board type.
- If the sensor stops working the screen shows `ERR SENS`, but the AC stays in its last state. There is no fail-safe.
- With a 1 °C gap between ON and OFF and a sensor that reads whole degrees, the AC can cycle as often as the 2 minute 30 second limit allows.
- The token and key sit in plain text on the board's flash.

## What's changed

The project so far, newest first. Each release is on the [Releases page](https://github.com/setownley/midea-esp32-thermostat/releases).

**Since v1.2.0 (on the main page, not yet in a release)**
- **Control from the PC:** `acctl.py` sets the temperature, switches the controller off and on, reads the board's log, and replaces files, all over Wi-Fi with a password.
- **Rescue mode:** if a new `thermostat.py` will not start or crashes, the board stays reachable so a fixed file can be sent without a USB cable.
- **File layout changed:** the thermostat moved from `main.py` to `thermostat.py`, and `main.py` is now a small start-up file. If you are upgrading, copy **all** the files in the B5 copy command, not just `main.py`.

**v1.2.0 (10 December 2026)**
- Optional external push switch between 3V3 and GPIO0, with no resistor. It does the same as BOOT.
- Hold time to switch the controller off or on is 1.5 seconds.
- Setup guide revised: the display driver install step was missing, and the sensor and its pin are now named.

**v1.1.0 (9 December 2026)**
- Hold the button to switch the controller off (full-screen `OFF`, AC switched off) and on again.
- Button on/off commands act at once, with no minimum-time wait.
- The ON temperature is chosen full screen: the first press shows the current value, further presses step it.
- Degree sign on every temperature, and a Fahrenheit display setting.
- The board finds the AC again by its device ID if the router gives it a new address.
- Minimum on and off time changed from 3 minutes to 2 minutes 30 seconds.

**v1.0.0 (6 December 2026)**
- First public version: the Midea V3 protocol in one MicroPython file, tested against msmart-ng, and a standalone thermostat with a status page.

**Elsewhere:** Hackaday wrote the project up in [Taming An Aircon, Without Touching It](https://hackaday.com/2026/12/09/taming-an-aircon-without-touching-it/). Several readers there pointed out that the DHT11 is the weak part, which leads to the next section.

## Upgrades and help wanted

If you would like to improve a part of this, please do. I am happy to help you get it working and to put it into the repo. Open an [issue](https://github.com/setownley/midea-esp32-thermostat/issues) to talk it over, or send a pull request.

**A better temperature sensor** is the upgrade I would most like to see. The DHT11 reads whole degrees only. On my board it read about 1 to 2 °C above the AC's own sensor and moved 2 °C within a couple of minutes, which is what makes the AC cycle. Two candidates, neither tested here yet:

| Sensor | Why | Wiring idea |
|---|---|---|
| Sensirion SHT40 / SHT41 / SHT45 | Much more accurate, reads temperature and humidity in fine steps | I²C. It could share the OLED's bus (SDA=GPIO5, SCL=GPIO6), since the two use different addresses |
| DS18B20 | Cheap, accurate, fine on a long cable. Temperature only | One wire to a spare GPIO such as GPIO3, with a 4.7 kΩ pull-up resistor |

**Where the change goes:** the sensor is created on one line near the top of `thermostat.py` (`sensor = dht.DHT11(Pin(3))`) and read in one short function, `read_sensor()`. Everything else uses the two values it sets, `t` and `h`. A new sensor only has to fill in those two. With a finer sensor, the ON/OFF gap could also become smaller than 1 °C.

**Other ideas that would be welcome:**
- Reports from other Midea models, working or not. It has only been tested on the MPPA26C.
- Other ESP32 boards and other displays.
- A correction setting for a sensor that reads high or low.
- A fail-safe that switches the AC off if the sensor stops working.
- Heat, Dry and Fan modes. The thermostat only uses Cool today.

**If you send a change,** say what you tested it on, and run `test_golden.py` if you touched `midea_lan.py`. Never include your own `ac_secrets.py`, token or key.

## Credits and licence

- The protocol code in `midea_lan.py` is a port of [msmart-ng](https://github.com/mill1000/midea-msmart) by Tucker Kern and earlier contributors. This project would not exist without it. Their copyright notice is in [NOTICE.md](NOTICE.md).
- Token and key retrieval uses [midea-lan](https://github.com/wuwentao/midea-lan) by wuwentao.
- The antenna mod is from [Elektor](https://www.elektormagazine.com/articles/boosting-wifi-range-of-the-esp32c3-supermini-antenna-mod).

Licensed under the [MIT licence](LICENSE). Not affiliated with or endorsed by Midea. The protocol is undocumented and may change with a firmware update; use at your own risk.
