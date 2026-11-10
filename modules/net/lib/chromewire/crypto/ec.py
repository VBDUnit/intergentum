# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Кривые NIST P-256 и P-384 (SEC 1, FIPS 186-5): ECDH и проверка ECDSA.

Координаты Якоби (X, Y, Z), x = X/Z², y = Y/Z³; бесконечность — Z = 0. Параметры кривых — из
FIPS 186-5 / SEC 2; при импорте проверяется, что G лежит на кривой и n·G = бесконечность.
"""

import hashlib

from ..veg import own_creature
from .errors import InvalidKey, InvalidSignature

__all__ = ['Curve', 'P256', 'P384', 'CURVES_BY_OID', 'ecdh_shared', 'ecdh_keypair', 'ecdsa_verify',
           'decode_point', 'encode_point', 'decode_der_signature']


class Curve:
    __slots__ = ('name', 'p', 'a', 'b', 'n', 'gx', 'gy', 'size', 'group_id', 'oid')

    def __init__(self, name, p, b, n, gx, gy, group_id, oid):
        self.name, self.p, self.a, self.b, self.n = name, p, p - 3, b, n
        self.gx, self.gy = gx, gy
        self.size = (p.bit_length() + 7) // 8
        self.group_id = group_id
        self.oid = oid

    def on_curve(self, x, y) -> bool:
        p = self.p
        return 0 <= x < p and 0 <= y < p and (y * y - (x * x * x + self.a * x + self.b)) % p == 0

    # --- арифметика в координатах Якоби (a = -3) ---
    def _double(self, P):
        X, Y, Z = P
        if not Z or not Y:
            return (0, 1, 0)
        p = self.p
        delta = Z * Z % p
        gamma = Y * Y % p
        beta = X * gamma % p
        alpha = 3 * (X - delta) * (X + delta) % p
        X3 = (alpha * alpha - 8 * beta) % p
        Z3 = ((Y + Z) ** 2 - gamma - delta) % p
        Y3 = (alpha * (4 * beta - X3) - 8 * gamma * gamma) % p
        return (X3, Y3, Z3)

    def _add(self, P, Qp):
        X1, Y1, Z1 = P
        X2, Y2, Z2 = Qp
        if not Z1:
            return Qp
        if not Z2:
            return P
        p = self.p
        Z1Z1 = Z1 * Z1 % p
        Z2Z2 = Z2 * Z2 % p
        U1 = X1 * Z2Z2 % p
        U2 = X2 * Z1Z1 % p
        S1 = Y1 * Z2 * Z2Z2 % p
        S2 = Y2 * Z1 * Z1Z1 % p
        H = (U2 - U1) % p
        r = 2 * (S2 - S1) % p
        if H == 0:
            if r == 0:
                return self._double(P)
            return (0, 1, 0)
        I = (2 * H) ** 2 % p  # noqa: E741
        J = H * I % p
        V = U1 * I % p
        X3 = (r * r - J - 2 * V) % p
        Y3 = (r * (V - X3) - 2 * S1 * J) % p
        Z3 = ((Z1 + Z2) ** 2 - Z1Z1 - Z2Z2) * H % p
        return (X3, Y3, Z3)

    def _to_affine(self, P):
        X, Y, Z = P
        if not Z:
            return None
        p = self.p
        zi = pow(Z, -1, p)
        zi2 = zi * zi % p
        return (X * zi2 % p, Y * zi2 * zi % p)

    def _mul(self, k, x, y):
        """k·(x, y) — окно 4 бита."""
        P = (x, y, 1)
        table = [(0, 1, 0), P]
        for _ in range(14):
            table.append(self._add(table[-1], P))
        R = (0, 1, 0)
        for i in range((k.bit_length() + 3) // 4 * 4 - 4, -4, -4):
            R = self._double(self._double(self._double(self._double(R))))
            d = (k >> i) & 15
            if d:
                R = self._add(R, table[d])
        return R

    def _mul2(self, k1, k2, x2, y2):
        """k1·G + k2·Q (приём Шамира)."""
        G = (self.gx, self.gy, 1)
        Q = (x2, y2, 1)
        GQ = self._add(G, Q)
        R = (0, 1, 0)
        for i in range(max(k1.bit_length(), k2.bit_length()) - 1, -1, -1):
            R = self._double(R)
            b1 = (k1 >> i) & 1
            b2 = (k2 >> i) & 1
            if b1 and b2:
                R = self._add(R, GQ)
            elif b1:
                R = self._add(R, G)
            elif b2:
                R = self._add(R, Q)
        return R


P256 = Curve(
    'secp256r1',
    p=2 ** 256 - 2 ** 224 + 2 ** 192 + 2 ** 96 - 1,
    b=0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B,
    n=0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551,
    gx=0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
    gy=0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5,
    group_id=0x0017, oid='1.2.840.10045.3.1.7',
)
P384 = Curve(
    'secp384r1',
    p=2 ** 384 - 2 ** 128 - 2 ** 96 + 2 ** 32 - 1,
    b=0xB3312FA7E23EE7E4988E056BE3F82D19181D9C6EFE8141120314088F5013875AC656398D8A2ED19D2A85C8EDD3EC2AEF,
    n=0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFC7634D81F4372DDF581A0DB248B0A77AECEC196ACCC52973,
    gx=0xAA87CA22BE8B05378EB1C71EF320AD746E1D3B628BA79B9859F741E082542A385502F25DBF55296C3A545E3872760AB7,
    gy=0x3617DE4A96262C6F5D9E98BF9292DC29F8F41DBD289A147CE9DA3113B5F0B8C00A60B1CE1D7E819D7A431D7C90EA0E5F,
    group_id=0x0018, oid='1.3.132.0.34',
)
for _c in (P256, P384):
    assert _c.on_curve(_c.gx, _c.gy), f'{_c.name}: G не на кривой'
    assert _c._mul(_c.n, _c.gx, _c.gy)[2] == 0, f'{_c.name}: n·G ≠ ∞'
del _c

CURVES_BY_OID = (('1.2.840.10045.3.1.7', P256), ('1.3.132.0.34', P384))


def decode_point(curve: Curve, data: bytes):
    """Несжатая точка 04||x||y → (x, y) с проверкой «на кривой». Сжатые точки не принимаются (TLS 1.3)."""
    s = curve.size
    if len(data) != 1 + 2 * s or data[0] != 4:
        raise InvalidKey(f'{curve.name}: ожидалась несжатая точка {1 + 2 * s} байт')
    x = int.from_bytes(data[1:1 + s], 'big')
    y = int.from_bytes(data[1 + s:], 'big')
    if not curve.on_curve(x, y):
        raise InvalidKey(f'{curve.name}: точка не на кривой')
    return x, y


def encode_point(curve: Curve, x: int, y: int) -> bytes:
    s = curve.size
    return b'\x04' + x.to_bytes(s, 'big') + y.to_bytes(s, 'big')


def ecdh_keypair(curve: Curve, random_bytes):
    """random_bytes(n) → (секретный скаляр, открытый ключ 04||x||y). Отбор скаляра в [1, n-1]."""
    while True:
        d = int.from_bytes(random_bytes(curve.size), 'big')
        if 1 <= d < curve.n:
            break
    x, y = curve._to_affine(curve._mul(d, curve.gx, curve.gy))
    return d, encode_point(curve, x, y)


def ecdh_shared(curve: Curve, d: int, peer: bytes) -> bytes:
    x, y = decode_point(curve, peer)
    R = curve._to_affine(curve._mul(d, x, y))
    if R is None:
        raise InvalidKey(f'{curve.name}: общий секрет — бесконечность')
    return R[0].to_bytes(curve.size, 'big')


def decode_der_signature(sig: bytes):
    """ECDSA-Sig-Value ::= SEQUENCE { r INTEGER, s INTEGER } — строгий DER."""
    from ..x509.der import DERReader, DERError
    try:
        rd = DERReader(sig)
        seq = rd.read_sequence()
        rd.end()
        r = seq.read_integer()
        s = seq.read_integer()
        seq.end()
    except DERError as e:
        raise InvalidSignature(f'подпись ECDSA: неверный DER ({e})') from None
    return r, s


def ecdsa_verify(curve: Curve, pub: bytes, msg: bytes, r: int, s: int, hash_name: str, creature=None) -> None:
    """Проверить подпись (r, s) над сообщением; неверная — InvalidSignature."""
    own_creature(creature).stress(4000 if curve.size <= 32 else 9000, 'проверка ECDSA')
    n = curve.n
    if not (1 <= r < n and 1 <= s < n):
        raise InvalidSignature('подпись ECDSA: r или s вне диапазона')
    try:
        qx, qy = decode_point(curve, pub)
    except InvalidKey as e:
        raise InvalidSignature(f'открытый ключ ECDSA негоден: {e}') from None
    digest = hashlib.new(hash_name, msg).digest()
    e = int.from_bytes(digest, 'big')
    excess = len(digest) * 8 - n.bit_length()
    if excess > 0:
        e >>= excess
    w = pow(s, -1, n)
    u1 = e * w % n
    u2 = r * w % n
    R = curve._to_affine(curve._mul2(u1, u2, qx, qy))
    if R is None or R[0] % n != r:
        raise InvalidSignature('подпись ECDSA не сошлась')
