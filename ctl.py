# Local-network control for the thermostat board (MicroPython; also runs under
# regular Python for testing).
#
# One small HTTP server, used by thermostat.py in normal running and by
# rescue.py when the thermostat has crashed. acctl.py on the PC talks to it.
#
#   GET  /                   status as JSON (no password; read-only)
#   POST /set?on=26          ON temperature, deg C            } thermostat
#   POST /power?run=1|0      controller on / off              } running
#   POST /press?n=1          same as n short button presses   } only
#   POST /hold               same as holding the button       }
#   GET  /log                the board's recent messages
#   GET  /ls                 files on the board, with sizes
#   GET  /file?name=x        download a file (never ac_secrets.py)
#   PUT  /file?name=x        replace a file; header X-Sha256 is checked before
#                            the old file is touched
#   POST /restart            restart the board
#
# Everything except GET / needs the header  X-Key: <CTL_PASSWORD>  (set in
# ac_secrets.py). With no CTL_PASSWORD set, only GET / works.
#
# The password and file contents travel unencrypted: for a home network only.

import socket, json, os, time, hashlib

try:
    _ticks, _diff = time.ticks_ms, time.ticks_diff
except AttributeError:                           # CPython shim
    def _ticks():
        return int(time.time() * 1000)

    def _diff(a, b):
        return a - b

try:
    from binascii import hexlify
except ImportError:
    from ubinascii import hexlify

# These keep the board reachable when thermostat.py is broken, so an upload
# must ask twice (force=1) before replacing one of them.
PROTECTED = ("main.py", "rescue.py", "ctl.py")
SECRET = ("ac_secrets.py",)                      # can be replaced, never read
MAX_HEAD = 2048
MAX_FILE = 200000
LOG_LINES = 60
_NAME_OK = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-"

_log = []
_t0 = _ticks()
_srv = None                           # the one live server (see Server.__init__)


