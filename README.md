# Setup guide: from zero to a running ESP32-C3 AC controller

## What it's for

**The problem.** On our Midea portable AC (MPPA26C), in Cool mode, reaching the set temperature stops the compressor but **not the fan**. The fan keeps circulating air until the room warms past the unit's restart point, and then the compressor starts again. The unit has no setting to make the fan stop as well. Using the iSense ("Follow Me") remote doesn't change this: it only changes *where* the temperature is measured, not what the unit does when it gets there.

**What this does.** A small ESP32-C3 board with its own temperature sensor sits where you are and acts as the thermostat:

- **Room at or above ON:** it switches the AC **on** in Cool.
- **Room at or below OFF:** it switches the AC **fully off**, compressor **and** fan.
- **Choose ON** with the board's BOOT button: 20–28 °C. OFF is always ON − 1. The choice is saved and kept after power cuts.
- **SET** (the target sent to the AC) is kept below OFF, so the AC's own thermostat never stops the compressor first and leaves the fan running.
- **Minimum 3-minute on and off times** protect the compressor.
- **A small screen** shows the room temperature, what the controller is doing, your settings, and the AC's state.
- **No cloud:** it talks to the AC directly over your home Wi-Fi. Midea's cloud is only needed once, during setup, to get the AC's token and key.

**Why you might use it:**
- you want the AC fully off, not fan-only, once the room is cool enough
- you want it to react to the temperature where you are, not at the unit
- you want a physical controller with a screen, with no phone, app or cloud in the loop

---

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
| **Your PC** | Regular Python 3 (python.org) | msmart-ng, midealan, mpremote, esptool, `get_keys.py` | Part A1 |
| **The ESP32-C3** | **MicroPython** | `main.py`, `midea_lan.py`, `ssd1306.py`, `ac_secrets.py`, `wifi_test.py` | Part B2 (flashed onto the board) |

The ESP32 files are copied onto the board with `mpremote` and run there, not on the PC. `wifi_test.py` is MicroPython too: `mpremote ... run wifi_test.py` sends it to the board and runs it there.

---

## What you need

- A Midea AC with Wi-Fi that works with the **SmartHome** (MSmartHome) app.
- A 2.4 GHz Wi-Fi network. **The ESP32-C3 cannot use 5 GHz.**
- An ESP32-C3 board with a built-in 0.42" 72x40 OLED (on I²C SDA=GPIO5 / SCL=GPIO6), as used by `main.py`, and a USB **data** cable. Charge-only cables don't work.

  ![Our board: ESP32-C3 with 0.42" OLED running the controller, DHT11 sensor on a mini breadboard, and a wire antenna added](docs/board.jpg)

  *The board we used. The wire loop at the top is an antenna added across the ceramic chip antenna, following [Elektor's ESP32-C3 SuperMini antenna mod](https://www.elektormagazine.com/articles/boosting-wifi-range-of-the-esp32c3-supermini-antenna-mod). Optional, but it helps if your Wi-Fi signal is weak (see B3).*
- The temperature sensor wired as set in `main.py`.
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
3. Set a **DHCP reservation** (Address Reservation) for it, so the IP never changes.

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
  - Or do the antenna mod: solder 31 mm of stiff wire across the ceramic chip antenna, as in the photo above. See [Elektor's write-up](https://www.elektormagazine.com/articles/boosting-wifi-range-of-the-esp32c3-supermini-antenna-mod).
  - **Don't add `wlan.config(txpower=...)`.** It made things worse in testing.
- **`STAT_NO_AP_FOUND`:** wrong SSID, or you used the 5 GHz network's name. Many routers use different names for the two bands (e.g. `..._CDE4` for 2.4 GHz and `..._CDE5` for 5 GHz).

### B4. Fill in `ac_secrets.py`

Enter the values from Part A and your Wi-Fi details (see the comments in the file):
- Wi-Fi SSID (2.4 GHz) and password
- AC IP
- device ID
- token and key

> **Never commit `ac_secrets.py` to GitHub.** Keep it in `.gitignore`. Commit an `ac_secrets.example.py` with placeholders instead.

### B5. Deploy

```powershell
mpremote connect <PORT> cp ssd1306.py :ssd1306.py + cp midea_lan.py :midea_lan.py + cp ac_secrets.py :ac_secrets.py + cp main.py :main.py + reset
```

The board runs `main.py` on every power-up.

### B6. Check it's working

1. **Screen:** you should see `WiFi...`, then `WiFi OK` and the IP, then the status screen.
2. **Note the ESP32's IP** (shown on screen, or via `mpremote connect <PORT> repl` then Ctrl+D). Reserve it in your router like the AC.
3. **Stop anything else talking to the AC** (msmart-ng, scripts, Home Assistant). The AC usually accepts only one local connection at a time.
4. **If the unit has a "Follow Me" / iSense remote:** turn the AC off with the controller, then watch it for 10 minutes. If it switches back on by itself, disable iSense on the remote.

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
| Screen shows sensor errors | Sensor on a different GPIO than the code expects | Match the wiring to `main.py` |
| AC switches itself back on | iSense/Follow Me remote overriding | Disable iSense on the remote |
