# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""AES-GCM (NIST SP 800-38D) с 96-битным nonce и 128-битным тегом — как в TLS.

GHASH: элементы GF(2^128) — 128-битные целые, старший бит целого — коэффициент при x^0 (порядок
битов GCM). Умножение на H — по 16 таблицам на 256 значений: T_i[b] = (байт b на позиции i) · H.
Таблицы строятся на каждый ключ (≈4096 XOR) и живут в объекте шифра.
"""

import hmac

from .aes import AES
from .errors import InvalidTag

__all__ = ['AESGCM']

_R = 0xE1 << 120


def _ghash_tables(h: int) -> tuple:
    p = [0] * 128  # p[k] = x^k · H
    v = h
    for k in range(128):
        p[k] = v
        v = (v >> 1) ^ _R if v & 1 else v >> 1
    tables = []
    for i in range(16):
        t = [0] * 256
        for b in range(1, 256):
            low = b & -b
            j = low.bit_length() - 1
            t[b] = t[b ^ low] ^ p[8 * i + 7 - j]
        tables.append(tuple(t))
    return tuple(tables)


class AESGCM:
    """AEAD AES-GCM. encrypt/decrypt принимают и отдают ciphertext||tag."""

    __slots__ = ('_aes', '_t')

    def __init__(self, key: bytes):
        self._aes = AES(key)
        h = int.from_bytes(self._aes.encrypt_block(b'\0' * 16), 'big')
        self._t = _ghash_tables(h)

    def _ghash(self, aad: bytes, ct: bytes) -> int:
        (T0, T1, T2, T3, T4, T5, T6, T7, T8, T9, T10, T11, T12, T13, T14, T15) = self._t
        y = 0
        fb = int.from_bytes
        for data in (aad, ct):
            n = len(data)
            full = n - n % 16
            for i in range(0, full, 16):
                b = (y ^ fb(data[i:i + 16], 'big')).to_bytes(16, 'big')
                y = (T0[b[0]] ^ T1[b[1]] ^ T2[b[2]] ^ T3[b[3]] ^ T4[b[4]] ^ T5[b[5]] ^ T6[b[6]] ^ T7[b[7]] ^
                     T8[b[8]] ^ T9[b[9]] ^ T10[b[10]] ^ T11[b[11]] ^ T12[b[12]] ^ T13[b[13]] ^ T14[b[14]] ^
                     T15[b[15]])
            if full != n:
                b = (y ^ fb(data[full:].ljust(16, b'\0'), 'big')).to_bytes(16, 'big')
                y = 0
                for i in range(16):
                    y ^= self._t[i][b[i]]
        b = (y ^ ((len(aad) * 8) << 64 | (len(ct) * 8))).to_bytes(16, 'big')
        y = 0
        for i in range(16):
            y ^= self._t[i][b[i]]
        return y

    def _xor_stream(self, nonce: bytes, data: bytes) -> bytes:
        n = len(data)
        if not n:
            return b''
        out = []
        ctr = 2
        step = 4096 * 16
        for off in range(0, n, step):
            chunk = data[off:off + step]
            nb = (len(chunk) + 15) // 16
            ks = self._aes.ctr_keystream(nonce, ctr & 0xFFFFFFFF, nb)
            ctr += nb
            m = len(chunk)
            out.append((int.from_bytes(chunk, 'big') ^ int.from_bytes(ks[:m], 'big')).to_bytes(m, 'big'))
        return b''.join(out)

    def _tag(self, nonce: bytes, aad: bytes, ct: bytes) -> bytes:
        s = self._ghash(aad, ct)
        ek = int.from_bytes(self._aes.ctr_keystream(nonce, 1, 1), 'big')
        return (s ^ ek).to_bytes(16, 'big')

    def encrypt(self, nonce: bytes, plaintext: bytes, aad: bytes = b'') -> bytes:
        if len(nonce) != 12:
            raise ValueError('nonce AES-GCM — 12 байт')
        if len(plaintext) > (1 << 36) - 32:
            raise ValueError('сообщение слишком длинное для GCM')
        ct = self._xor_stream(nonce, plaintext)
        return ct + self._tag(nonce, aad, ct)

    def decrypt(self, nonce: bytes, data: bytes, aad: bytes = b'') -> bytes:
        if len(nonce) != 12:
            raise ValueError('nonce AES-GCM — 12 байт')
        if len(data) < 16:
            raise InvalidTag('AES-GCM: данные короче тега')
        ct, tag = data[:-16], data[-16:]
        if not hmac.compare_digest(self._tag(nonce, aad, ct), tag):
            raise InvalidTag('AES-GCM: тег не совпал')
        return self._xor_stream(nonce, ct)
