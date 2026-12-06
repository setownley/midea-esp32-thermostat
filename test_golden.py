"""Golden tests: midea_lan.py must produce the same bytes as msmart-ng.

Run:  py test_golden.py
No network. Random bytes, timestamps and message ids are fixed on both sides.
"""
import random
import struct
from hashlib import sha256

from Crypto.Cipher import AES

import msmart.crc8 as m_crc8
import msmart.lan as m_lan
from msmart.device.AC.command import (Command, GetStateCommand, Response,
                                      SetStateCommand, StateResponse)
from msmart.frame import Frame

import midea_lan as ml

rng = random.Random(1234)
results = []


def rb(n):
    return bytes(rng.getrandbits(8) for _ in range(n))


def check(name, got, want, n=1):
    ok = got == want
    results.append(ok)
    print("%-4s %s%s" % ("PASS" if ok else "FAIL", name, "" if n == 1 else "  (%d cases)" % n))
    if not ok:
        print("   got :", got.hex() if isinstance(got, (bytes, bytearray)) else got)
        print("   want:", want.hex() if isinstance(want, (bytes, bytearray)) else want)


def check_many(name, pairs):
    pairs = list(pairs)
    bad = [(g, w) for g, w in pairs if g != w]
    if bad:
        check(name, bad[0][0], bad[0][1], len(pairs))
    else:
        check(name, 1, 1, len(pairs))


# Real token/key if ac_secrets.py is present (never printed), otherwise random ones
try:
    import ac_secrets
    TOKEN, KEY, DEV_ID = bytes.fromhex(ac_secrets.TOKEN), bytes.fromhex(ac_secrets.KEY), ac_secrets.AC_ID
    print("using the real token/key from ac_secrets.py")
except ImportError:
    TOKEN, KEY, DEV_ID = rb(64), rb(32), 123456789012345
    print("ac_secrets.py not found: using a random token/key")

TS = bytes([12, 34, 56, 7, 6, 12, 26, 20])
m_lan._Packet._timestamp = classmethod(lambda cls: TS)

# 1. CRC8 and checksum
datas = [rb(rng.randint(0, 40)) for _ in range(300)]
check_many("crc8", ((ml.crc8(d), m_crc8.calculate(d)) for d in datas))
check_many("frame checksum", ((ml.checksum(d), Frame.checksum(d)) for d in datas))

# 2. Get-state frame
pairs = []
for mid in (1, 2, 77, 255, 256):
    Command._message_id = mid - 1
    pairs.append((ml.get_state_frame(mid), GetStateCommand().tobytes()))
check_many("get-state frame", pairs)

# 3. Set-state frame
FIELDS = [  # (midea_lan key, msmart attribute)
    ("power", "power_on"), ("temp", "target_temperature"), ("mode", "operational_mode"),
    ("fan", "fan_speed"), ("swing", "swing_mode"), ("eco", "eco"), ("turbo", "turbo"),
    ("sleep", "sleep"), ("fahrenheit", "fahrenheit"), ("follow_me", "follow_me"),
    ("purifier", "purifier"), ("humidity", "target_humidity"), ("freeze", "freeze_protection"),
    ("aux", "aux_heat"), ("ind_aux", "independent_aux_heat"),
]


def set_pair(s, beep, mid):
    cmd = SetStateCommand()
    cmd.force_aux_heat = False
    cmd.beep_on = beep
    for k, attr in FIELDS:
        setattr(cmd, attr, s[k])
    Command._message_id = mid - 1
    return ml.set_state_frame(mid, s, beep), cmd.tobytes()


base = dict(power=False, temp=22.0, mode=2, fan=102, swing=0, eco=False, turbo=False, sleep=False,
            fahrenheit=False, follow_me=False, purifier=False, humidity=40, freeze=False,
            aux=False, ind_aux=False)
on = dict(base, power=True)
g, w = set_pair(on, False, 5)
check("set-state frame: ON, Cool, 22, beep off", g, w)
g, w = set_pair(base, False, 6)
check("set-state frame: OFF, beep off", g, w)
pairs = []
for _ in range(500):
    s = dict(base)
    for k in s:
        if isinstance(base[k], bool):
            s[k] = rng.random() < 0.5
    s["temp"] = rng.choice([13, 16, 16.5, 17, 19.5, 22, 25, 30, 30.5, 31, 35])
    s["mode"] = rng.randint(0, 7)
    s["fan"] = rng.choice([20, 40, 60, 80, 100, 102])
    s["swing"] = rng.choice([0x0, 0x3, 0xC, 0xF])
    s["humidity"] = rng.randint(0, 100)
    pairs.append(set_pair(s, rng.random() < 0.5, rng.randint(1, 255)))
check_many("set-state frame: random settings", pairs)

# 4. 5A5A packet (AES-ECB + MD5 sign)
frames = [ml.get_state_frame(1), set_pair(on, False, 2)[0]] + [rb(rng.randint(1, 60)) for _ in range(50)]
check_many("5A5A packet encode", ((ml.packet_encode(DEV_ID, f, TS), m_lan._Packet.encode(DEV_ID, f)) for f in frames))
check_many("5A5A packet decode", ((ml.packet_decode(m_lan._Packet.encode(DEV_ID, f)), m_lan._Packet.decode(m_lan._Packet.encode(DEV_ID, f))) for f in frames))
check_many("5A5A packet round trip", ((ml.packet_decode(ml.packet_encode(DEV_ID, f, TS)), f) for f in frames))

# 5. 8370 packets
proto = m_lan._LanProtocolV3()
check_many("8370 handshake request (real token)",
           ((ml.v3_handshake(pid, TOKEN), proto._encode_handshake_request(pid, TOKEN)) for pid in (0, 1, 4095)))

