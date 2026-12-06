"""Stage 2: midea_lan.py against the real AC, from the PC.

py stage2_pc_test.py query     query with midea_lan, then with msmart-ng, compare
py stage2_pc_test.py on        AC on (Cool, 22, beep off), confirm with both
py stage2_pc_test.py off       AC off, confirm with both
py stage2_pc_test.py oldclock  query with a year-2000 timestamp (ESP32 has no clock)
"""
import ast
import re
import subprocess
import sys
import time

import midea_lan as ml
from ac_secrets import AC_IP, AC_ID, TOKEN, KEY

IP, DEV_ID = AC_IP, AC_ID
SHOW = ("power", "mode", "temp", "indoor", "fan", "swing", "eco", "turbo", "error")


def msmart_query():
    r = subprocess.run(["msmart-ng", "query", IP, "--id", str(DEV_ID), "--token", TOKEN, "--key", KEY],
                       capture_output=True, text=True, timeout=60)
    out = r.stdout + r.stderr
    g = lambda k: re.search(r"'%s': ([^,}]+)" % k, out)
    try:
        return {"power": ast.literal_eval(g("power").group(1)),
                "mode": int(re.search(r"'mode': <OperationalMode\.\w+: (\d+)>", out).group(1)),
                "temp": float(g("target_temperature").group(1)),
                "indoor": float(g("indoor_temperature").group(1))}
    except AttributeError:
        print("msmart-ng output not understood:\n" + out[-600:].replace(TOKEN, "<TOKEN>").replace(KEY, "<KEY>"))
        return None


def show(tag, st):
    print("%-10s %s" % (tag, {k: st[k] for k in SHOW if k in st}))


def both(ac):
    t0 = time.time()
    st = ac.query()
    show("midea_lan", st)
    ac.close()                       # the AC takes one local connection at a time
    time.sleep(2)
    ms = msmart_query()
    if ms is None:
        return False
    show("msmart-ng", ms)
    same = all(st[k] == ms[k] for k in ("power", "mode", "temp"))
    print("power/mode/setpoint match:", same, "| indoor: %s vs %s" % (st["indoor"], ms["indoor"]))
    return same


what = sys.argv[1] if len(sys.argv) > 1 else "query"
ac = ml.MideaAC(IP, DEV_ID, TOKEN, KEY)
t0 = time.time()
if what == "oldclock":
    ml.timestamp = lambda: bytes([0, 5, 0, 0, 1, 1, 0, 20])     # 2000-01-01 00:00:05
    show("midea_lan", ac.query())
    print("AC answered a packet stamped 2000-01-01: clock not needed")
    ac.close()
    sys.exit(0)
if what in ("on", "off"):
    ac.authenticate()
    print("authenticated in %.1fs" % (time.time() - t0))
    st = ac.set(what == "on", ml.MODE_COOL, 22, beep=False)
    show("set reply", st)
    time.sleep(3)
ok = both(ac)
want = {"on": True, "off": False}.get(what)
if want is not None:
    ok = ok and ac.state["power"] == want
print("RESULT:", "OK" if ok else "FAILED")
sys.exit(0 if ok else 1)
