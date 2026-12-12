"""Control the thermostat board from the PC, over the local network.

  py acctl.py status                 what the board is doing
  py acctl.py set 26                 ON temperature, deg C (20 to 28)
  py acctl.py off                    controller off (the AC is switched off)
  py acctl.py on                     controller on
  py acctl.py press [n]              same as n short button presses (default 1)
  py acctl.py hold                   same as holding the button
  py acctl.py log                    the board's recent messages
  py acctl.py ls                     files on the board
  py acctl.py get NAME [SAVE_AS]     download a file (ac_secrets.py is refused)
  py acctl.py put FILE [FILE ...]    replace files on the board (checked before
                                     the old file is touched). Add --force for
                                     main.py, rescue.py or ctl.py
  py acctl.py restart                restart the board

The board's address and the password come from ac_secrets.py on this PC:
  BOARD_IP = "192.168.1.60"
  CTL_PASSWORD = "..."               must match ac_secrets.py on the board
--host ADDRESS overrides BOARD_IP.
"""
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request

try:
    import ac_secrets as _s
except ImportError:
    _s = None


def call(host, key, method, path, data=None, headers=None, raw=False, timeout=20):
    req = urllib.request.Request("http://%s%s" % (host, path), data=data, method=method)
    if key:
        req.add_header("X-Key", key)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
            msg = json.loads(body.decode("utf-8")).get("error", "")
        except Exception:
            msg = "(no reason given)"
        sys.exit("Board refused (%d): %s" % (e.code, msg))
    except OSError as e:
        sys.exit("No answer from the board at %s: %s" % (host, e))
    return body if raw else json.loads(body.decode("utf-8"))


def show_status(s):
    if s.get("rescue"):
        print("RESCUE MODE: the thermostat is not running. It stopped with:\n")
        print(s.get("error", "").rstrip())
        print("\nFix thermostat.py, then:  py acctl.py put thermostat.py   and   py acctl.py restart")
        return
    ac = {True: "on", False: "off", None: "unknown"}[s.get("ac")]
    print("Controller : %s" % ("on" if s.get("run", True) else "OFF"))
    print("Room       : %s C, humidity %s" % (s.get("t"), s.get("h")))
    print("ON / OFF   : %s / %s C   (target sent to the AC: %s C)" % (s.get("on"), s.get("off"), s.get("sp")))
    print("AC         : %s, at %s" % (ac, s.get("ac_ip")))
    print("Status     : %s   (failures in a row: %s) %s" % (s.get("status"), s.get("fails"), s.get("err", "")))
    print("Wi-Fi      : %s dBm" % s.get("rssi"))
    print("Screen     : %s" % " | ".join(s.get("screen") or []))


def main(argv):
    args = [a for a in argv if not a.startswith("--")]
    force = "--force" in argv
    host = getattr(_s, "BOARD_IP", None)
    for i, a in enumerate(argv):
        if a == "--host" and i + 1 < len(argv):
            host = argv[i + 1]
            args.remove(host)
    key = getattr(_s, "CTL_PASSWORD", "")
    if not args or args[0] in ("help", "-h"):
        print(__doc__)
        return
    if not host:
        sys.exit("No board address: set BOARD_IP in ac_secrets.py or use --host ADDRESS")
    cmd, rest = args[0], args[1:]

    if cmd == "status":
        show_status(call(host, None, "GET", "/"))
    elif cmd == "set" and len(rest) == 1:
        show_status(call(host, key, "POST", "/set?on=%d" % int(rest[0]), data=b""))
    elif cmd in ("on", "off"):
        show_status(call(host, key, "POST", "/power?run=%d" % (cmd == "on"), data=b""))
    elif cmd == "press":
        print(call(host, key, "POST", "/press?n=%d" % (int(rest[0]) if rest else 1), data=b""))
    elif cmd == "hold":
        show_status(call(host, key, "POST", "/hold", data=b""))
    elif cmd == "log":
        print("\n".join(call(host, key, "GET", "/log")["log"]))
    elif cmd == "ls":
        for n, size in sorted(call(host, key, "GET", "/ls")["files"].items()):
            print("%8d  %s" % (size, n))
    elif cmd == "get" and rest:
        data = call(host, key, "GET", "/file?name=" + rest[0], raw=True)
        dest = rest[1] if len(rest) > 1 else rest[0]
        with open(dest, "wb") as f:
            f.write(data)
        print("saved %s (%d bytes)" % (dest, len(data)))
    elif cmd == "put" and rest:
        for path in rest:
            with open(path, "rb") as f:
                data = f.read()
            name = os.path.basename(path)
            r = call(host, key, "PUT", "/file?name=%s%s" % (name, "&force=1" if force else ""), data=data,
                     headers={"X-Sha256": hashlib.sha256(data).hexdigest(),
                              "Content-Type": "application/octet-stream"}, timeout=60)
            print("sent %s (%d bytes)" % (r["name"], r["size"]))
        print("Files are in place. They take effect after:  py acctl.py restart")
    elif cmd == "restart":
        call(host, key, "POST", "/restart", data=b"")
        print("restarting", end="", flush=True)
        time.sleep(4)
        for _ in range(30):
            try:
                with urllib.request.urlopen("http://%s/" % host, timeout=3) as r:
                    s = json.loads(r.read().decode("utf-8"))
                print("\nback up.\n")
                show_status(s)
                return
            except OSError:
                print(".", end="", flush=True)
                time.sleep(2)
        sys.exit("\nThe board did not come back within a minute.")
    else:
        sys.exit("Unknown command. Run:  py acctl.py help")


if __name__ == "__main__":
    main(sys.argv[1:])
