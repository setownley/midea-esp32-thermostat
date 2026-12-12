# Rescue mode: runs when thermostat.py could not start or crashed.
#
# It joins Wi-Fi and serves the same file commands as normal running, so a
# broken thermostat.py can be replaced over the network (acctl.py put ... then
# restart). The AC is not controlled while the board is in rescue mode.
# With nobody talking to it, the board restarts itself every 10 minutes, so a
# one-off crash recovers on its own.

import time, sys, io, machine, network
import ctl

RESTART_MS = 600000


def _screen(lines):
    try:
        from machine import Pin, I2C
        import ssd1306
        oled = ssd1306.SSD1306_I2C(128, 64, I2C(0, scl=Pin(6), sda=Pin(5), freq=400000))
        oled.fill(0)
        for i, line in enumerate(lines[:5]):
            oled.text(line[:9], 28, 24 + i * 8)
        oled.show()
    except Exception:
        pass


def run(exc):
    buf = io.StringIO()
    sys.print_exception(exc, buf)
    err = buf.getvalue()
    ctl.log("RESCUE MODE. The thermostat stopped with:")
    for line in err.strip().split("\n"):
        ctl.log(line)
    _screen(["RESCUE", "", "see", "acctl", "status"])

    try:
        from ac_secrets import WIFI_SSID, WIFI_PASSWORD
        try:
            from ac_secrets import CTL_PASSWORD
        except ImportError:
            CTL_PASSWORD = ""
    except Exception as e:            # ac_secrets.py itself is broken: only USB can fix that
        ctl.log("ac_secrets.py unusable:", repr(e))
        raise

    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    if not wlan.isconnected():
        wlan.connect(WIFI_SSID, WIFI_PASSWORD)
        while not wlan.isconnected():
            time.sleep(0.5)
    ip = wlan.ifconfig()[0]
    ctl.log("rescue IP:", ip)
    _screen(["RESCUE", ip[-9:], "", "", ""])

    def status():
        return {"ok": False, "rescue": True, "error": err, "status": "RESCUE"}

    # thermostat.py may have left its own server on port 80; a soft retry is enough
    srv = None
    for _ in range(20):
        try:
            srv = ctl.Server(CTL_PASSWORD, status)
            break
        except OSError:
            time.sleep(0.5)
    if srv is None:
        machine.reset()
    while True:
        srv.poll()
        if srv.restart:
            time.sleep(1)
            machine.reset()
        if time.ticks_diff(time.ticks_ms(), srv.touched) > RESTART_MS:
            ctl.log("rescue: restarting to try the thermostat again")
            machine.reset()
