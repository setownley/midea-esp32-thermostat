# ESP32-C3 0.42" OLED board: standalone thermostat for the Midea AC.
#
# - Reads the DHT11, decides AC on/off, and switches the AC itself over the
#   local network (midea_lan.py). No PC needed.
# - ON temperature is stored in flash (settings.json). OFF = ON - 1.
#   First boot ever: ON = 26.  AC setpoint SET = OFF - 3 (never below 16).
# - BOOT button: each press steps ON through 20..28 (wraps). Stop pressing for
#   2 s and the selection is saved to flash and used.
# - The AC is switched no sooner than 3 min after its last on/off change
#   (and not in the first 3 min after this board boots).
#
# Screen (72x40 visible, 9 chars x 5 rows). If no OLED answers at boot the
# firmware runs without one; the same rows are on the HTTP page.
#   NOW 25C    current reading
#   <status>   ERR SENS  no good sensor reading for 10 s
#              ERR AC    can't reach / authenticate / command the AC
#              WAIT 2:15 a change is held by the 3-min min on/off time
#              CALL YES  switching the AC on (sending or retrying)
#              CALL NO   switching the AC off (sending or retrying)
#              DONE      AC confirmed in the wanted state
#   ON 26 / SET 22
#   OFF -74dB  AC state as the AC itself reports it (ON / OFF / ?), then this
#              board's Wi-Fi signal in dBm, refreshed every 5 s (-- = no Wi-Fi)
#
# HTTP (read-only, for debugging):  GET /
#   -> {"ok":true,"t":25,"h":57,"on":26,"off":25,"sp":22,"want":false,
#       "ac":false,"status":"DONE","fails":0,"err":"",
#       "rssi":-74,"ac_ip":"<where the AC was last found>","screen":[...5 rows...]}

import network, socket, time, json, dht, machine, gc
from machine import Pin, I2C
import ssd1306
import midea_lan as ml
from ac_secrets import WIFI_SSID, WIFI_PASSWORD, AC_IP, AC_ID, TOKEN, KEY

CHOICES = [20, 21, 22, 23, 24, 25, 26, 27, 28]
DEFAULT_ON = 26
SET_BELOW_OFF = 3                 # AC setpoint = OFF - this ...
SET_MIN = 16                      # ... but never below this
MIN_ON_MS = 180000                # minimum run time before switching off
MIN_OFF_MS = 180000               # minimum off time before switching on
SELECT_TIMEOUT_MS = 2000
SETTINGS_FILE = "settings.json"
SENSOR_ERR_MS = 10000
AC_POLL_MS = 60000                # how often to read the AC's state
AC_RETRY_MS = 10000               # first retry delay after a failure; doubles each time
AC_RETRY_MAX_MS = 300000
RSSI_MS = 5000                    # how often to refresh the Wi-Fi signal reading
AC_ERR_FAILS = 3                  # consecutive failures before the screen says ERR AC

# Board specifics: OLED on I2C(0) SCL=GPIO6 SDA=GPIO5, driven as 128x64,
# visible 72x40 window starts at (28, 24). BOOT button = GPIO9 (low = pressed).
# DHT11 data = GPIO3.
X0, Y0 = 28, 24

sensor = dht.DHT11(Pin(3))
i2c = I2C(0, scl=Pin(6), sda=Pin(5), freq=400000)
try:
    oled = ssd1306.SSD1306_I2C(128, 64, i2c)
except OSError:
    oled = None                   # no display fitted: carry on, status is on the HTTP page
    print("No OLED found: running without a screen")
btn = Pin(9, Pin.IN, Pin.PULL_UP)
ac = ml.MideaAC(AC_IP, AC_ID, TOKEN, KEY)


# ---- settings in flash ------------------------------------------------------
def save_on(v):
    d = {"on": v}
    if found_ip:
        d["ac_ip"] = found_ip     # the AC's address, if a search found it elsewhere
    with open(SETTINGS_FILE, "w") as f:
        json.dump(d, f)


def load_ac_ip():
    try:
        with open(SETTINGS_FILE) as f:
            return json.load(f).get("ac_ip")
    except Exception:
        return None


def load_on():
    try:
        with open(SETTINGS_FILE) as f:
            v = int(json.load(f)["on"])
        if v in CHOICES:
            return v
    except Exception:
        pass
    save_on(DEFAULT_ON)           # first boot (or bad file): store the default
    return DEFAULT_ON


found_ip = load_ac_ip()          # address found by an earlier search (None = use ac_secrets)
if found_ip:
    ac.addr = (found_ip, ac.addr[1])
on_at = load_on()

