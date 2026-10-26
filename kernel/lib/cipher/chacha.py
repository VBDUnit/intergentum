# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ChaCha20 (RFC 8439): ключ 32 байта, одноразовое число 12 байт, счётчик блоков — 32 бита.

Двадцать раундов (десять двойных) над шестнадцатью 32-битными словами; выход блока — сумма с начальным состоянием,
little-endian. Поток ключа длиннее 2³² блоков (256 ГиБ) на одном одноразовом числе не выдаётся: счётчик бы
повторился."""
import struct

KEY_BYTES = 32
NONCE_BYTES = 12
BLOCK_BYTES = 64
_CONSTANTS = (0x61707865, 0x3320646E, 0x79622D32, 0x6B206574)          # "expand 32-byte k"
_KEY = struct.Struct('<8I')
_NONCE = struct.Struct('<3I')
_BLOCK = struct.Struct('<16I')
_MASK = 0xFFFFFFFF


def _state(key, nonce):
    if len(key) != KEY_BYTES:
        raise ValueError(f'ключ ChaCha20 — {KEY_BYTES} байта, получено {len(key)}')
    if len(nonce) != NONCE_BYTES:
        raise ValueError(f'одноразовое число ChaCha20 — {NONCE_BYTES} байт, получено {len(nonce)}')
    return _CONSTANTS + _KEY.unpack(bytes(key)), _NONCE.unpack(bytes(nonce))


def _words(head, counter, nonce_words):
    x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11 = head
    x12 = counter
    x13, x14, x15 = nonce_words
    initial = (x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15)
    for _ in range(10):
        # столбцы
        x0 = (x0 + x4) & _MASK; x12 ^= x0; x12 = ((x12 << 16) | (x12 >> 16)) & _MASK
        x8 = (x8 + x12) & _MASK; x4 ^= x8; x4 = ((x4 << 12) | (x4 >> 20)) & _MASK
        x0 = (x0 + x4) & _MASK; x12 ^= x0; x12 = ((x12 << 8) | (x12 >> 24)) & _MASK
        x8 = (x8 + x12) & _MASK; x4 ^= x8; x4 = ((x4 << 7) | (x4 >> 25)) & _MASK
        x1 = (x1 + x5) & _MASK; x13 ^= x1; x13 = ((x13 << 16) | (x13 >> 16)) & _MASK
        x9 = (x9 + x13) & _MASK; x5 ^= x9; x5 = ((x5 << 12) | (x5 >> 20)) & _MASK
        x1 = (x1 + x5) & _MASK; x13 ^= x1; x13 = ((x13 << 8) | (x13 >> 24)) & _MASK
        x9 = (x9 + x13) & _MASK; x5 ^= x9; x5 = ((x5 << 7) | (x5 >> 25)) & _MASK
        x2 = (x2 + x6) & _MASK; x14 ^= x2; x14 = ((x14 << 16) | (x14 >> 16)) & _MASK
        x10 = (x10 + x14) & _MASK; x6 ^= x10; x6 = ((x6 << 12) | (x6 >> 20)) & _MASK
        x2 = (x2 + x6) & _MASK; x14 ^= x2; x14 = ((x14 << 8) | (x14 >> 24)) & _MASK
        x10 = (x10 + x14) & _MASK; x6 ^= x10; x6 = ((x6 << 7) | (x6 >> 25)) & _MASK
        x3 = (x3 + x7) & _MASK; x15 ^= x3; x15 = ((x15 << 16) | (x15 >> 16)) & _MASK
        x11 = (x11 + x15) & _MASK; x7 ^= x11; x7 = ((x7 << 12) | (x7 >> 20)) & _MASK
        x3 = (x3 + x7) & _MASK; x15 ^= x3; x15 = ((x15 << 8) | (x15 >> 24)) & _MASK
        x11 = (x11 + x15) & _MASK; x7 ^= x11; x7 = ((x7 << 7) | (x7 >> 25)) & _MASK
        # диагонали
        x0 = (x0 + x5) & _MASK; x15 ^= x0; x15 = ((x15 << 16) | (x15 >> 16)) & _MASK
        x10 = (x10 + x15) & _MASK; x5 ^= x10; x5 = ((x5 << 12) | (x5 >> 20)) & _MASK
        x0 = (x0 + x5) & _MASK; x15 ^= x0; x15 = ((x15 << 8) | (x15 >> 24)) & _MASK
        x10 = (x10 + x15) & _MASK; x5 ^= x10; x5 = ((x5 << 7) | (x5 >> 25)) & _MASK
        x1 = (x1 + x6) & _MASK; x12 ^= x1; x12 = ((x12 << 16) | (x12 >> 16)) & _MASK
        x11 = (x11 + x12) & _MASK; x6 ^= x11; x6 = ((x6 << 12) | (x6 >> 20)) & _MASK
        x1 = (x1 + x6) & _MASK; x12 ^= x1; x12 = ((x12 << 8) | (x12 >> 24)) & _MASK
        x11 = (x11 + x12) & _MASK; x6 ^= x11; x6 = ((x6 << 7) | (x6 >> 25)) & _MASK
        x2 = (x2 + x7) & _MASK; x13 ^= x2; x13 = ((x13 << 16) | (x13 >> 16)) & _MASK
        x8 = (x8 + x13) & _MASK; x7 ^= x8; x7 = ((x7 << 12) | (x7 >> 20)) & _MASK
        x2 = (x2 + x7) & _MASK; x13 ^= x2; x13 = ((x13 << 8) | (x13 >> 24)) & _MASK
        x8 = (x8 + x13) & _MASK; x7 ^= x8; x7 = ((x7 << 7) | (x7 >> 25)) & _MASK
        x3 = (x3 + x4) & _MASK; x14 ^= x3; x14 = ((x14 << 16) | (x14 >> 16)) & _MASK
        x9 = (x9 + x14) & _MASK; x4 ^= x9; x4 = ((x4 << 12) | (x4 >> 20)) & _MASK
        x3 = (x3 + x4) & _MASK; x14 ^= x3; x14 = ((x14 << 8) | (x14 >> 24)) & _MASK
        x9 = (x9 + x14) & _MASK; x4 ^= x9; x4 = ((x4 << 7) | (x4 >> 25)) & _MASK
    final = (x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15)
    return [(a + b) & _MASK for a, b in zip(final, initial)]


def block(key, counter, nonce):
    """Один блок 64 байта (RFC 8439 §2.3)."""
    head, nonce_words = _state(key, nonce)
    return _BLOCK.pack(*_words(head, counter & _MASK, nonce_words))


def keystream(key, nonce, length, *, counter=0):
    """Поток ключа длиной `length`, начиная с блока `counter` (RFC 8439 §2.4)."""
    if length < 0:
        raise ValueError(f'длина потока — не меньше нуля, получено {length}')
    head, nonce_words = _state(key, nonce)
    blocks = (length + BLOCK_BYTES - 1) // BLOCK_BYTES
    if counter < 0 or counter + blocks > _MASK + 1:
        raise ValueError('поток ChaCha20 длиннее 2³² блоков на одном одноразовом числе — счётчик бы повторился')
    out = bytearray()
    pack = _BLOCK.pack
    for index in range(blocks):
        out += pack(*_words(head, counter + index, nonce_words))
    return bytes(out[:length])
