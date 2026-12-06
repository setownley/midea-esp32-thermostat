"""
Thermostat for the Midea MPPA26C: turns the AC fully OFF (compressor + fan)
at OFF_AT and back ON in Cool at ON_AT, using the ESP32 sensor (falls back to the AC's own reading).

Run:  py ac_thermostat.py      (Ctrl+C to stop)
Needs: msmart-ng (already installed and working).
"""
import datetime
import json
import re
import subprocess
import time
import urllib.parse
import urllib.request

# ---- Settings -------------------------------------------------------------
SENSOR_URL = "http://10.0.0.214/"  # ESP32 sensor. Set to "" to use the AC's own reading.
from ac_secrets import AC_IP, TOKEN, KEY, AC_ID as _AC_ID  # private file, not in git
AC_ID = str(_AC_ID)

OFF_AT = 25.0       # AC fully off when room <= this (deg C)
ON_AT = 26.0        # AC on (Cool) when room >= this (deg C)
AC_SETPOINT = 22    # setpoint sent to the AC while on. Kept below OFF_AT so the
                    # AC's own thermostat doesn't stop the compressor first.
MIN_ON_S = 180      # minimum run time before switching off
MIN_OFF_S = 180     # minimum off time before switching on (compressor protection)
POLL_S = 30         # how often to read the sensor
MAX_SENSOR_FAILS = 5  # consecutive failed reads before fail-safe
# Fail-safe if the sensor stops answering: hand control back to the AC's own
# thermostat (on, Cool, setpoint = OFF_AT). Set to False to switch the AC off instead.
FAILSAFE_AC_THERMOSTAT = True
# ---------------------------------------------------------------------------


def log(msg: str) -> None:
    print(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}  {msg}", flush=True)


def ac_command(*args: str) -> bool:
    cmd = ["msmart-ng", "control", AC_IP, "--id", AC_ID,
           "--token", TOKEN, "--key", KEY, *args, "beep=0"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        log("AC command timed out")
        return False
    ok = r.returncode == 0 and "ERROR" not in (r.stderr + r.stdout)
    if not ok:
        log(f"AC command failed: {(r.stderr or r.stdout).strip()[-300:]}")
    return ok


def ac_on(setpoint: float) -> bool:
    return ac_command("power_state=true", "operational_mode=cool",
                      f"target_temperature={setpoint}")


def ac_off() -> bool:
    return ac_command("power_state=false")


def read_ac_temp():
    """Room temperature as measured by the AC itself (msmart-ng query)."""
    cmd = ["msmart-ng", "query", AC_IP, "--id", AC_ID,
           "--token", TOKEN, "--key", KEY]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return None
    m = re.search(r"'indoor_temperature': (-?\d+(?:\.\d+)?)", r.stdout + r.stderr)
    return float(m.group(1)) if m else None


def read_sensor_temp(ac_state=None):
    """ESP32 sensor: JSON {"ok":true,"t":24} or any page containing T=<number>.
    Also sends the settings and AC state so the ESP32 screen can show them."""
    q = {"off": OFF_AT, "on": ON_AT, "sp": AC_SETPOINT}
    if ac_state is not None:
        q["ac"] = 1 if ac_state else 0
    url = SENSOR_URL.rstrip("/") + "/?" + urllib.parse.urlencode(q)
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            body = resp.read().decode(errors="ignore")
    except Exception:
        return None
    try:
        data = json.loads(body)
        return float(data["t"]) if data.get("ok") else None
    except Exception:
        pass
    m = re.search(r"T=(-?\d+(?:\.\d+)?)", body)
    return float(m.group(1)) if m else None


def read_temp(ac_state=None):
    """ESP32 sensor first; if it doesn't answer, fall back to the AC's reading."""
    if SENSOR_URL:
        t = read_sensor_temp(ac_state)
        if t is not None:
            return t
        log("ESP32 sensor not answering - using AC's own reading")
    return read_ac_temp()


def main() -> None:
    assert OFF_AT < ON_AT, "OFF_AT must be lower than ON_AT"
    state = None           # True = on, False = off, None = unknown at start
    last_change = 0.0
    fails = 0
    failsafe_active = False

    log(f"Started. OFF at <= {OFF_AT}, ON at >= {ON_AT}, AC setpoint {AC_SETPOINT}")
    while True:
        t = read_temp(state)
        now = time.monotonic()

        if t is None:
            fails += 1
            log(f"Sensor read failed ({fails}/{MAX_SENSOR_FAILS})")
            if fails >= MAX_SENSOR_FAILS and not failsafe_active:
                if FAILSAFE_AC_THERMOSTAT:
                    log(f"FAIL-SAFE: AC on, own thermostat at {OFF_AT}")
                    if ac_on(OFF_AT):
                        state, last_change = True, now
                else:
                    log("FAIL-SAFE: AC off")
                    if ac_off():
                        state, last_change = False, now
                failsafe_active = True
            time.sleep(POLL_S)
            continue

        if failsafe_active:
            log("Sensor back - resuming normal control")
            failsafe_active = False
            state = None  # force a fresh decision
        fails = 0

        held = now - last_change
        if t >= ON_AT and state is not True:
            if state is False and held < MIN_OFF_S:
                log(f"{t:.1f} C - want ON, waiting min off time ({MIN_OFF_S - held:.0f}s)")
            elif ac_on(AC_SETPOINT):
                state, last_change = True, now
                log(f"{t:.1f} C - AC ON")
                if SENSOR_URL:
                    read_sensor_temp(state)  # update the ESP32 screen now
        elif t <= OFF_AT and state is not False:
            if state is True and held < MIN_ON_S:
                log(f"{t:.1f} C - want OFF, waiting min run time ({MIN_ON_S - held:.0f}s)")
            elif ac_off():
                state, last_change = False, now
                log(f"{t:.1f} C - AC OFF")
                if SENSOR_URL:
                    read_sensor_temp(state)  # update the ESP32 screen now
        else:
            log(f"{t:.1f} C - AC {'ON' if state else 'OFF' if state is False else 'unchanged'}")

        time.sleep(POLL_S)


if __name__ == "__main__":
    main()