def log(*a):
    # print, and keep the line so GET /log can show it without a USB cable
    msg = " ".join(str(x) for x in a)
    print(msg)
    _log.append("%7d s  %s" % (_diff(_ticks(), _t0) // 1000, msg))
    if len(_log) > LOG_LINES:
        del _log[0]


def _name_ok(n):
    if not n or len(n) > 40 or n[0] == "." or ".." in n:
        return False
    for ch in n:
        if ch not in _NAME_OK:
            return False
    return True


def _query(q):
    d = {}
    for part in q.split("&"):
        if "=" in part:
            k, v = part.split("=", 1)
            d[k] = v
    return d


class Server:
    def __init__(self, password, status, actions=None, base="", port=80):
        # status: function returning a dict for GET /
        # actions: {"set": f(on), "power": f(run), "press": f(n), "hold": f()};
        #          each returns a dict to send back. None/missing = not available.
        self.password = password or ""
        self.status = status
        self.actions = actions or {}
        self.base = base
        self.restart = False          # set by POST /restart; the caller resets the board
        self._left = 0                # bytes of an upload not yet read from the socket
        self.touched = _ticks()       # last time a password-checked request arrived
        global _srv
        if _srv is not None:          # e.g. rescue taking over from a crashed thermostat:
            try:                      # free port 80 first
                _srv.close()
            except Exception:
                pass
        _srv = self
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("0.0.0.0", port))
        s.listen(2)
        s.settimeout(0.1)             # short, so the caller's loop keeps running
        self.srv = s

    def close(self):
        self.srv.close()

    def _path(self, name):
        return self.base + name

    def _send(self, c, code, obj):
        if code >= 400 and self._left:    # refusing an upload: take the rest of it first,
            try:                          # or the PC sees a dropped connection, not the reason
                while self._left > 0:
                    d = c.recv(min(1024, self._left))
                    if not d:
                        break
                    self._left -= len(d)
            except OSError:
                pass
            self._left = 0
        body = json.dumps(obj).encode()
        c.send(("HTTP/1.0 %d X\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n"
                % (code, len(body))).encode())
        c.send(body)

    def poll(self):
        # Handle at most one waiting request. Returns quickly when there is none.
        try:
            c, _ = self.srv.accept()
        except OSError:
            return
        c.settimeout(3)
        try:
            self._handle(c)
        except Exception as e:        # a bad request must never stop the caller's loop
            try:
                self._send(c, 500, {"error": repr(e)})
            except Exception:
                pass
        finally:
            c.close()

    def _handle(self, c):
        buf = b""
        while b"\r\n\r\n" not in buf:
            d = c.recv(512)
            if not d:
                return
            buf += d
            if len(buf) > MAX_HEAD + 512:
                return self._send(c, 400, {"error": "request too large"})
        head, _, rest = buf.partition(b"\r\n\r\n")
        lines = head.decode().split("\r\n")
        parts = lines[0].split(" ")
        if len(parts) < 2:
            return self._send(c, 400, {"error": "bad request"})
        method, target = parts[0], parts[1]
        hdr = {}
        for ln in lines[1:]:
            if ":" in ln:
                k, v = ln.split(":", 1)
                hdr[k.strip().lower()] = v.strip()
        path, _, q = target.partition("?")
        q = _query(q)
        self._left = 0
        if method == "PUT":
            try:
                self._left = max(0, min(MAX_FILE, int(hdr.get("content-length", "0"))) - len(rest))
            except ValueError:
                pass

        if method == "GET" and path == "/":
            return self._send(c, 200, self.status())

        if not self.password:
            return self._send(c, 403, {"error": "control is off: no CTL_PASSWORD in ac_secrets.py"})
        if hdr.get("x-key", "") != self.password:
            return self._send(c, 401, {"error": "wrong or missing password"})
        self.touched = _ticks()

        if path == "/log" and method == "GET":
            return self._send(c, 200, {"log": _log})
        if path == "/ls" and method == "GET":
            out = {}
            for n in os.listdir(self.base or "."):
                try:
                    st = os.stat(self._path(n))
                    if not st[0] & 0x4000:            # skip folders
                        out[n] = st[6]
                except OSError:
                    pass
            return self._send(c, 200, {"files": out})
        if path == "/restart" and method == "POST":
            self.restart = True
            return self._send(c, 200, {"ok": True, "restart": True})
        if path == "/file":
            name = q.get("name", "")
            if not _name_ok(name):
                return self._send(c, 400, {"error": "bad file name"})
            if method == "GET":
                return self._get(c, name)
            if method == "PUT":
                return self._put(c, name, q, hdr, rest)
        if method == "POST" and path[1:] in ("set", "power", "press", "hold"):
            f = self.actions.get(path[1:])
            if f is None:
                return self._send(c, 409, {"error": "not available: the thermostat is not running"})
            try:
                if path == "/set":
                    r = f(int(q.get("on", "")))
                elif path == "/power":
                    r = f(q.get("run", "") == "1")
                elif path == "/press":
                    r = f(max(1, min(20, int(q.get("n", "1")))))
                else:
                    r = f()
            except ValueError as e:
                return self._send(c, 400, {"error": str(e) or "bad value"})
            return self._send(c, 200, r)
        return self._send(c, 404, {"error": "no such command"})

    def _get(self, c, name):
        if name in SECRET:
            return self._send(c, 403, {"error": name + " can be replaced but never read"})
        try:
            size = os.stat(self._path(name))[6]
            f = open(self._path(name), "rb")
        except OSError:
            return self._send(c, 404, {"error": "no such file"})
        try:
            c.send(("HTTP/1.0 200 X\r\nContent-Type: application/octet-stream\r\nContent-Length: %d\r\n\r\n"
                    % size).encode())
            while True:
                d = f.read(512)
                if not d:
                    break
                c.send(d)
        finally:
            f.close()

    def _put(self, c, name, q, hdr, rest):
        if name in PROTECTED and q.get("force") != "1":
            return self._send(c, 403, {"error": name + " keeps the board reachable; add force to replace it"})
        try:
            size = int(hdr.get("content-length", ""))
        except ValueError:
            return self._send(c, 400, {"error": "no Content-Length"})
        want = hdr.get("x-sha256", "").lower()
        if size <= 0 or size > MAX_FILE or len(want) != 64:
            return self._send(c, 400, {"error": "bad size or no X-Sha256"})
        self._left = 0                # from here the upload is read below
        tmp = self._path(name + ".tmp")
        h = hashlib.sha256()
        got = 0
        f = open(tmp, "wb")
        try:
            while True:
                if rest:
                    rest = rest[:size - got]
                    f.write(rest)
                    h.update(rest)
                    got += len(rest)
                if got >= size:
                    break
                rest = c.recv(1024)
                if not rest:
                    break
        finally:
            f.close()
        if got != size or hexlify(h.digest()).decode() != want:
            os.remove(tmp)            # the old file has not been touched
            return self._send(c, 400, {"error": "upload damaged (%d of %d bytes); nothing changed" % (got, size)})
        try:
            os.rename(tmp, self._path(name))
        except OSError:               # filesystems that will not rename over a file
            os.remove(self._path(name))
            os.rename(tmp, self._path(name))
        log("file replaced:", name, size, "bytes")
        return self._send(c, 200, {"ok": True, "name": name, "size": size})
