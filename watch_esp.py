"""Watch the ESP32 thermostat and cross-check the AC with msmart-ng.

py watch_esp.py            print one line now (ESP32 status + msmart-ng query)
py watch_esp.py 90         log every change for up to 90 minutes; stops early once it has
                           seen the ESP32 switch the AC both OFF and ON
"""
import datetime
import json
import re
import subprocess
import sys
import time
import urllib.request

from ac_secrets import AC_IP, AC_ID, TOKEN, KEY

ESP_URL = "http://10.0.0.214/"      # the thermostat board


def esp():
    try:
        with urllib.request.urlopen(ESP_URL, timeout=8) as r:
            return json.loads(r.read())
    except Exception:
        return None


def msmart():
    r = subprocess.run(["msmart-ng", "query", AC_IP, "--id", str(AC_ID), "--token", TOKEN, "--key", KEY],
                       capture_output=True, text=True, timeout=60)
    out = r.stdout + r.stderr
    g = lambda p: (re.search(p, out) or [None, "?"])[1]
    return "power=%s mode=%s set=%s indoor=%s" % (g(r"'power': (\w+)"), g(r"OperationalMode\.(\w+)"),
                                                  g(r"'target_temperature': ([\d.]+)"), g(r"'indoor_temperature': ([\d.]+)"))


def log(msg):
    print("%s  %s" % (datetime.datetime.now().strftime("%H:%M:%S"), msg), flush=True)


def fmt(e):
    return "ESP32: t=%s on=%s off=%s set=%s want=%s ac=%s status=%s fails=%s %s" % (
        e["t"], e["on"], e["off"], e["sp"], e["want"], e["ac"], e["status"], e["fails"], e["err"])


minutes = float(sys.argv[1]) if len(sys.argv) > 1 else 0
e = esp()
log(fmt(e) if e else "ESP32: no HTTP answer")
log("msmart-ng: " + msmart())
end = time.time() + minutes * 60
last, seen = e, set()
key = lambda x: x and (x["t"], x["want"], x["ac"], x["status"].split()[0], x["fails"], x["on"])
while time.time() < end and seen != {True, False}:
    time.sleep(15)
    e = esp()
    if e is None:
        if last is not None:
            log("ESP32: no HTTP answer")
        last = None
        continue
    if key(e) != key(last):
        log(fmt(e))
        if last and e["ac"] is not None and last["ac"] is not None and e["ac"] != last["ac"]:
            seen.add(e["ac"])
            time.sleep(20)                       # keep clear of the ESP32's own session
            log("   AC switched %s by the ESP32 -> msmart-ng: %s" % ("ON" if e["ac"] else "OFF", msmart()))
    last = e
if minutes:
    log("finished: saw OFF=%s ON=%s" % (False in seen, True in seen))
