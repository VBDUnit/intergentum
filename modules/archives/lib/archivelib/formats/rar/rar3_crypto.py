# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.rar.rar3_crypto — шифрование RAR 3.x (AES-128-CBC).

Ключ и вектор выводятся из пароля (UTF-16LE) и 8 байт соли итерационным SHA-1:
2^18 раундов, в каждом в хеш подаются пароль+соль и трёхбайтный номер раунда
(LE). Каждые 2^14 раундов снимается промежуточный дайджест, его последний байт
идёт в очередной байт вектора (16 байт). Ключ — первые 16 байт итогового
дайджеста, переставленные внутри каждого 32-битного слова (слово big-endian
записывается младшим байтом вперёд).
"""

import hashlib

from ...crypto.core import aes_cbc_decrypt
from ...veg import own_creature

_ROUNDS = 0x40000
_IV_STEP = _ROUNDS // 16


def derive_key_iv(password, salt, creature=None):
    """Вывести (key, iv) из пароля и соли RAR 3.x."""
    creature = own_creature(creature)
    creature.stress(1, "rar3-kdf")
    creature.stress(_ROUNDS >> 8, "rar3-kdf")
    raw = password.encode("utf-16-le") + (salt or b"")
    h = hashlib.sha1()
    iv = bytearray(16)
    for i in range(_ROUNDS):
        h.update(raw + bytes((i & 0xFF, (i >> 8) & 0xFF, (i >> 16) & 0xFF)))
        if i % _IV_STEP == 0:
            iv[i // _IV_STEP] = h.copy().digest()[19]
    d = h.digest()
    key = bytes(d[w * 4 + 3 - j] for w in range(4) for j in range(4))
    return key, bytes(iv)


def aligned16(n):
    return (n + 15) & ~15


def decrypt_cbc(key, iv, data, creature=None):
    """AES-128-CBC; хвост короче блока отбрасывается (в RAR его нет)."""
    data = bytes(data)
    cut = len(data) & ~15
    return aes_cbc_decrypt(key, iv, data[:cut], creature)