# ---- state ------------------------------------------------------------------
t = h = None
last_read = 0
last_good_read = None             # ticks of last successful sensor read
want = None                       # True = AC should be on, False = off, None = undecided
ac_state = None                   # last state dict reported by the AC (None = never read)
ac_changed = time.ticks_ms()      # ticks of the AC's last on/off change; None = long ago
ac_last_ok = 0                    # ticks of the last successful AC read
ac_next = time.ticks_ms()         # no AC traffic before this
ac_fails = 0                      # consecutive failures
ac_err = ""                       # last failure text (for the HTTP page)
calling = False                   # a command is being sent right now
rssi = None                       # this board's Wi-Fi signal, dBm (None = not connected)
rssi_read = None                  # ticks of the last signal reading
selecting = False
sel_idx = 0
sel_last = 0
presses = 0
last_irq = 0
last_lines = None


def on_press(p):
    global presses, last_irq
    now = time.ticks_ms()
    if time.ticks_diff(now, last_irq) > 200:   # debounce
        presses += 1
    last_irq = now


btn.irq(trigger=Pin.IRQ_FALLING, handler=on_press)


# ---- AC helpers -------------------------------------------------------------
def ac_setpoint():
    return max(SET_MIN, on_at - 1 - SET_BELOW_OFF)


def ac_wrong():
    # True if the AC's reported state is not what we want
    if want is None or ac_state is None:
        return False
    if ac_state["power"] != want:
        return True
    return want and (ac_state["mode"] != ml.MODE_COOL or ac_state["temp"] != ac_setpoint())


def hold_left(now):
    # ms until an on/off switch is allowed (0 = allowed now)
    global ac_changed
    if ac_changed is None:
        return 0
    age = time.ticks_diff(now, ac_changed)
    if age >= max(MIN_ON_MS, MIN_OFF_MS):
        ac_changed = None         # long ago; forget it (ticks wrap after ~12 days)
        return 0
    if want is None or ac_state is None or ac_state["power"] == want:
        return 0
    return max(0, (MIN_ON_MS if ac_state["power"] else MIN_OFF_MS) - age)


def ac_seen(st, now):
    # Record a state the AC reported
    global ac_state, ac_changed, ac_last_ok
    if ac_state is not None and ac_state["power"] != st["power"]:
        ac_changed = now
    ac_state = st
    ac_last_ok = now


def ac_search():
    # The AC is not answering: ask the network where it is. Its address changes
    # if the router hands it a new one. Blocks up to 3 s.
    global found_ip, ac_next
    try:
        ip = ml.find(AC_ID)
    except Exception as e:
        print("AC search failed:", repr(e))
        return
    if ip is None:
        print("AC search: no answer")
    elif ip == ac.addr[0]:
        print("AC search: still at", ip)
    else:
        print("AC search: moved to", ip)
        ac.addr = (ip, ac.addr[1])
        found_ip = ip
        save_on(on_at)
        ac_next = time.ticks_ms()             # try the new address straight away


