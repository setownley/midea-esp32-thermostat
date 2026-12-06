# Same script on the PC (py test_vectors.py) and on the ESP32
# (mpremote connect COM71 run test_vectors.py): the printed lines must be identical.
import hashlib
import midea_lan as ml


def h(b):
    return "".join("%02x" % x for x in hashlib.sha256(bytes(b)).digest()[:8])


TS = bytes([12, 34, 56, 7, 6, 12, 26, 20])
K = bytes(range(32))
rnd = lambda n: bytes(range(100, 100 + n))
s = {"power": True, "temp": 22, "mode": 2, "fan": 40, "swing": 0, "humidity": None, "freeze": None}
f1, f2 = ml.get_state_frame(9), ml.set_state_frame(10, s)
p1, p2 = ml.packet_encode(123456789012345, f1, TS), ml.packet_encode(123456789012345, f2, TS)
e1, e2 = ml.v3_encode(K, 5, p1, rnd), ml.v3_encode(K, 6, p2, rnd)
print("frames   ", h(f1), h(f2))
print("5a5a     ", h(p1), h(p2), ml.packet_decode(p1) == f1, ml.packet_decode(p2) == f2)
print("8370     ", h(e1), h(e2))
print("handshake", h(ml.v3_handshake(0, K + K)))
hs = ml._aes(K, 2, bytes(16)).encrypt(bytes(range(50, 82)))
print("local key", h(ml.local_key(K, hs + hashlib.sha256(bytes(range(50, 82))).digest())))
# a type-3 response built from e1's parts: decrypt path
pl = ml._aes(K, 2, bytes(16)).decrypt(e1[6:-32])
hdr = e1[:5] + bytes([e1[5] & 0xF0 | 3])
resp = hdr + e1[6:-32] + hashlib.sha256(hdr + pl).digest()
print("decode   ", ml.v3_decode(K, resp) == (3, p1))
st = ml.parse_state(ml.frame_payload(ml.frame(3, b"\xc0\x01\x46\x28" + bytes(range(7, 27)), 3)))
print("state    ", sorted(st.items()))
