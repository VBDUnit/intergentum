# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Встроенные бинарные данные: свой base85 + zlib + проверка SHA-256 (§4.2 ТЗ).

Алфавит — 85 печатных символов ASCII без кавычек и обратной косой черты, чтобы строку можно было
вставить в исходник как есть. 4 байта → 5 символов (старший разряд первым); хвост дополняется
нулями, лишние байты отрезаются по длине, записанной рядом.
"""

import hashlib
import zlib

from ._const import FrozenMap

__all__ = ['ALPHABET', 'encode85', 'decode85', 'unpack_blob']

ALPHABET = ''.join(chr(c) for c in range(0x21, 0x7F) if chr(c) not in '"\'\\')[:85]
_INDEX = FrozenMap((ch, i) for i, ch in enumerate(ALPHABET))


def encode85(data: bytes) -> str:
    """Закодировать байты в текст (нужен генератору таблиц)."""
    pad = (-len(data)) % 4
    data = data + b'\0' * pad
    out = []
    for i in range(0, len(data), 4):
        v = int.from_bytes(data[i:i + 4], 'big')
        chunk = []
        for _ in range(5):
            v, r = divmod(v, 85)
            chunk.append(ALPHABET[r])
        out.append(''.join(reversed(chunk)))
    return ''.join(out)


def decode85(text: str, length: int) -> bytes:
    """Раскодировать текст; length — длина исходных байт."""
    text = ''.join(text.split())
    if len(text) % 5:
        raise ValueError('встроенные данные повреждены: длина текста не кратна 5')
    out = bytearray()
    idx = _INDEX
    for i in range(0, len(text), 5):
        v = 0
        for ch in text[i:i + 5]:
            v = v * 85 + idx[ch]
        if v >= 1 << 32:
            raise ValueError('встроенные данные повреждены: группа вне диапазона')
        out += v.to_bytes(4, 'big')
    if length > len(out):
        raise ValueError('встроенные данные повреждены: текст короче объявленного')
    return bytes(out[:length])


def unpack_blob(text: str, packed_len: int, raw_len: int, sha256_hex: str) -> bytes:
    """base85 → zlib → проверка длины и SHA-256. Несовпадение — ValueError при импорте."""
    raw = zlib.decompress(decode85(text, packed_len))
    if len(raw) != raw_len or hashlib.sha256(raw).hexdigest() != sha256_hex:
        raise ValueError('встроенные данные повреждены: не совпала длина или SHA-256')
    return raw
