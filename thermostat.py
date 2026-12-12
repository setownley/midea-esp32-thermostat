# ESP32-C3 0.42" OLED board: standalone thermostat for the Midea AC.
# Started by main.py; if this file fails, rescue.py takes over.
#
# - Reads the DHT11, decides AC on/off, and switches the AC itself over the
#   local network (midea_lan.py). No PC needed.
# - ON temperature is stored in flash (settings.json). OFF = ON - 1.
#   First boot ever: ON = 26.  AC setpoint SET = OFF - 3 (never below 16).
# - BOOT button: the first press shows the ON temperature full screen; each
#   further press steps it through 20..28 (wraps). Stop pressing for 2 s and
#   the selection is saved to flash and used.
# - Hold BOOT for 1.5 s: controller off / on (saved to flash).
# - An external push-to-make switch between 3V3 and GPIO0 does the same as BOOT.
#   Going off: the AC is switched off once, then left alone; the screen shows a
#   full-screen OFF for as long as the controller is off.
#   Going on: full-screen ON for 4 s, then normal thermostat control.
# - The AC is switched no sooner than 2 min 30 s after its last on/off change
#   (and not in the first 2 min 30 s after this board boots). A button
#   on/off command is acted on at once, with no wait.
# - UNITS below: "C" or "F" for the screen. Everything else stays in deg C.
#
# Screen (72x40 visible, 9 chars x 5 rows). If no OLED answers at boot the
# firmware runs without one; the same rows are on the HTTP page.
#   NOW 25°C   current reading
#   <status>   ERR SENS  no good sensor reading for 10 s
#              ERR AC    can't reach / authenticate / command the AC
#              WAIT 2:15 a change is held by the 2.5-min min on/off time
#              CALL YES  switching the AC on (sending or retrying)
#              CALL NO   switching the AC off (sending or retrying)
#              DONE      AC confirmed in the wanted state
#   ON 26°C / SET 22°C
#   OFF -74dB  AC state as the AC itself reports it (ON / OFF / ?), then this
#              board's Wi-Fi signal in dBm, refreshed every 5 s (-- = no Wi-Fi)
#
# Network: GET / is the read-only status below. With CTL_PASSWORD set in
# ac_secrets.py, acctl.py on the PC can also set the temperature, switch the
# controller, read the log and replace files (see ctl.py).
#   GET /
#   -> {"ok":true,"t":25,"h":57,"on":26,"off":25,"sp":22,"want":false,
#       "ac":false,"status":"DONE","fails":0,"err":"",
#       "rssi":-74,"ac_ip":"<where the AC was last found>","run":true,
#       "screen":[...the rows as drawn...]}

import network, socket, time, json, dht, machine, gc, framebuf
from machine import Pin, I2C
import ssd1306
import midea_lan as ml
import ctl
from ctl import log
from ac_secrets import WIFI_SSID, WIFI_PASSWORD, AC_IP, AC_ID, TOKEN, KEY
try:
    from ac_secrets import CTL_PASSWORD   # password for acctl.py; without it the
except ImportError:                       # network side is read-only
    CTL_PASSWORD = ""

UNITS = "C"                       # "C" or "F": what the screen shows. The sensor, the
                                  # AC and the status page always work in whole deg C.
CHOICES = [20, 21, 22, 23, 24, 25, 26, 27, 28]   # deg C (68..82 F)
DEFAULT_ON = 26
SET_BELOW_OFF = 3                 # AC setpoint = OFF - this ...
SET_MIN = 16                      # ... but never below this
MIN_ON_MS = 150000                # minimum run time before switching off
MIN_OFF_MS = 150000               # minimum off time before switching on
SELECT_TIMEOUT_MS = 2000
HOLD_MS = 1500                    # hold BOOT this long: controller off / on
ON_BANNER_MS = 4000               # full-screen ON shown this long after switching on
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
# Optional external switch: push-to-make between 3V3 and GPIO0, no resistor
# (the chip's internal pull-down is used). It does the same as BOOT.
EXT_PIN = 0
X0, Y0 = 28, 24
DEG = "°"                      # degree sign; not in the font, drawn as a small ring

sensor = dht.DHT11(Pin(3))
i2c = I2C(0, scl=Pin(6), sda=Pin(5), freq=400000)
try:
    oled = ssd1306.SSD1306_I2C(128, 64, i2c)
except OSError:
    oled = None                   # no display fitted: carry on, status is on the HTTP page
    log("No OLED found: running without a screen")
btn = Pin(9, Pin.IN, Pin.PULL_UP)
ext = Pin(EXT_PIN, Pin.IN, Pin.PULL_DOWN)   # external push-to-make switch to 3V3
ac = ml.MideaAC(AC_IP, AC_ID, TOKEN, KEY)


