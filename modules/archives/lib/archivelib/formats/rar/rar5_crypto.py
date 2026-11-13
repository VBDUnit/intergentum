# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.rar.rar5_crypto — шифрование RAR5 (AES-256-CBC).

Ключ: PBKDF2-HMAC-SHA256(пароль UTF-8, соль 16 байт, 2^kdf_count итераций).
Тот же процесс, продолженный ещё на 16 и на 32 итерации, даёт два служебных
значения: ключ для «подмешанных» контрольных сумм (HMAC вместо открытого CRC)
и значение проверки пароля. Проверка пароля — 8 байт: 32 байта значения,
сложенные XOR по модулю 8; рядом в заголовке лежат 4 байта SHA-256 от них.

Запись шифрования у файла (extra типа 1): версия (vint), флаги (vint: 0x01 —
есть проверка пароля, 0x02 — контрольные суммы подмешаны ключом), kdf_count
(u8), соль (16), вектор (16), [проверка 8 + её контроль 4].

При -hp каждый заголовок блока зашифрован отдельно: 16 байт вектора, затем
заголовок, выровненный на 16. Данные файлов лежат вне заголовков, шифруются
своим вектором из записи файла.
"""

import hashlib
import hmac
import struct
import zlib

from ...crypto.core import aes_cbc_decrypt
from ...crypto.facade import kdf_gate
from ...exceptions import CorruptArchive, BadPassword
from .rar5_blocks import read_vint, H_ENDARC
from ...veg import own_creature

def _gate(creature, kdf_count):
    creature.stress(1, "rar5-kdf")
    kdf_gate(creature, kdf_count, "rar5-kdf", reasonable_pow=15, cost_per_iter=64)


def derive_values(password, salt, kdf_count, creature=None):
    """Вернуть (ключ AES, ключ контрольных сумм, проверка пароля 8 байт)."""
    creature = own_creature(creature)
    _gate(creature, kdf_count)
    pwd = password.encode("utf-8")
    n = 1 << kdf_count
    key = hashlib.pbkdf2_hmac("sha256", pwd, salt, n, 32)
    hash_key = hashlib.pbkdf2_hmac("sha256", pwd, salt, n + 16, 32)
    check_full = hashlib.pbkdf2_hmac("sha256", pwd, salt, n + 32, 32)
    check = bytearray(8)
    for i, b in enumerate(check_full):
        check[i & 7] ^= b
    return key, hash_key, bytes(check)


def derive_key(password, salt, kdf_count, creature=None):
    """Ключ AES и ключ контрольных сумм."""
    key, hash_key, _ = derive_values(password, salt, kdf_count, creature)
    return key, hash_key


def check_password(password, salt, kdf_count, check_value, creature=None):
    """Сверить пароль с 12-байтной записью проверки. Битая запись — без проверки."""
    if check_value is None or len(check_value) < 12:
        return True
    stored, ctl = bytes(check_value[:8]), bytes(check_value[8:12])
    if hashlib.sha256(stored).digest()[:4] != ctl:
        return True
    _, _, check = derive_values(password, salt, kdf_count, creature)
    return hmac.compare_digest(check, stored)


class CryptRecord:
    __slots__ = ("flags", "kdf_count", "salt", "iv", "check")

    def __init__(self, flags, kdf_count, salt, iv, check):
        self.flags = flags
        self.kdf_count = kdf_count
        self.salt = salt
        self.iv = iv
        self.check = check

    @property
    def tweaked(self):
        return bool(self.flags & 0x02)


def parse_crypt_record(body):
    body = bytes(body)
    _ver, p = read_vint(body, 0)
    flags, p = read_vint(body, p)
    if len(body) < p + 33:
        raise CorruptArchive("RAR5: encryption record too short")
    kdf_count = body[p]
    salt = body[p + 1:p + 17]
    iv = body[p + 17:p + 33]
    p += 33
    check = None
    if flags & 0x01:
        if len(body) < p + 12:
            raise CorruptArchive("RAR5: encryption record too short")
        check = body[p:p + 12]
    return CryptRecord(flags, kdf_count, salt, iv, check)


def decrypt_file_data(password, crypt_record, enc_data, creature=None):
    """Расшифровать данные файла. Вернуть (данные, ключ контрольных сумм или
    None, проверен ли пароль по проверочному значению записи)."""
    rec = parse_crypt_record(crypt_record)
    checked = False
    if rec.check is not None:
        if not check_password(password, rec.salt, rec.kdf_count, rec.check, creature):
            raise BadPassword("RAR5: wrong password")
        checked = True
    key, hash_key = derive_key(password, rec.salt, rec.kdf_count, creature)
    data = bytes(enc_data)
    data = data[:len(data) & ~15]
    plain = aes_cbc_decrypt(key, rec.iv, data, creature)
    return plain, (hash_key if rec.tweaked else None), checked


def tweak_crc32(hash_key, crc):
    """CRC32, подмешанный ключом: HMAC-SHA256 от CRC (LE), сложенный XOR в 32 бита."""
    d = hmac.new(hash_key, struct.pack("<I", crc), hashlib.sha256).digest()
    v = 0
    for i, b in enumerate(d):
        v ^= b << ((i & 3) * 8)
    return v


def tweak_digest(hash_key, digest):
    """BLAKE2sp, подмешанный ключом: HMAC-SHA256 от дайджеста."""
    return hmac.new(hash_key, bytes(digest), hashlib.sha256).digest()


def decrypt_headers_hp(data, start, aes_key, creature=None):
    """Расшифровать заголовки -hp. Вернуть [(заголовок, тип, смещение данных, размер данных)].

    Заголовок с несошедшимся CRC означает неверный пароль.
    """
    creature = own_creature(creature)
    out = []
    pos = start
    n = len(data)
    while pos + 32 <= n:
        creature.stress(1, "rar5-hp-header")
        iv = bytes(data[pos:pos + 16])
        first = aes_cbc_decrypt(aes_key, iv, bytes(data[pos + 16:pos + 32]), creature)
        try:
            hsize, vlen = read_vint(first, 4)
        except CorruptArchive:
            raise BadPassword("RAR5: wrong password (encrypted headers)")
        total = vlen + hsize
        enc_len = (total + 15) & ~15
        creature.stress_field(enc_len, "rar5-hp-header")
        if pos + 16 + enc_len > n:
            raise CorruptArchive("RAR5: encrypted header truncated")
        plain = aes_cbc_decrypt(aes_key, iv, bytes(data[pos + 16:pos + 16 + enc_len]),
                                creature)
        header = plain[:total]
        crc = struct.unpack_from("<I", header, 0)[0]
        if zlib.crc32(header[4:]) & 0xFFFFFFFF != crc:
            raise BadPassword("RAR5: wrong password (encrypted headers)")
        htype, p = read_vint(header, vlen)
        hflags, p = read_vint(header, p)
        dsize = 0
        if hflags & 0x0001:
            _, p = read_vint(header, p)
        if hflags & 0x0002:
            dsize, p = read_vint(header, p)
        data_off = pos + 16 + enc_len
        out.append((header, htype, data_off, dsize))
        if htype == H_ENDARC:
            break
        pos = data_off + dsize
    return out
