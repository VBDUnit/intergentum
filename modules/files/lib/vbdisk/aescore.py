# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
AES (FIPS-197) — ядро, вкопированное из microcrypto.py заказчика (его код, его
лицензия — лицензионно чисто). Гомеостаз-обвязка снята; оставлен тонкий шов
`budget=None`: если однажды через эти функции пойдёт недоверенный объём, бюджет
можно прокинуть снаружи, не переписывая. В нашем использовании (свои кластеры/
дампы) budget всегда None, гомеостаз не срабатывает.

Содержит: GF(2^8), построение таблиц S-box, key schedule, блочные enc/dec,
режимы ECB/CBC, снятие PKCS#7. Поверх (в crypto.py) достраиваются CTR и MAC.
"""

from .errors import CryptoError


def _gf_mul(a, b):
    """Умножение в GF(2^8) по модулю 0x11B (для построения таблиц на импорте)."""
    p = 0
    for _ in range(8):
        if b & 1:
            p ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return p


def _build_aes_tables():
    inv = [0] * 256
    for a in range(1, 256):
        for b in range(1, 256):
            if _gf_mul(a, b) == 1:
                inv[a] = b
                break

    def affine(x):
        s = x
        for _ in range(4):
            x = ((x << 1) | (x >> 7)) & 0xFF
            s ^= x
        return (s ^ 0x63) & 0xFF

    sbox = bytes(affine(inv[a]) for a in range(256))
    inv_sbox = bytearray(256)
    for i, v in enumerate(sbox):
        inv_sbox[v] = i
    mul = {m: bytes(_gf_mul(m, a) for a in range(256))
           for m in (2, 3, 9, 11, 13, 14)}
    return sbox, bytes(inv_sbox), mul


_SBOX, _INV_SBOX, _MUL = _build_aes_tables()
_M2, _M3 = _MUL[2], _MUL[3]
_M9, _M11, _M13, _M14 = _MUL[9], _MUL[11], _MUL[13], _MUL[14]
_SHIFT = (0, 5, 10, 15, 4, 9, 14, 3, 8, 13, 2, 7, 12, 1, 6, 11)   # ShiftRows
_INV_SHIFT = tuple(_SHIFT.index(i) for i in range(16))
_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36,
         0x6C, 0xD8, 0xAB, 0x4D)


def aes_key_schedule(key):
    """Раундовые ключи (Nr+1 по 16 байт) из ключа 16/24/32 байта."""
    if len(key) not in (16, 24, 32):
        raise CryptoError("AES key must be 16, 24 or 32 bytes")
    nk = len(key) // 4
    nr = {4: 10, 6: 12, 8: 14}[nk]
    words = [list(key[4 * i:4 * i + 4]) for i in range(nk)]
    for i in range(nk, 4 * (nr + 1)):
        t = list(words[i - 1])
        if i % nk == 0:
            t = t[1:] + t[:1]
            t = [_SBOX[b] for b in t]
            t[0] ^= _RCON[i // nk - 1]
        elif nk > 6 and i % nk == 4:
            t = [_SBOX[b] for b in t]
        words.append([words[i - nk][j] ^ t[j] for j in range(4)])
    rks = []
    for r in range(nr + 1):
        rk = bytearray()
        for c in range(4):
            rk += bytes(words[4 * r + c])
        rks.append(bytes(rk))
    return rks, nr


def _xor16(a, b):
    return (int.from_bytes(a, "big") ^ int.from_bytes(b, "big")).to_bytes(16, "big")


def _mix_columns(s):
    o = bytearray(16)
    for c in range(0, 16, 4):
        a0, a1, a2, a3 = s[c], s[c + 1], s[c + 2], s[c + 3]
        o[c] = _M2[a0] ^ _M3[a1] ^ a2 ^ a3
        o[c + 1] = a0 ^ _M2[a1] ^ _M3[a2] ^ a3
        o[c + 2] = a0 ^ a1 ^ _M2[a2] ^ _M3[a3]
        o[c + 3] = _M3[a0] ^ a1 ^ a2 ^ _M2[a3]
    return bytes(o)


def _inv_mix_columns(s):
    o = bytearray(16)
    for c in range(0, 16, 4):
        a0, a1, a2, a3 = s[c], s[c + 1], s[c + 2], s[c + 3]
        o[c] = _M14[a0] ^ _M11[a1] ^ _M13[a2] ^ _M9[a3]
        o[c + 1] = _M9[a0] ^ _M14[a1] ^ _M11[a2] ^ _M13[a3]
        o[c + 2] = _M13[a0] ^ _M9[a1] ^ _M14[a2] ^ _M11[a3]
        o[c + 3] = _M11[a0] ^ _M13[a1] ^ _M9[a2] ^ _M14[a3]
    return bytes(o)


def aes_encrypt_block(state, rks, nr):
    s = _xor16(state, rks[0])
    for r in range(1, nr):
        s = s.translate(_SBOX)
        s = bytes(s[i] for i in _SHIFT)
        s = _mix_columns(s)
        s = _xor16(s, rks[r])
    s = s.translate(_SBOX)
    s = bytes(s[i] for i in _SHIFT)
    return _xor16(s, rks[nr])


def aes_decrypt_block(state, rks, nr):
    s = _xor16(state, rks[nr])
    for r in range(nr - 1, 0, -1):
        s = bytes(s[i] for i in _INV_SHIFT)
        s = s.translate(_INV_SBOX)
        s = _xor16(s, rks[r])
        s = _inv_mix_columns(s)
    s = bytes(s[i] for i in _INV_SHIFT)
    s = s.translate(_INV_SBOX)
    return _xor16(s, rks[0])


def _crypto_pre(budget, key, data):
    """Тонкий шов гомеостаза: при budget=None — no-op (наш случай)."""
    if budget is None:
        return False
    budget.stress(1)
    budget.charge(len(data))
    budget.stress(1 + (len(key) >> 2))
    budget.stress(1 + (len(data) >> 4))
    return True


def aes_ecb_encrypt(key, data, budget=None):
    if len(data) % 16:
        raise CryptoError("AES-ECB: data length must be multiple of 16")
    charged = _crypto_pre(budget, key, data)
    rks, nr = aes_key_schedule(key)
    out = bytearray()
    for i in range(0, len(data), 16):
        out += aes_encrypt_block(data[i:i + 16], rks, nr)
    if charged:
        budget.release(len(data))
    return bytes(out)


def aes_ecb_decrypt(key, data, budget=None):
    if len(data) % 16:
        raise CryptoError("AES-ECB: data length must be multiple of 16")
    charged = _crypto_pre(budget, key, data)
    rks, nr = aes_key_schedule(key)
    out = bytearray()
    for i in range(0, len(data), 16):
        out += aes_decrypt_block(data[i:i + 16], rks, nr)
    if charged:
        budget.release(len(data))
    return bytes(out)


def aes_cbc_encrypt(key, iv, data, budget=None):
    if len(data) % 16:
        raise CryptoError("AES-CBC: data length must be multiple of 16")
    charged = _crypto_pre(budget, key, data)
    rks, nr = aes_key_schedule(key)
    out = bytearray()
    prev = iv
    for i in range(0, len(data), 16):
        prev = aes_encrypt_block(_xor16(data[i:i + 16], prev), rks, nr)
        out += prev
    if charged:
        budget.release(len(data))
    return bytes(out)


def aes_cbc_decrypt(key, iv, data, budget=None):
    if len(data) % 16:
        raise CryptoError("AES-CBC: data length must be multiple of 16")
    charged = _crypto_pre(budget, key, data)
    rks, nr = aes_key_schedule(key)
    out = bytearray()
    prev = iv
    for i in range(0, len(data), 16):
        blk = data[i:i + 16]
        out += _xor16(aes_decrypt_block(blk, rks, nr), prev)
        prev = blk
    if charged:
        budget.release(len(data))
    return bytes(out)


def pkcs7_strip(data, block=16):
    """Снять PKCS#7-паддинг. Кривой паддинг -> вернуть как есть."""
    if not data or len(data) % block:
        return data
    pad = data[-1]
    if 1 <= pad <= block and data[-pad:] == bytes([pad]) * pad:
        return data[:-pad]
    return data
