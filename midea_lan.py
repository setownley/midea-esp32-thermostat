# Midea V3 (8370) LAN control for one AC. Runs on MicroPython (ESP32) and CPython.
# Ported from msmart-ng 2026.11.1 (lan.py, frame.py, crc8.py, device/AC/command.py),
# https://github.com/mill1000/midea-msmart, MIT licence, Copyright (c) 2022-2026
# Tucker Kern and earlier contributors. See NOTICE.md.
#
#   ac = MideaAC("192.168.1.50", DEVICE_ID, TOKEN_HEX, KEY_HEX)
#   st = ac.query()                      # dict: power, mode, temp, indoor, ...
#   st = ac.set(True, mode=2, temp=22)   # on, Cool, 22, no beep
#   st = ac.set(False)                   # off
#   ac.close()
#
# Any failure raises MideaError and closes the socket; the next call reconnects
# and re-authenticates by itself.

import socket, struct, time, os, hashlib

try:
    from cryptolib import aes as _aes          # MicroPython: 1 = ECB, 2 = CBC
except ImportError:                             # CPython shim (pycryptodome)
    from Crypto.Cipher import AES as _A

    def _aes(key, mode, iv=None):
        if mode == 1:
            return _A.new(key, _A.MODE_ECB)
        return _A.new(key, _A.MODE_CBC, iv=iv)

try:
    _ticks, _diff, _add = time.ticks_ms, time.ticks_diff, time.ticks_add
except AttributeError:
    def _add(a, b):
        return a + b

    def _ticks():
        return int(time.time() * 1000)

    def _diff(a, b):
        return a - b

MODE_AUTO, MODE_COOL, MODE_DRY, MODE_HEAT, MODE_FAN = 1, 2, 3, 4, 5

_SIGN = b"xhdiwjnchekd4d512chdjx5d8e4c394D2D7S"
_ENC = hashlib.md5(_SIGN).digest()
_IV = bytes(16)
AUTH_MAX_MS = 50 * 60 * 1000      # re-authenticate when the session is older than this


class MideaError(Exception):
    pass


# ---- 0xAA frame ---------------------------------------------------------------
def crc8(data):
    # CRC-8/MAXIM (same values as msmart's lookup table)
    c = 0
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c >> 1) ^ 0x8C if c & 1 else c >> 1
    return c


def checksum(data):
    return (-sum(data)) & 0xFF


def frame(ftype, body, msg_id):
    p = body + bytes([msg_id & 0xFF])
    p += bytes([crc8(p)])
    f = bytearray(10)
    f[0] = 0xAA
    f[1] = len(p) + 10
    f[2] = 0xAC
    f[9] = ftype
    f += p
    f.append(checksum(memoryview(f)[1:]))
    return bytes(f)


def get_state_frame(msg_id):
    return frame(3, b"\x41\x81\x00\xff\x03\xff\x00\x02" + bytes(12) + b"\x03", msg_id)


def set_state_frame(msg_id, s, beep=False):
    # s: state dict as returned by parse_state (missing keys use msmart's defaults)
    g = s.get
    temp = g("temp", 25)
    ti = int(temp)
    if 17 <= ti <= 30:
        t, t_alt = (ti - 16) & 0xF, 0
    else:
        t, t_alt = 0, (ti - 12) & 0x1F
    if temp - ti > 0:
        t |= 0x10
    hum = g("humidity")
    return frame(2, bytes([
        0x40,
        0x02 | (0x40 if beep else 0) | (1 if g("power") else 0),
        t | ((g("mode", 0) & 7) << 5),
        g("fan", 0),
        0x7F, 0x7F, 0x00,
        0x30 | (g("swing", 0) & 0x3F),
        (0x80 if g("follow_me") else 0) | (0x20 if g("turbo") else 0),
        (0x80 if g("eco") else 0) | (0x20 if g("purifier") else 0) | (0x08 if g("aux") else 0),
        (1 if g("sleep") else 0) | (2 if g("turbo") else 0) | (4 if g("fahrenheit") else 0),
        0, 0, 0, 0, 0, 0, 0,
        t_alt,
        (40 if hum is None else hum) & 0x7F,
        0,
        0x80 if g("freeze") else 0,
        0x08 if g("ind_aux") else 0,
        0,
    ]), msg_id)


def frame_payload(f):
    # Validate an 0xAA frame, return its payload (response id first, no msg id / crc)
    if len(f) < 13 or f[0] != 0xAA:
        raise MideaError("bad frame")
    if checksum(f[1:-1]) != f[-1]:
        raise MideaError("frame checksum")
    if f[2] != 0xAC:
        raise MideaError("device type")
    p = f[10:-1]
    if crc8(p[:-1]) != p[-1] and checksum(p[:-1]) != p[-1]:
        raise MideaError("payload crc")
    return f[10:-2]


def _temp(data, dec, fahrenheit):
    if data == 0xFF:
        return None
    t = (data - 50) / 2
    if not fahrenheit and dec:
        return int(t) + (dec if t >= 0 else -dec)
    if dec >= 0.5:
        return int(t) + (0.5 if t >= 0 else -0.5)
    return t


