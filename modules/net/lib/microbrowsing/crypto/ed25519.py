# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проверка подписи Ed25519 (RFC 8032 §5.1.7). Расширенные координаты (X, Y, Z, T)."""

import hashlib

from ..veg import own_creature
from .errors import InvalidSignature

__all__ = ['ed25519_verify']

_P = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P
_SQRT_M1 = pow(2, (_P - 1) // 4, _P)


def _recover_x(y: int, sign: int):
    if y >= _P:
        return None
    x2 = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P:
        x = x * _SQRT_M1 % _P
    if (x * x - x2) % _P:
        return None
    if (x & 1) != sign:
        x = _P - x
    return x


def _decode(s: bytes):
    if len(s) != 32:
        return None
    y = int.from_bytes(s, 'little')
    sign = y >> 255
    y &= (1 << 255) - 1
    x = _recover_x(y, sign)
    if x is None:
        return None
    return (x, y, 1, x * y % _P)


def _add(P, Q):
    p = _P
    A = (P[1] - P[0]) * (Q[1] - Q[0]) % p
    B = (P[1] + P[0]) * (Q[1] + Q[0]) % p
    C = 2 * P[3] * Q[3] * _D % p
    D = 2 * P[2] * Q[2] % p
    E, F, G, H = B - A, D - C, D + C, B + A
    return (E * F % p, G * H % p, F * G % p, E * H % p)


def _mul(k, P):
    Q = (0, 1, 1, 0)
    while k:
        if k & 1:
            Q = _add(Q, P)
        P = _add(P, P)
        k >>= 1
    return Q


def _encode(P):
    zi = pow(P[2], _P - 2, _P)
    x = P[0] * zi % _P
    y = P[1] * zi % _P
    return (y | ((x & 1) << 255)).to_bytes(32, 'little')


_IDENTITY = (1).to_bytes(32, 'little')
_GY = 4 * pow(5, _P - 2, _P) % _P
_G = (_recover_x(_GY, 0), _GY, 1, _recover_x(_GY, 0) * _GY % _P)


def ed25519_verify(pub: bytes, msg: bytes, sig: bytes, creature=None) -> None:
    own_creature(creature).stress(30000, 'проверка Ed25519')
    if len(sig) != 64 or len(pub) != 32:
        raise InvalidSignature('Ed25519: подпись 64 байта, ключ 32 байта')
    A = _decode(pub)
    if A is None:
        raise InvalidSignature('Ed25519: негодный открытый ключ')
    if _encode(_mul(8, A)) == _IDENTITY or _encode(_mul(_L, A)) != _IDENTITY:
        raise InvalidSignature('Ed25519: открытый ключ не из подгруппы простого порядка')
    R_bytes = sig[:32]
    if _decode(R_bytes) is None:
        raise InvalidSignature('Ed25519: негодная точка R')
    s = int.from_bytes(sig[32:], 'little')
    if s >= _L:
        raise InvalidSignature('Ed25519: S вне диапазона')
    k = int.from_bytes(hashlib.sha512(R_bytes + pub + msg).digest(), 'little') % _L
    neg_A = ((-A[0]) % _P, A[1], A[2], (-A[3]) % _P)
    if _encode(_add(_mul(s, _G), _mul(k, neg_A))) != R_bytes:
        raise InvalidSignature('подпись Ed25519 не сошлась')
