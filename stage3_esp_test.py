# Stage 3: midea_lan.py on the ESP32 against the real AC.
# mpremote connect COM71 run stage3_esp_test.py
# Sequence: query, OFF, query, wait 3 min 5 s, ON (Cool 22), query. Ends with the AC on.
import network, time, gc
import midea_lan as ml
from ac_secrets import WIFI_SSID, WIFI_PASSWORD, AC_IP, AC_ID, TOKEN, KEY


def mem(tag):
    gc.collect()
    print("  mem_free %-14s %d" % (tag, gc.mem_free()))


def show(tag, st):
    print("%-8s power=%s mode=%s set=%s indoor=%s fan=%s err=%s" % (
        tag, st["power"], st["mode"], st["temp"], st["indoor"], st["fan"], st["error"]))


mem("after import")
wlan = network.WLAN(network.STA_IF)
wlan.active(True)
t0 = time.ticks_ms()
if not wlan.isconnected():
    wlan.disconnect()
    time.sleep(1)
    wlan.connect(WIFI_SSID, WIFI_PASSWORD)
    last = None
    while not wlan.isconnected():
        s = wlan.status()
        if s != last:
            print("  wifi status", s)
            last = s
        time.sleep(0.5)
print("WiFi", wlan.ifconfig()[0], "rssi", wlan.status("rssi"), "in %d ms" % time.ticks_diff(time.ticks_ms(), t0))

ac = ml.MideaAC(AC_IP, AC_ID, TOKEN, KEY)


def step(name, fn):
    t = time.ticks_ms()
    try:
        st = fn()
    except Exception as e:
        print("%-8s FAILED %r" % (name, e))
        raise
    show(name, st)
    print("  took %d ms" % time.ticks_diff(time.ticks_ms(), t))
    mem(name)
    return st


t = time.ticks_ms()
ac.authenticate()
print("auth OK in %d ms" % time.ticks_diff(time.ticks_ms(), t))
mem("auth")
step("query", ac.query)
st = step("OFF", lambda: ac.set(False))
st = step("query", ac.query)
assert st["power"] is False, "AC did not turn off"
ac.close()
print("waiting 185 s (minimum off time), socket closed...")
time.sleep(185)
st = step("ON", lambda: ac.set(True, ml.MODE_COOL, 22))      # reconnects + re-authenticates
st = step("query", ac.query)
assert st["power"] is True and st["mode"] == 2 and st["temp"] == 22, "AC did not turn on"
ac.close()
print("STAGE 3 OK")