LKEY = rb(32)
proto._local_key = LKEY
pairs = []
for f in frames:
    inner = m_lan._Packet.encode(DEV_ID, f)
    pid = rng.randint(0, 0xFFF)
    fixed = rb(16)
    m_lan.get_random_bytes = lambda n: fixed[:n]
    pairs.append((ml.v3_encode(LKEY, pid, inner, lambda n: fixed[:n]), proto._encode_encrypted_request(pid, inner)))
for n in range(1, 40):                      # every padding length
    data, pid, fixed = rb(n), rng.randint(0, 0xFFF), rb(16)
    m_lan.get_random_bytes = lambda k: fixed[:k]
    pairs.append((ml.v3_encode(LKEY, pid, data, lambda k: fixed[:k]), proto._encode_encrypted_request(pid, data)))
check_many("8370 encrypted request (AES-CBC + SHA256)", pairs)


def v3_response(lkey, pid, data):
    """An encrypted response as the AC sends it (type 3)."""
    r = (len(data) + 2) % 16
    pad = 16 - r if r else 0
    hdr = b"\x83\x70" + struct.pack(">H", len(data) + pad + 32) + bytes([0x20, pad << 4 | 3])
    pl = struct.pack(">H", pid) + data + rb(pad)
    return hdr + AES.new(lkey, AES.MODE_CBC, iv=bytes(16)).encrypt(pl) + sha256(hdr + pl).digest()


pairs = []
for n in list(range(1, 40)) + [104]:
    if (n + 2) % 16 == 0:
        continue                            # pad 0: msmart returns b"" here (payload[2:-0]); see note
    data = rb(n)
    pkt = v3_response(LKEY, 7, data)
    with memoryview(pkt) as mv:
        want = proto._process_packet(mv)
    pairs.append((ml.v3_decode(LKEY, pkt), (3, want)))
check_many("8370 encrypted response decode", pairs)
data = rb(14)
check("8370 response decode, pad 0 (round trip; msmart has a bug here)",
      ml.v3_decode(LKEY, v3_response(LKEY, 7, data)), (3, data))
hs = b"\x83\x70\x00\x40\x20\x01\x00\x00" + rb(64)
with memoryview(hs) as mv:
    want = proto._process_packet(mv)
check("8370 handshake response decode", ml.v3_decode(None, hs), (1, want))

# 6. Local key derivation (real key)
pairs = []
for _ in range(20):
    plain = rb(32)
    resp = AES.new(KEY, AES.MODE_CBC, iv=bytes(16)).encrypt(plain) + sha256(plain).digest()
    with memoryview(resp) as mv:
        pairs.append((ml.local_key(KEY, resp), proto._get_local_key(KEY, mv)))
check_many("handshake -> local key (real key)", pairs)
try:
    ml.local_key(KEY, rb(64))
    check("handshake with wrong hash is rejected", "accepted", "rejected")
except ml.MideaError:
    check("handshake with wrong hash is rejected", 1, 1)

# 7. State response parsing
PARSE = [("power", "power_on"), ("temp", "target_temperature"), ("mode", "operational_mode"),
         ("fan", "fan_speed"), ("swing", "swing_mode"), ("turbo", "turbo"), ("eco", "eco"),
         ("sleep", "sleep"), ("fahrenheit", "fahrenheit"), ("indoor", "indoor_temperature"),
         ("outdoor", "outdoor_temperature"), ("follow_me", "follow_me"), ("purifier", "purifier"),
         ("humidity", "target_humidity"), ("aux", "aux_heat"), ("ind_aux", "independent_aux_heat"),
         ("error", "error_code"), ("freeze", "freeze_protection")]
pairs = []
for i in range(1000):
    body = b"\xc0" + rb(rng.choice([18, 19, 20, 21, 22, 23, 30]))
    if i % 10 == 0:
        body = body[:11] + b"\xff\xff" + body[13:]      # "no temperature" marker
    f = ml.frame(3, body, rng.randint(0, 255))
    res = Response.construct(f)
    assert isinstance(res, StateResponse)
    mine = ml.parse_state(ml.frame_payload(f))
    pairs.append(([mine[k] for k, _ in PARSE], [getattr(res, a) for _, a in PARSE]))
check_many("state response parsing (18 fields)", pairs)

# 8. Whole receive chain: 8370 -> 5A5A -> 0xAA -> state
pairs = []
for _ in range(50):
    f = ml.frame(3, b"\xc0" + rb(23), rng.randint(0, 255))
    pkt = v3_response(LKEY, rng.randint(0, 0xFFF), m_lan._Packet.encode(DEV_ID, f))
    with memoryview(pkt) as mv:
        res = Response.construct(m_lan._Packet.decode(proto._process_packet(mv)))
    mine = ml.parse_state(ml.frame_payload(ml.packet_decode(ml.v3_decode(LKEY, pkt)[1])))
    pairs.append(([mine[k] for k, _ in PARSE], [getattr(res, a) for _, a in PARSE]))
check_many("full receive chain", pairs)

# 9. Corrupted input is rejected
f = bytearray(ml.get_state_frame(1))
f[12] ^= 1
for name, fn in (("frame", lambda: ml.frame_payload(bytes(f))),
                 ("5A5A packet", lambda: ml.packet_decode(ml.packet_encode(DEV_ID, bytes(f), TS)[:-1] + b"\x00")),
                 ("8370 packet", lambda: ml.v3_decode(LKEY, v3_response(LKEY, 1, rb(20))[:-1] + b"\x00"))):
    try:
        fn()
        check("corrupted %s is rejected" % name, "accepted", "rejected")
    except ml.MideaError:
        check("corrupted %s is rejected" % name, 1, 1)

print("\n%d of %d checks passed" % (sum(results), len(results)))
raise SystemExit(0 if all(results) else 1)
