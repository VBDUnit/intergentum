# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""X25519 (RFC 7748 §5): лесенка Монтгомери на целых Python."""

from .errors import InvalidKey

__all__ = ['x25519', 'x25519_public', 'X25519_BASE']

_P = 2 ** 255 - 19
_A24 = 121665
X25519_BASE = (9).to_bytes(32, 'little')


def _clamp(k: bytes) -> int:
    b = bytearray(k)
    b[0] &= 248
    b[31] &= 127
    b[31] |= 64
    return int.from_bytes(b, 'little')


def x25519(scalar: bytes, u: bytes) -> bytes:
    """Скалярное умножение. Нулевой результат (точка малого порядка) — InvalidKey (RFC 8446 §7.4.2)."""
    if len(scalar) != 32 or len(u) != 32:
        raise InvalidKey('X25519: скаляр и точка — по 32 байта')
    k = _clamp(scalar)
    x1 = int.from_bytes(u, 'little') & ((1 << 255) - 1)
    p = _P
    x2, z2, x3, z3 = 1, 0, x1, 1
    swap = 0
    for t in range(254, -1, -1):
        kt = (k >> t) & 1
        if swap ^ kt:
            x2, x3 = x3, x2
            z2, z3 = z3, z2
        swap = kt
        a = x2 + z2
        aa = a * a % p
        b = x2 - z2
        bb = b * b % p
        e = aa - bb
        c = x3 + z3
        d = x3 - z3
        da = d * a % p
        cb = c * b % p
        x3 = (da + cb) ** 2 % p
        z3 = x1 * (da - cb) ** 2 % p
        x2 = aa * bb % p
        z2 = e * (aa + _A24 * e) % p
    if swap:
        x2, z2 = x3, z3
    res = x2 * pow(z2, p - 2, p) % p
    out = res.to_bytes(32, 'little')
    if res == 0:
        raise InvalidKey('X25519: общий секрет нулевой (точка малого порядка)')
    return out


def x25519_public(scalar: bytes) -> bytes:
    return x25519(scalar, X25519_BASE)