# ---- settings in flash ------------------------------------------------------
def save_on(v):
    d = {"on": v, "run": running}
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


def load_run():
    try:
        with open(SETTINGS_FILE) as f:
            return bool(json.load(f).get("run", True))
    except Exception:
        return True


running = load_run()             # False = controller switched off with a 1.5 s hold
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
off_pending = False               # controller just switched off: switch the AC off once
hold_start = None                 # ticks when the button was first seen held
hold_done = False                 # this hold has already toggled
ignore_until = None               # drop presses (release bounce) until this tick
banner_until = None               # full-screen ON until this tick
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
ext.irq(trigger=Pin.IRQ_RISING, handler=on_press)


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
        log("AC search failed:", repr(e))
        return
    if ip is None:
        log("AC search: no answer")
    elif ip == ac.addr[0]:
        log("AC search: still at", ip)
    else:
        log("AC search: moved to", ip)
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
    need_cmd = ac_wrong() and (off_pending or hold_left(now) == 0)   # controller OFF does not wait
    if not need_cmd and ac_state is not None and time.ticks_diff(now, ac_last_ok) < AC_POLL_MS:
        return
    try:
        ac_seen(ac.query(), time.ticks_ms())
        if ac_wrong() and (off_pending or hold_left(time.ticks_ms()) == 0):
            calling = True
            redraw()
            log("AC ->", "ON, Cool, %d" % ac_setpoint() if want else "OFF")
            ac.set(want, ml.MODE_COOL, ac_setpoint(), beep=False)
            time.sleep(1)
            ac_seen(ac.query(), time.ticks_ms())      # confirm
            if ac_wrong():
                raise ml.MideaError("AC did not obey")
            log("AC confirmed:", "ON" if ac_state["power"] else "OFF")
        ac_fails = 0
        ac_err = ""
        ac_next = time.ticks_ms()
    except Exception as e:        # MideaError, OSError, anything: never kill the loop
        ac_fails += 1
        ac_err = repr(e)
        delay = min(AC_RETRY_MAX_MS, AC_RETRY_MS << min(ac_fails - 1, 6))
        ac_next = time.ticks_add(time.ticks_ms(), delay)
        log("AC error %d: %s (retry in %d s)" % (ac_fails, ac_err, delay // 1000))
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
            line = line[:9]
            y = Y0 + i * 8
            oled.text(line.replace(DEG, " "), X0, y)
            k = line.find(DEG)
            if k >= 0:                        # 4x4 ring at the top of the character cell
                x = X0 + k * 8
                oled.hline(x + 2, y, 2, 1)
                oled.hline(x + 2, y + 3, 2, 1)
                oled.vline(x + 1, y + 1, 2, 1)
                oled.vline(x + 4, y + 1, 2, 1)
        oled.show()
    except OSError:
        pass                      # display fault must not stop the thermostat


def status_line():
    now = time.ticks_ms()
    if last_good_read is None or time.ticks_diff(now, last_good_read) > SENSOR_ERR_MS:
        return "ERR SENS"
    if ac_fails >= AC_ERR_FAILS:
        return "ERR AC"
    if not running:
        return "OFF"              # controller off
    if want is None or ac_state is None:
        return "--"
    if not ac_wrong():
        return "DONE"
    if not calling:
        s = hold_left(now) // 1000
        if s > 0:
            return "WAIT %d:%02d" % (s // 60, s % 60)
    return "CALL YES" if want else "CALL NO"


def shown(c):
    # A deg C value as the number the screen shows
    return c if UNITS == "C" else round(c * 9 / 5 + 32)


def show_big(text):
    # One word filling the visible 72x40 window (8x8 font scaled up: x4 for
    # two characters, x3 for three)
    global last_lines
    if last_lines == [text]:
        return
    last_lines = [text]
    if oled is None:
        return
    try:
        deg = text.endswith(DEG)              # ring goes in the 8 px right of the digits
        if deg:
            text = text[:-1]
        n = len(text)
        sc = min((64 if deg else 72) // (n * 8), 5)
        fb = framebuf.FrameBuffer(bytearray(n * 8), n * 8, 8, framebuf.MONO_VLSB)
        fb.text(text, 0, 0)
        x0 = X0 + ((64 if deg else 72) - n * 8 * sc) // 2
        y0 = Y0 + (40 - 8 * sc) // 2
        oled.fill(0)
        for y in range(8):
            for x in range(n * 8):
                if fb.pixel(x, y):
                    oled.fill_rect(x0 + x * sc, y0 + y * sc, sc, sc, 1)
        if deg:
            xr = x0 + n * 8 * sc
            oled.fill_rect(xr, y0, 7, 7, 1)
            oled.fill_rect(xr + 2, y0 + 2, 3, 3, 0)
        oled.show()
    except OSError:
        pass


def redraw():
    global banner_until
    if not running:
        show_big("OFF")
        return
    if banner_until is not None:
        if time.ticks_diff(time.ticks_ms(), banner_until) < 0:
            show_big("ON")
            return
        banner_until = None
    if selecting:
        show_big("%d%s" % (shown(CHOICES[sel_idx]), DEG))     # the ON temperature being chosen
        return
    show([
        "NOW " + ("--" if t is None else "%d%s%s" % (shown(t), DEG, UNITS)),
        status_line(),
        "ON %d%s%s" % (shown(on_at), DEG, UNITS),
        "SET %d%s%s" % (shown(ac_setpoint()), DEG, UNITS),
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


def set_running(flag):
    # Controller on / off: from a button hold or from the network
    global running, selecting, off_pending, banner_until, want, ac_changed
    if flag == running:
        return
    running = flag
    selecting = False                 # not a temperature step
    off_pending = not running         # going off: switch the AC off once
    banner_until = time.ticks_add(time.ticks_ms(), ON_BANNER_MS) if running else None
    want = None
    ac_changed = None                 # an on/off command is acted on with no wait
    save_on(on_at)
    log("Controller", "ON" if running else "OFF")


def handle_button():
    global presses, selecting, sel_idx, sel_last, on_at
    global hold_start, hold_done, ignore_until
    now = time.ticks_ms()
    if btn.value() == 0 or ext.value() == 1:  # either switch held down
        if hold_start is None:
            hold_start = now
        elif not hold_done and time.ticks_diff(now, hold_start) >= HOLD_MS:
            hold_done = True
            set_running(not running)
        return                                # count presses only after release
    if hold_start is not None:
        if hold_done or time.ticks_diff(now, hold_start) >= 1000:
            presses = 0                       # a long hold is not a step
            ignore_until = time.ticks_add(now, 400)
        hold_start = None
        hold_done = False
    if ignore_until is not None:
        if time.ticks_diff(now, ignore_until) < 0:
            presses = 0
        else:
            ignore_until = None
    if not running:
        presses = 0                           # short presses do nothing while off
    irq_state = machine.disable_irq()
    n = presses
    presses = 0
    machine.enable_irq(irq_state)
    if n:
        if not selecting:
            selecting = True
            sel_idx = CHOICES.index(on_at)
            n -= 1                            # the first press only shows the current value
        sel_idx = (sel_idx + n) % len(CHOICES)
        sel_last = now
    elif selecting and time.ticks_diff(now, sel_last) > SELECT_TIMEOUT_MS:
        selecting = False
        if CHOICES[sel_idx] != on_at:
            on_at = CHOICES[sel_idx]
            save_on(on_at)
            log("Saved ON =", on_at, "OFF =", on_at - 1, "SET =", ac_setpoint())


def decide():
    # On at >= ON, off at <= OFF, no change in between
    global want, off_pending
    if not running:
        # Controller off: switch the AC off once after the toggle, then never
        # command it (the AC's own remote still works). After a reboot with the
        # controller off the AC is not touched at all.
        if off_pending and ac_state is not None and not ac_state["power"]:
            off_pending = False
        want = False if off_pending else None
        return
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
log("IP:", ip)
show(["WiFi OK", ip[-9:], "", "", ""])
time.sleep(2)

# ---- network control (see ctl.py and acctl.py) ---------------------------------
def net_status():
    return {"ok": t is not None, "t": t, "h": h,
            "on": on_at, "off": on_at - 1, "sp": ac_setpoint(),
            "want": want,
            "ac": None if ac_state is None else ac_state["power"],
            "status": status_line(), "fails": ac_fails, "err": ac_err,
            "rssi": rssi, "ac_ip": ac.addr[0], "run": running, "screen": last_lines}


def net_set(v):
    global on_at, selecting
    if v not in CHOICES:
        raise ValueError("ON must be %d to %d (deg C)" % (CHOICES[0], CHOICES[-1]))
    selecting = False
    if v != on_at:
        on_at = v
        save_on(on_at)
        log("Saved ON =", on_at, "OFF =", on_at - 1, "SET =", ac_setpoint(), "(network)")
    return net_status()


def net_power(flag):
    set_running(flag)
    return net_status()


def net_press(n):
    global presses
    irq_state = machine.disable_irq()
    presses += n
    machine.enable_irq(irq_state)
    return {"ok": True, "presses": n}


def net_hold():
    set_running(not running)
    return net_status()


# ---- main loop --------------------------------------------------------------
srv = ctl.Server(CTL_PASSWORD, net_status,
                 {"set": net_set, "power": net_power, "press": net_press, "hold": net_hold})

while True:
    read_sensor()
    read_rssi()
    handle_button()
    decide()
    redraw()
    ac_task()
    redraw()
    srv.poll()
    if srv.restart:
        log("restart requested over the network")
        time.sleep(1)
        machine.reset()
