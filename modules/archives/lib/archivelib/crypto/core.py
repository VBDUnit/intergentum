# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.crypto.core — AES на чистом Python (FIPS-197): ключи 128/192/256,
режимы CBC (расшифровка) и CTR.

Таблицы (S-блок, обратный S-блок, умножения в GF(2^8)) строятся при импорте из
определения поля, а не переписываются константами. Раунд считается словами по
32 бита: SubBytes, ShiftRows и MixColumns сведены в четыре таблицы слов (прямые
и обратные), расшифровка — эквивалентным обратным шифром FIPS-197 5.3.5.
Проверено векторами FIPS-197 и SP 800-38A.

Организм передаётся параметром `budget` — подходит любой объект с stress /
charge / release (Creature).
"""

import struct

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
_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36,
         0x6C, 0xD8, 0xAB, 0x4D)


def _word_tables(box, coeffs):
    """Четыре таблицы слов для раунда: SubBytes (или обратный) вместе с
    MixColumns (или обратным). Байт строки r, прошедший S-блок, даёт столбцу
    вклад coeffs, повёрнутый на r байт вправо; старший байт слова — строка 0."""
    m = [_MUL.get(c) for c in coeffs]
    t0 = []
    for x in range(256):
        v = box[x]
        w = 0
        for k in range(4):
            w = (w << 8) | (v if m[k] is None else m[k][v])
        t0.append(w)
    tabs = [tuple(t0)]
    for r in range(1, 4):
        tabs.append(tuple(((w >> (8 * r)) | (w << (32 - 8 * r))) & 0xFFFFFFFF for w in t0))
    return tabs


# прямой раунд: столбец MixColumns (2, 1, 1, 3) от S(x); обратный — (14, 9, 13, 11)
# от S^-1(x) (эквивалентный обратный шифр FIPS-197 5.3.5)
_TE0, _TE1, _TE2, _TE3 = _word_tables(_SBOX, (2, None, None, 3))
_TD0, _TD1, _TD2, _TD3 = _word_tables(_INV_SBOX, (14, 9, 13, 11))
_S4 = tuple(_SBOX)
_IS4 = tuple(_INV_SBOX)


def _aes_key_words(key):
    """Расширение ключа (FIPS-197 5.2): слова раундовых ключей, Nr."""
    if len(key) not in (16, 24, 32):
        raise CorruptArchive("AES key must be 16, 24 or 32 bytes")
    nk = len(key) // 4
    nr = {4: 10, 6: 12, 8: 14}[nk]
    w = [int.from_bytes(key[4 * i:4 * i + 4], "big") for i in range(nk)]
    S = _S4
    for i in range(nk, 4 * (nr + 1)):
        t = w[i - 1]
        if i % nk == 0:
            t = ((t << 8) | (t >> 24)) & 0xFFFFFFFF
            t = (S[t >> 24] << 24) | (S[(t >> 16) & 255] << 16) | (S[(t >> 8) & 255] << 8) | S[t & 255]
            t ^= _RCON[i // nk - 1] << 24
        elif nk > 6 and i % nk == 4:
            t = (S[t >> 24] << 24) | (S[(t >> 16) & 255] << 16) | (S[(t >> 8) & 255] << 8) | S[t & 255]
        w.append(w[i - nk] ^ t)
    return w, nr


def _aes_key_schedule(key):
    """Раундовые ключи (Nr+1 по 16 байт) из ключа 16/24/32 байта."""
    w, nr = _aes_key_words(key)
    return [b"".join(x.to_bytes(4, "big") for x in w[4 * r:4 * r + 4])
            for r in range(nr + 1)], nr


def _enc_words(key):
    w, nr = _aes_key_words(key)
    return tuple(w), nr


def _dec_words(key):
    """Раундовые ключи обратного шифра в эквивалентной форме: порядок раундов
    обратный, ключи средних раундов пропущены через InvMixColumns."""
    w, nr = _aes_key_words(key)
    S = _S4
    out = list(w[4 * nr:4 * nr + 4])
    for r in range(nr - 1, 0, -1):
        for x in w[4 * r:4 * r + 4]:
            # InvMixColumns(x) = Td(S(x)): S в таблице снимается S^-1
            out.append(_TD0[S[x >> 24]] ^ _TD1[S[(x >> 16) & 255]]
                       ^ _TD2[S[(x >> 8) & 255]] ^ _TD3[S[x & 255]])
    out.extend(w[0:4])
    return tuple(out), nr


def _encrypt_words(s0, s1, s2, s3, rk, nr):
    T0, T1, T2, T3 = _TE0, _TE1, _TE2, _TE3
    s0 ^= rk[0]
    s1 ^= rk[1]
    s2 ^= rk[2]
    s3 ^= rk[3]
    k = 4
    for _ in range(nr - 1):
        t0 = T0[s0 >> 24] ^ T1[(s1 >> 16) & 255] ^ T2[(s2 >> 8) & 255] ^ T3[s3 & 255] ^ rk[k]
        t1 = T0[s1 >> 24] ^ T1[(s2 >> 16) & 255] ^ T2[(s3 >> 8) & 255] ^ T3[s0 & 255] ^ rk[k + 1]
        t2 = T0[s2 >> 24] ^ T1[(s3 >> 16) & 255] ^ T2[(s0 >> 8) & 255] ^ T3[s1 & 255] ^ rk[k + 2]
        t3 = T0[s3 >> 24] ^ T1[(s0 >> 16) & 255] ^ T2[(s1 >> 8) & 255] ^ T3[s2 & 255] ^ rk[k + 3]
        s0, s1, s2, s3 = t0, t1, t2, t3
        k += 4
    S = _S4
    return ((S[s0 >> 24] << 24 | S[(s1 >> 16) & 255] << 16 | S[(s2 >> 8) & 255] << 8 | S[s3 & 255]) ^ rk[k],
            (S[s1 >> 24] << 24 | S[(s2 >> 16) & 255] << 16 | S[(s3 >> 8) & 255] << 8 | S[s0 & 255]) ^ rk[k + 1],
            (S[s2 >> 24] << 24 | S[(s3 >> 16) & 255] << 16 | S[(s0 >> 8) & 255] << 8 | S[s1 & 255]) ^ rk[k + 2],
            (S[s3 >> 24] << 24 | S[(s0 >> 16) & 255] << 16 | S[(s1 >> 8) & 255] << 8 | S[s2 & 255]) ^ rk[k + 3])


def _aes_encrypt_block(state, rks, nr):
    """Один блок (16 байт) по раундовым ключам из _aes_key_schedule."""
    w = []
    for rk in rks:
        w.extend(int.from_bytes(rk[i:i + 4], "big") for i in range(0, 16, 4))
    s = [int.from_bytes(state[i:i + 4], "big") for i in range(0, 16, 4)]
    return b"".join(x.to_bytes(4, "big") for x in _encrypt_words(*s, tuple(w), nr))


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


# сколько блоков распаковывать в слова за раз: порция, а не весь вход
_CBC_RUN = 4096


def aes_cbc_decrypt(key, iv, data, budget=None):
    if len(data) % 16:
        raise CorruptArchive("AES-CBC: data length must be multiple of 16")
    budget = _crypto_pre(budget, key, data)
    rk, nr = _dec_words(key)
    T0, T1, T2, T3 = _TD0, _TD1, _TD2, _TD3
    IS = _IS4
    # ключи средних раундов четвёрками: цикл раундов без счёта индексов
    mid = [rk[4 * r:4 * r + 4] for r in range(1, nr)]
    k0, k1, k2, k3 = rk[0:4]
    f0, f1, f2, f3 = rk[4 * nr:4 * nr + 4]
    p0, p1, p2, p3 = struct.unpack(">4I", bytes(iv))
    out = bytearray()
    data = memoryview(bytes(data))
    total = len(data) // 16
    pos = 0
    while pos < total:
        n = min(_CBC_RUN, total - pos)
        words = struct.unpack_from(">%dI" % (4 * n), data, 16 * pos)
        res = [0] * (4 * n)
        for j in range(0, 4 * n, 4):
            c0, c1, c2, c3 = words[j], words[j + 1], words[j + 2], words[j + 3]
            s0 = c0 ^ k0
            s1 = c1 ^ k1
            s2 = c2 ^ k2
            s3 = c3 ^ k3
            for r0, r1, r2, r3 in mid:
                s0, s1, s2, s3 = (
                    T0[s0 >> 24] ^ T1[(s3 >> 16) & 255] ^ T2[(s2 >> 8) & 255] ^ T3[s1 & 255] ^ r0,
                    T0[s1 >> 24] ^ T1[(s0 >> 16) & 255] ^ T2[(s3 >> 8) & 255] ^ T3[s2 & 255] ^ r1,
                    T0[s2 >> 24] ^ T1[(s1 >> 16) & 255] ^ T2[(s0 >> 8) & 255] ^ T3[s3 & 255] ^ r2,
                    T0[s3 >> 24] ^ T1[(s2 >> 16) & 255] ^ T2[(s1 >> 8) & 255] ^ T3[s0 & 255] ^ r3)
            res[j] = (IS[s0 >> 24] << 24 | IS[(s3 >> 16) & 255] << 16
                      | IS[(s2 >> 8) & 255] << 8 | IS[s1 & 255]) ^ f0 ^ p0
            res[j + 1] = (IS[s1 >> 24] << 24 | IS[(s0 >> 16) & 255] << 16
                          | IS[(s3 >> 8) & 255] << 8 | IS[s2 & 255]) ^ f1 ^ p1
            res[j + 2] = (IS[s2 >> 24] << 24 | IS[(s1 >> 16) & 255] << 16
                          | IS[(s0 >> 8) & 255] << 8 | IS[s3 & 255]) ^ f2 ^ p2
            res[j + 3] = (IS[s3 >> 24] << 24 | IS[(s2 >> 16) & 255] << 16
                          | IS[(s1 >> 8) & 255] << 8 | IS[s0 & 255]) ^ f3 ^ p3
            p0, p1, p2, p3 = c0, c1, c2, c3
        out += struct.pack(">%dI" % (4 * n), *res)
        pos += n
    budget.release(len(data))
    return bytes(out)


def aes_ctr(key, data, nonce_counter_bytes, budget=None, counter_le=False):
    """AES-CTR (симметричен: enc==dec). Шифрует поток XOR'ом с потоком блоков
    E(counter). WinZip-AES использует CTR с 16-байтным счётчиком LE, начиная с 1.

    nonce_counter_bytes — начальные 16 байт счётчика. counter_le=True для WinZip
    (little-endian инкремент младших байт).
    """
    budget = _crypto_pre(budget, key, data)
    rk, nr = _enc_words(key)
    order = "little" if counter_le else "big"
    ctr = int.from_bytes(bytes(nonce_counter_bytes), order)
    mask = (1 << 128) - 1
    n = len(data)
    stream = bytearray()
    for _ in range((n + 15) // 16):
        cb = ctr.to_bytes(16, order)
        ks = _encrypt_words(*struct.unpack(">4I", cb), rk, nr)
        stream += struct.pack(">4I", *ks)
        ctr = (ctr + 1) & mask
    out = (int.from_bytes(bytes(data), "big") ^ int.from_bytes(bytes(stream[:n]), "big")).to_bytes(n, "big") if n else b""
    budget.release(len(data))
    return out