def parse_state(p):
    # p: payload of a 0xC0 state response
    if len(p) < 17 or p[0] != 0xC0:
        raise MideaError("not a state response")
    fahr = bool(p[10] & 4)
    temp = (p[2] & 0xF) + 16.0
    if p[13] & 0x1F:
        temp = (p[13] & 0x1F) + 12.0
    if p[2] & 0x10:
        temp += 0.5
    return {
        "power": bool(p[1] & 1),
        "temp": temp,
        "mode": (p[2] >> 5) & 7,
        "fan": p[3] & 0x7F,
        "swing": p[7] & 0xF,
        "turbo": bool(p[8] & 0x20) or bool(p[10] & 2),
        "ind_aux": bool(p[8] & 0x40),
        "follow_me": bool(p[8] & 0x80),
        "eco": bool(p[9] & 0x10),
        "purifier": bool(p[9] & 0x20),
        "aux": bool(p[9] & 0x08),
        "sleep": bool(p[10] & 1),
        "fahrenheit": fahr,
        "indoor": _temp(p[11], (p[15] & 0xF) / 10, fahr),
        "outdoor": _temp(p[12], (p[15] >> 4) / 10, fahr),
        "error": p[16],
        "humidity": (p[19] & 0x7F) if len(p) >= 20 else None,
        "freeze": bool(p[21] & 0x80) if len(p) >= 22 else None,
    }


