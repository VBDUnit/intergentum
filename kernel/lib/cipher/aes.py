# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""AES (FIPS-197) — только шифрование: режиму счётчика расшифровка блока не нужна.

Таблицы строятся при импорте из арифметики поля GF(2⁸) (подход — из AES-ядра либы виртуального диска архитектора,
`modules/files/lib/vbdisk/aescore.py`; та либа не тронута). Раунд — на четырёх 32-битных словах и таблицах `Te0…Te3`
(SubBytes + ShiftRows + MixColumns одним поиском на байт): на чистом Python так в разы быстрее побайтового пути.

Поток ключа режима счётчика (NIST SP 800-38A): блок `i` — шифр от `(счётчик + i) mod 2¹²⁸`, big-endian."""
import struct

BLOCK_BYTES = 16
_ROUNDS = {16: 10, 24: 12, 32: 14}
_MASK_128 = (1 << 128) - 1
_WORDS = struct.Struct('>4I')


def _multiply(a, b):
    """Умножение в GF(2⁸) по модулю x⁸ + x⁴ + x³ + x + 1 (0x11B)."""
    product = 0
    for _ in range(8):
        if b & 1:
            product ^= a
        high = a & 0x80
        a = (a << 1) & 0xFF
        if high:
            a ^= 0x1B
        b >>= 1
    return product


def _build_tables():
    inverse = [0] * 256
    for a in range(1, 256):
        for b in range(1, 256):
            if _multiply(a, b) == 1:
                inverse[a] = b
                break
    sbox = []
    for a in range(256):
        x = s = inverse[a]
        for _ in range(4):
            x = ((x << 1) | (x >> 7)) & 0xFF
            s ^= x
        sbox.append(s ^ 0x63)
    te0, te1, te2, te3 = [], [], [], []
    for s in sbox:
        double, triple = _multiply(s, 2), _multiply(s, 3)
        te0.append((double << 24) | (s << 16) | (s << 8) | triple)
        te1.append((triple << 24) | (double << 16) | (s << 8) | s)
        te2.append((s << 24) | (triple << 16) | (double << 8) | s)
        te3.append((s << 24) | (s << 16) | (triple << 8) | double)
    return tuple(sbox), tuple(te0), tuple(te1), tuple(te2), tuple(te3)


_SBOX, _TE0, _TE1, _TE2, _TE3 = _build_tables()
_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)


def _sub_word(word):
    return ((_SBOX[word >> 24] << 24) | (_SBOX[(word >> 16) & 0xFF] << 16) | (_SBOX[(word >> 8) & 0xFF] << 8)
            | _SBOX[word & 0xFF])


def expand_key(key):
    """Расписание раундовых ключей → кортеж `(число раундов, слова)`; ключ — 16, 24 или 32 байта."""
    if not isinstance(key, (bytes, bytearray)) or len(key) not in _ROUNDS:
        raise ValueError(f'ключ AES — 16, 24 или 32 байта, получено {len(key) if hasattr(key, "__len__") else key!r}')
    rounds = _ROUNDS[len(key)]
    nk = len(key) // 4
    words = list(struct.unpack(f'>{nk}I', bytes(key)))
    for i in range(nk, 4 * (rounds + 1)):
        temp = words[i - 1]
        if i % nk == 0:
            temp = _sub_word(((temp << 8) | (temp >> 24)) & 0xFFFFFFFF) ^ (_RCON[i // nk - 1] << 24)
        elif nk > 6 and i % nk == 4:
            temp = _sub_word(temp)
        words.append(words[i - nk] ^ temp)
    return rounds, tuple(words)


def _encrypt_words(schedule, s0, s1, s2, s3):
    rounds, w = schedule
    te0, te1, te2, te3, sbox = _TE0, _TE1, _TE2, _TE3, _SBOX
    s0 ^= w[0]
    s1 ^= w[1]
    s2 ^= w[2]
    s3 ^= w[3]
    k = 4
    for _ in range(rounds - 1):
        t0 = te0[s0 >> 24] ^ te1[(s1 >> 16) & 0xFF] ^ te2[(s2 >> 8) & 0xFF] ^ te3[s3 & 0xFF] ^ w[k]
        t1 = te0[s1 >> 24] ^ te1[(s2 >> 16) & 0xFF] ^ te2[(s3 >> 8) & 0xFF] ^ te3[s0 & 0xFF] ^ w[k + 1]
        t2 = te0[s2 >> 24] ^ te1[(s3 >> 16) & 0xFF] ^ te2[(s0 >> 8) & 0xFF] ^ te3[s1 & 0xFF] ^ w[k + 2]
        t3 = te0[s3 >> 24] ^ te1[(s0 >> 16) & 0xFF] ^ te2[(s1 >> 8) & 0xFF] ^ te3[s2 & 0xFF] ^ w[k + 3]
        s0, s1, s2, s3 = t0, t1, t2, t3
        k += 4
    return (
        ((sbox[s0 >> 24] << 24) | (sbox[(s1 >> 16) & 0xFF] << 16) | (sbox[(s2 >> 8) & 0xFF] << 8)
         | sbox[s3 & 0xFF]) ^ w[k],
        ((sbox[s1 >> 24] << 24) | (sbox[(s2 >> 16) & 0xFF] << 16) | (sbox[(s3 >> 8) & 0xFF] << 8)
         | sbox[s0 & 0xFF]) ^ w[k + 1],
        ((sbox[s2 >> 24] << 24) | (sbox[(s3 >> 16) & 0xFF] << 16) | (sbox[(s0 >> 8) & 0xFF] << 8)
         | sbox[s1 & 0xFF]) ^ w[k + 2],
        ((sbox[s3 >> 24] << 24) | (sbox[(s0 >> 16) & 0xFF] << 16) | (sbox[(s1 >> 8) & 0xFF] << 8)
         | sbox[s2 & 0xFF]) ^ w[k + 3],
    )


def encrypt_block(schedule, block):
    """Зашифровать один блок 16 байт расписанием `expand_key`."""
    if len(block) != BLOCK_BYTES:
        raise ValueError(f'блок AES — {BLOCK_BYTES} байт, получено {len(block)}')
    return _WORDS.pack(*_encrypt_words(schedule, *_WORDS.unpack(bytes(block))))


def ctr_keystream(key, counter, length):
    """Поток ключа режима счётчика длиной `length`: ключ 16/24/32 байта, начальный счётчик — 16 байт."""
    if len(counter) != BLOCK_BYTES:
        raise ValueError(f'счётчик режима CTR — {BLOCK_BYTES} байт, получено {len(counter)}')
    if length < 0:
        raise ValueError(f'длина потока — не меньше нуля, получено {length}')
    schedule = expand_key(key)
    value = int.from_bytes(counter, 'big')
    out = bytearray()
    pack = _WORDS.pack
    for _ in range((length + BLOCK_BYTES - 1) // BLOCK_BYTES):
        out += pack(*_encrypt_words(schedule, value >> 96, (value >> 64) & 0xFFFFFFFF, (value >> 32) & 0xFFFFFFFF,
                                    value & 0xFFFFFFFF))
        value = (value + 1) & _MASK_128
    return bytes(out[:length])
