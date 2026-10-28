# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.crypto.core — AES на чистом Python (FIPS-197): ключи 128/192/256,
режимы CBC (расшифровка) и CTR.

Таблицы (S-блок, обратный S-блок, умножения в GF(2^8)) строятся при импорте из
определения поля, а не переписываются константами. Проверено векторами FIPS-197
и SP 800-38A.

Организм передаётся параметром `budget` — подходит любой объект с stress /
charge / release (Creature).
"""

from ..exceptions import CorruptArchive
from ..veg import own_creature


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


def _aes_key_schedule(key):
    """Раундовые ключи (Nr+1 по 16 байт) из ключа 16/24/32 байта."""
    if len(key) not in (16, 24, 32):
        raise CorruptArchive("AES key must be 16, 24 or 32 bytes")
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


def _aes_encrypt_block(state, rks, nr):
    s = _xor16(state, rks[0])
    for r in range(1, nr):
        s = s.translate(_SBOX)
        s = bytes(s[i] for i in _SHIFT)
        s = _mix_columns(s)
        s = _xor16(s, rks[r])
    s = s.translate(_SBOX)
    s = bytes(s[i] for i in _SHIFT)
    return _xor16(s, rks[nr])


def _aes_decrypt_block(state, rks, nr):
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
    """Общий вход режима: единица за вызов, кортизол под выход, вес ключа и
    всего цикла наперёд. Вернуть организм, против которого заряжено (без
    переданного — свой); кортизол отпускается в конце режима."""
    budget = own_creature(budget)
    budget.stress(1)                              # даже пустой вход стоит >= 1
    budget.charge(len(data))                      # буфер выхода
    budget.stress(1 + (len(key) >> 2))            # расписание ключей
    budget.stress(1 + (len(data) >> 4))           # весь цикл наперёд, одна проверка
    return budget


def aes_cbc_decrypt(key, iv, data, budget=None):
    if len(data) % 16:
        raise CorruptArchive("AES-CBC: data length must be multiple of 16")
    budget = _crypto_pre(budget, key, data)
    rks, nr = _aes_key_schedule(key)
    out = bytearray()
    prev = iv
    for i in range(0, len(data), 16):
        blk = data[i:i + 16]
        out += _xor16(_aes_decrypt_block(blk, rks, nr), prev)
        prev = blk
    budget.release(len(data))
    return bytes(out)


def aes_ctr(key, data, nonce_counter_bytes, budget=None, counter_le=False):
    """AES-CTR (симметричен: enc==dec). Шифрует поток XOR'ом с потоком блоков
    E(counter). WinZip-AES использует CTR с 16-байтным счётчиком LE, начиная с 1.

    nonce_counter_bytes — начальные 16 байт счётчика. counter_le=True для WinZip
    (little-endian инкремент младших байт).
    """
    budget = _crypto_pre(budget, key, data)
    rks, nr = _aes_key_schedule(key)
    out = bytearray()
    counter = bytearray(nonce_counter_bytes)
    for i in range(0, len(data), 16):
        keystream = _aes_encrypt_block(bytes(counter), rks, nr)
        block = data[i:i + 16]
        out += bytes(b ^ keystream[j] for j, b in enumerate(block))
        # инкремент счётчика
        if counter_le:
            for k in range(16):
                counter[k] = (counter[k] + 1) & 0xFF
                if counter[k]:
                    break
        else:
            for k in range(15, -1, -1):
                counter[k] = (counter[k] + 1) & 0xFF
                if counter[k]:
                    break
    budget.release(len(data))
    return bytes(out[:len(data)])