# ---- 0x5A5A packet ------------------------------------------------------------
def timestamp():
    t = time.gmtime()
    return bytes([0, t[5], t[4], t[3], t[2], t[1], t[0] % 100, t[0] // 100])


def packet_encode(dev_id, frm, ts=None):
    n = 16 - len(frm) % 16
    enc = _aes(_ENC, 1).encrypt(frm + bytes([n]) * n)
    pkt = (b"\x5a\x5a\x01\x11" + struct.pack("<H", 56 + len(enc)) + b"\x20\x00" + bytes(4)
           + (ts or timestamp()) + struct.pack("<Q", dev_id) + bytes(12) + enc)
    return pkt + hashlib.md5(pkt + _SIGN).digest()


def packet_decode(data):
    if len(data) < 56 or data[:2] != b"\x5a\x5a":
        raise MideaError("bad packet")
    n = data[4] | data[5] << 8
    if len(data) < n:
        raise MideaError("packet truncated")
    data = data[:n]
    if hashlib.md5(data[:-16] + _SIGN).digest() != data[-16:]:
        raise MideaError("packet md5")
    frm = _aes(_ENC, 1).decrypt(data[40:-16])
    n = frm[-1]
    if not 1 <= n <= 16:
        raise MideaError("packet padding")
    return frm[:-n]


# ---- 8370 packet --------------------------------------------------------------
def v3_handshake(pid, token):
    return b"\x83\x70" + struct.pack(">H", len(token)) + b"\x20\x00" + struct.pack(">H", pid) + token


def v3_encode(lkey, pid, data, rnd=os.urandom):
    r = (len(data) + 2) % 16
    pad = 16 - r if r else 0
    hdr = b"\x83\x70" + struct.pack(">H", len(data) + pad + 32) + bytes([0x20, pad << 4 | 6])
    pl = struct.pack(">H", pid) + data + (rnd(pad) if pad else b"")
    return hdr + _aes(lkey, 2, _IV).encrypt(pl) + hashlib.sha256(hdr + pl).digest()


def v3_decode(lkey, pkt):
    # Returns (packet type, payload). Type 1 = handshake response, 3 = encrypted response.
    if pkt[:2] != b"\x83\x70" or pkt[4] != 0x20:
        raise MideaError("bad 8370 packet")
    typ = pkt[5] & 0xF
    if typ == 1:
        return typ, pkt[8:]
    if typ != 3:
        raise MideaError("8370 type %d" % typ)
    if lkey is None:
        raise MideaError("not authenticated")
    pl = _aes(lkey, 2, _IV).decrypt(pkt[6:-32])
    if hashlib.sha256(pkt[:6] + pl).digest() != pkt[-32:]:
        raise MideaError("8370 sha256")
    return typ, pl[2:len(pl) - (pkt[5] >> 4)]


def local_key(key, data):
    if len(data) != 64:
        raise MideaError("handshake length")
    pl = _aes(key, 2, _IV).decrypt(data[:32])
    if hashlib.sha256(pl).digest() != data[32:]:
        raise MideaError("handshake sha256 (wrong token/key?)")
    return bytes(a ^ b for a, b in zip(pl, key))


# ---- search (the AC's address can change) -------------------------------------
# Same broadcast msmart-ng's discover.py sends; devices answer with a packet that
# carries their device id unencrypted at bytes 20..25 (after the 8370 wrapper).
_DISCOVER = (b"\x5a\x5a\x01\x11\x48\x00\x92" + bytes(33) +
             b"\x7f\x75\xbd\x6b\x3e\x4f\x8b\x76\x2e\x84\x9c\x6e\x57\x8d\x65\x90"
             b"\x03\x6e\x9d\x43\x42\xa5\x0f\x1f\x56\x9e\xb8\xec\x91\x8e\x92\xe5")


def discover_id(data):
    # Device id in a discovery reply, or None if it is not one
    if data[:2] == b"\x83\x70":
        data = data[8:-16]
    if data[:2] != b"\x5a\x5a" or len(data) < 26:
        return None
    return int.from_bytes(data[20:26], "little")


def find(dev_id, timeout_ms=3000):
    # Broadcast a search; return the IP of the device with this id, or None
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        except (AttributeError, OSError):
            pass
        s.settimeout(0.3)
        for port in (6445, 20086):
            for _ in range(2):
                s.sendto(_DISCOVER, ("255.255.255.255", port))
        end = _add(_ticks(), timeout_ms)
        while _diff(end, _ticks()) > 0:
            try:
                data, addr = s.recvfrom(512)
            except OSError:
                continue
            if discover_id(data) == dev_id:
                return addr[0]
        return None
    finally:
        s.close()


# ---- connection ---------------------------------------------------------------
def _unhex(x):
    return bytes(int(x[i:i + 2], 16) for i in range(0, len(x), 2)) if isinstance(x, str) else x


class MideaAC:
    RETRIES = 3
    TIMEOUT_MS = 2000

    def __init__(self, ip, dev_id, token, key, port=6444):
        self.addr = (ip, port)
        self.dev_id = dev_id
        self.token = _unhex(token)
        self.key = _unhex(key)
        self.s = None
        self.lk = None
        self.pid = 0
        self.mid = 0
        self.buf = b""
        self.t_auth = 0
        self.state = None

    def close(self):
        if self.s:
            try:
                self.s.close()
            except OSError:
                pass
        self.s = None
        self.lk = None

    def _tx(self, pkt):
        try:
            self.s.sendall(pkt)
        except OSError as e:
            raise MideaError("send: %r" % (e,))
        self.pid = (self.pid + 1) & 0xFFF

    def _rx(self, deadline):
        # One whole 8370 packet, or None on timeout
        while True:
            i = self.buf.find(b"\x83\x70")
            if i < 0:
                self.buf = b""
            else:
                if i:
                    self.buf = self.buf[i:]
                if len(self.buf) >= 6:
                    n = (self.buf[2] << 8 | self.buf[3]) + 8
                    if len(self.buf) >= n:
                        pkt, self.buf = self.buf[:n], self.buf[n:]
                        return pkt
            left = _diff(deadline, _ticks())
            if left <= 0:
                return None
            self.s.settimeout(left / 1000)
            try:
                d = self.s.recv(512)
            except OSError:
                return None                 # timeout (or dead socket: resend will fail)
            if not d:
                raise MideaError("closed by AC")
            self.buf += d

    def authenticate(self):
        self.close()
        s = socket.socket()
        s.settimeout(5)
        try:
            s.connect(self.addr)
        except OSError as e:
            s.close()
            raise MideaError("connect: %r" % (e,))
        self.s = s
        self.pid = 0
        self.buf = b""
        try:
            for _ in range(self.RETRIES):
                self._tx(v3_handshake(self.pid, self.token))
                pkt = self._rx(_add(_ticks(), self.TIMEOUT_MS))
                if pkt is None:
                    continue
                typ, pl = v3_decode(None, pkt)
                if typ != 1:
                    raise MideaError("handshake reply type %d" % typ)
                self.lk = local_key(self.key, pl)
                self.t_auth = _ticks()
                time.sleep(1)               # as msmart: pause before the first request
                return
            raise MideaError("handshake timeout")
        except MideaError:
            self.close()
            raise

    def _cmd(self, make_frame):
        # Send a command frame, return the parsed 0xC0 state response
        if self.s is None or self.lk is None or _diff(_ticks(), self.t_auth) > AUTH_MAX_MS:
            self.authenticate()
        try:
            self.mid = (self.mid + 1) & 0xFF
            inner = packet_encode(self.dev_id, make_frame(self.mid))
            for _ in range(self.RETRIES):
                self._tx(v3_encode(self.lk, self.pid, inner))
                deadline = _add(_ticks(), self.TIMEOUT_MS)
                while True:
                    pkt = self._rx(deadline)
                    if pkt is None:
                        break
                    typ, pl = v3_decode(self.lk, pkt)
                    if typ != 3:
                        continue
                    try:
                        p = frame_payload(packet_decode(pl))
                    except MideaError:
                        continue            # ignore a bad frame, keep waiting
                    if p[0] == 0xC0:
                        self.state = parse_state(p)
                        return self.state
            raise MideaError("no response")
        except MideaError:
            self.close()
            raise

    def query(self):
        return self._cmd(get_state_frame)

    def set(self, power, mode=MODE_COOL, temp=22, beep=False):
        # Like msmart-ng control: read the state first, change only power/mode/setpoint
        s = dict(self.query())
        s["power"] = power
        if power:
            s["mode"] = mode
            s["temp"] = temp
        return self._cmd(lambda mid: set_state_frame(mid, s, beep))