def ac_task():
    # Talk to the AC when needed: periodic state read, or a command. Blocks ~3-5 s.
    global ac_next, ac_fails, ac_err, calling
    now = time.ticks_ms()
    if selecting or time.ticks_diff(now, ac_next) < 0:
        return
    need_cmd = ac_wrong() and hold_left(now) == 0
    if not need_cmd and ac_state is not None and time.ticks_diff(now, ac_last_ok) < AC_POLL_MS:
        return
    try:
        ac_seen(ac.query(), time.ticks_ms())
        if ac_wrong() and hold_left(time.ticks_ms()) == 0:
            calling = True
            redraw()
            print("AC ->", "ON, Cool, %d" % ac_setpoint() if want else "OFF")
            ac.set(want, ml.MODE_COOL, ac_setpoint(), beep=False)
            time.sleep(1)
            ac_seen(ac.query(), time.ticks_ms())      # confirm
            if ac_wrong():
                raise ml.MideaError("AC did not obey")
            print("AC confirmed:", "ON" if ac_state["power"] else "OFF")
        ac_fails = 0
        ac_err = ""
        ac_next = time.ticks_ms()
    except Exception as e:        # MideaError, OSError, anything: never kill the loop
        ac_fails += 1
        ac_err = repr(e)
        delay = min(AC_RETRY_MAX_MS, AC_RETRY_MS << min(ac_fails - 1, 6))
        ac_next = time.ticks_add(time.ticks_ms(), delay)
        print("AC error %d: %s (retry in %d s)" % (ac_fails, ac_err, delay // 1000))
        if ac_fails >= AC_ERR_FAILS:
            ac.close()
            ac_search()
    finally:
        calling = False
        ac.close()                # one short session per exchange; frees the AC for other tools
        gc.collect()


# ---- screen -----------------------------------------------------------------
def show(lines):
    global last_lines
    if lines == last_lines:
        return
    last_lines = lines
    if oled is None:
        return
    try:
        oled.fill(0)
        for i, line in enumerate(lines[:5]):
            oled.text(line[:9], X0, Y0 + i * 8)
        oled.show()
    except OSError:
        pass                      # display fault must not stop the thermostat


def status_line():
    now = time.ticks_ms()
    if last_good_read is None or time.ticks_diff(now, last_good_read) > SENSOR_ERR_MS:
        return "ERR SENS"
    if ac_fails >= AC_ERR_FAILS:
        return "ERR AC"
    if want is None or ac_state is None:
        return "--"
    if not ac_wrong():
        return "DONE"
    if not calling:
        s = hold_left(now) // 1000
        if s > 0:
            return "WAIT %d:%02d" % (s // 60, s % 60)
    return "CALL YES" if want else "CALL NO"


def redraw():
    if selecting:
        c = CHOICES[sel_idx]
        show(["SELECT", "ON  %d" % c, "OFF %d" % (c - 1), "", "wait 2s"])
        return
    show([
        "NOW " + ("--" if t is None else "%dC" % t),
        status_line(),
        "ON %d" % on_at,
        "SET %d" % ac_setpoint(),
        bottom_line(),
    ])


def bottom_line():
    # AC state on the left, Wi-Fi signal right-aligned: "OFF -74dB", "ON  -74dB"
    a = "?" if ac_state is None else ("ON" if ac_state["power"] else "OFF")
    s = "--" if rssi is None else "%ddB" % rssi
    return a + " " * max(0, 9 - len(a) - len(s)) + s


# ---- sensor, button, decision -----------------------------------------------
def read_sensor():
    global t, h, last_read, last_good_read
    if t is not None and time.ticks_diff(time.ticks_ms(), last_read) < 2000:
        return
    try:
        sensor.measure()
        t, h = sensor.temperature(), sensor.humidity()
        last_good_read = time.ticks_ms()
    except OSError:
        pass
    last_read = time.ticks_ms()


def read_rssi():
    # A local read of a value the Wi-Fi driver already keeps; no radio traffic
    global rssi, rssi_read
    now = time.ticks_ms()
    if rssi_read is not None and time.ticks_diff(now, rssi_read) < RSSI_MS:
        return
    rssi_read = now
    try:
        rssi = wlan.status("rssi") if wlan.isconnected() else None
    except Exception:
        rssi = None


def handle_button():
    global presses, selecting, sel_idx, sel_last, on_at
    now = time.ticks_ms()
    irq_state = machine.disable_irq()
    n = presses
    presses = 0
    machine.enable_irq(irq_state)
    if n:
        if not selecting:
            selecting = True
            sel_idx = CHOICES.index(on_at)
        sel_idx = (sel_idx + n) % len(CHOICES)
        sel_last = now
    elif selecting and time.ticks_diff(now, sel_last) > SELECT_TIMEOUT_MS:
        selecting = False
        on_at = CHOICES[sel_idx]
        save_on(on_at)
        print("Saved ON =", on_at, "OFF =", on_at - 1, "SET =", ac_setpoint())


def decide():
    # On at >= ON, off at <= OFF, no change in between
    global want
    if t is None:
        return
    if t >= on_at:
        want = True
    elif t <= on_at - 1:
        want = False


# ---- Wi-Fi ------------------------------------------------------------------
show(["WiFi...", "", "", "", ""])
wlan = network.WLAN(network.STA_IF)
wlan.active(True)
if not wlan.isconnected():
    wlan.disconnect()
    time.sleep(1)
    wlan.connect(WIFI_SSID, WIFI_PASSWORD)
    while not wlan.isconnected():
        time.sleep(0.5)
ip = wlan.ifconfig()[0]
print("IP:", ip)
show(["WiFi OK", ip[-9:], "", "", ""])
time.sleep(2)

# ---- main loop --------------------------------------------------------------
srv = socket.socket()
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("0.0.0.0", 80))
srv.listen(2)
srv.settimeout(0.1)               # short, so the button stays responsive

while True:
    read_sensor()
    read_rssi()
    handle_button()
    decide()
    redraw()
    ac_task()
    redraw()
    try:
        conn, _ = srv.accept()
    except OSError:
        continue
    conn.settimeout(2)
    try:
        conn.recv(512)
        body = json.dumps({"ok": t is not None, "t": t, "h": h,
                           "on": on_at, "off": on_at - 1, "sp": ac_setpoint(),
                           "want": want,
                           "ac": None if ac_state is None else ac_state["power"],
                           "status": status_line(), "fails": ac_fails, "err": ac_err,
                           "rssi": rssi, "ac_ip": ac.addr[0], "screen": last_lines})
        conn.send(b"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n\r\n" + body.encode())
    except OSError:
        pass
    finally:
        conn.close()
