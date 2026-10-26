# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""HKDF-SHA256 (RFC 5869) на `hmac` стандартной библиотеки: из одного секрета — сколько угодно независимых ключей
по меткам `info`."""
import hashlib
import hmac

HASH_BYTES = 32
MAX_OUTPUT = 255 * HASH_BYTES


def extract(salt, ikm):
    """Шаг 1: псевдослучайный ключ. Пустая соль — нули длины хеша (RFC 5869 §2.2)."""
    return hmac.new(bytes(salt) or bytes(HASH_BYTES), bytes(ikm), hashlib.sha256).digest()


def expand(prk, info, length):
    """Шаг 2: `length` байт выхода по метке `info`; не больше 255 блоков хеша (RFC 5869 §2.3)."""
    if not 0 <= length <= MAX_OUTPUT:
        raise ValueError(f'выход HKDF-SHA256 — от 0 до {MAX_OUTPUT} байт, запрошено {length}')
    out, block, counter = bytearray(), b'', 1
    while len(out) < length:
        block = hmac.new(bytes(prk), block + bytes(info) + bytes((counter,)), hashlib.sha256).digest()
        out += block
        counter += 1
    return bytes(out[:length])


def hkdf(ikm, salt, info, length):
    return expand(extract(salt, ikm), info, length)
