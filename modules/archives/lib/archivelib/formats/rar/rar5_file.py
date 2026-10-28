# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.rar.rar5_file — разбор FILE/SERVICE-блока RAR5.

После общих полей (type,flags,[extra],[data]) FILE-блок содержит:
  file_flags(vint)   — 0x01 dir, 0x02 mtime-present, 0x04 crc32-present,
                       0x08 unpacked-size-unknown
  unp_size(vint)     — распакованный размер
  attributes(vint)   — атрибуты (ОС-зависимо)
  [mtime(4, LE)]     — если file_flags&0x02
  [data_crc32(4, LE)]— если file_flags&0x04
  comp_info(vint)    — упаковка: биты 0-5 версия алгоритма, бит6 solid,
                       биты 7-9 метод(0=store,1..5), биты 10-13 dict_size-exp,
                       далее биты для больших словарей (RAR7)
  host_os(vint)      — 0 Windows, 1 Unix
  name_length(vint)
  name(name_length)  — UTF-8
  [extra records]    — в extra-области (шифрование, права, symlink, ...)
"""

import struct

from ...exceptions import CorruptArchive
from ..dostime import filetime_to_unix
from .rar5_blocks import read_vint, HFLAG_SPLIT_BEFORE, HFLAG_SPLIT_AFTER


# биты file_flags
FF_DIRECTORY = 0x0001
FF_MTIME = 0x0002
FF_CRC32 = 0x0004
FF_UNKNOWN_SIZE = 0x0008

# extra-записи FILE
EXTRA_CRYPT = 0x01          # шифрование
EXTRA_HASH = 0x02           # blake2sp хеш
EXTRA_HTIME = 0x03          # высокоточное время
EXTRA_VERSION = 0x04
EXTRA_REDIR = 0x05          # symlink/hardlink/junction
EXTRA_UNIX_OWNER = 0x06
EXTRA_SUBDATA = 0x07

# типы редиректа FHEXTRA_REDIR (FSREDIR_*)
REDIR_NONE = 0
REDIR_UNIXSYMLINK = 1
REDIR_WINSYMLINK = 2
REDIR_JUNCTION = 3
REDIR_HARDLINK = 4
REDIR_FILECOPY = 5

REDIR_FLAG_DIRECTORY = 0x01     # цель — директория

_REDIR_NAMES = {
    REDIR_UNIXSYMLINK: "unix-symlink",
    REDIR_WINSYMLINK: "win-symlink",
    REDIR_JUNCTION: "junction",
    REDIR_HARDLINK: "hardlink",
    REDIR_FILECOPY: "filecopy",
}


def parse_redir(body):
    """Разобрать FHEXTRA_REDIR: type(vint) + flags(vint) + name_len(vint) + target.

    Возвращает (redir_type, redir_flags, target_str). Битая запись — CorruptArchive:
    молча потерять ссылку нельзя, она сама по себе сигнал."""
    rtype, p = read_vint(body, 0)
    rflags, p = read_vint(body, p)
    nlen, p = read_vint(body, p)
    if p + nlen > len(body):
        raise CorruptArchive("RAR5: link record truncated")
    target = body[p:p + nlen]
    # RAR5 хранит пути в UTF-8, разделитель '/'
    target_str = target.decode("utf-8", "replace")
    # WinRAR добавляет префикс пространства имён NT к абсолютным путям Windows
    if target_str.startswith("/??/"):
        target_str = target_str[4:]
    return (rtype, rflags, target_str)


class Rar5FileEntry:
    __slots__ = ("name", "unp_size", "pack_size", "crc", "method", "solid",
                 "dict_size_exp", "algo_ver", "host_os", "is_dir", "data_offset",
                 "file_flags", "encrypted", "crypt_record", "redir",
                 "split_before", "split_after", "unknown_size", "segments",
                 "blake2sp", "link_type", "link_target", "link_is_dir", "mtime")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))


def _parse_file_block5(block, creature):
    """Разобрать FILE- или SERVICE-блок в Rar5FileEntry (SERVICE — то же тело)."""
    raw = block.raw
    p = block.fields_pos

    file_flags, p = read_vint(raw, p)
    unp_size, p = read_vint(raw, p)
    attributes, p = read_vint(raw, p)

    mtime = 0
    if file_flags & FF_MTIME:
        if p + 4 > len(raw):
            raise CorruptArchive("RAR5: file header truncated (mtime)")
        mtime = struct.unpack("<I", raw[p:p + 4])[0]
        p += 4

    crc = None
    if file_flags & FF_CRC32:
        if p + 4 > len(raw):
            raise CorruptArchive("RAR5: file header truncated (crc32)")
        crc = struct.unpack("<I", raw[p:p + 4])[0]
        p += 4

    comp_info, p = read_vint(raw, p)
    host_os, p = read_vint(raw, p)
    name_len, p = read_vint(raw, p)

    creature.stress(1 + (name_len >> 6), "rar5-file-name")
    if p + name_len > len(raw):
        raise CorruptArchive("RAR5: file header truncated (name)")
    name = raw[p:p + name_len].decode("utf-8", "replace").replace("\\", "/")
    p += name_len

    # разбор comp_info
    algo_ver = comp_info & 0x3F
    solid = bool((comp_info >> 6) & 1)
    method = (comp_info >> 7) & 7
    dict_size_exp = (comp_info >> 10) & 0x0F

    is_dir = bool(file_flags & FF_DIRECTORY)

    # extra-область (за основными полями, длиной block.extra_size в КОНЦЕ заголовка)
    encrypted = False
    crypt_record = None
    redir = None
    blake = None
    if block.extra_size:
        extra_start = len(raw) - block.extra_size
        if extra_start >= 0:
            encrypted, crypt_record, redir, blake, xtime = _parse_extra(
                raw[extra_start:], creature)
            if not mtime and xtime:
                mtime = xtime

    # разобрать redir (symlink/hardlink/junction) — для surfacing, НЕ материализации
    link_type = None
    link_target = None
    link_is_dir = False
    if redir is not None:
        parsed = parse_redir(redir)
        if parsed is not None:
            rtype, rflags, target = parsed
            link_type = _REDIR_NAMES.get(rtype)
            link_target = target
            link_is_dir = bool(rflags & REDIR_FLAG_DIRECTORY)

    return Rar5FileEntry(
        name=name, unp_size=unp_size, pack_size=block.data_size or 0, crc=crc,
        method=method, solid=solid, dict_size_exp=dict_size_exp, algo_ver=algo_ver,
        host_os=host_os, is_dir=is_dir, data_offset=block.data_offset,
        file_flags=file_flags, encrypted=encrypted, crypt_record=crypt_record,
        redir=redir, blake2sp=blake,
        link_type=link_type, link_target=link_target, link_is_dir=link_is_dir,
        mtime=mtime,
        split_before=bool(block.flags & HFLAG_SPLIT_BEFORE),
        split_after=bool(block.flags & HFLAG_SPLIT_AFTER),
        unknown_size=bool(file_flags & FF_UNKNOWN_SIZE))


def _parse_extra(extra, creature):
    """Разобрать extra-область FILE. Вернуть (encrypted, crypt_record, redir,
    blake, mtime); mtime — секунды unix из записи времени или 0."""
    encrypted = False
    crypt_record = None
    redir = None
    blake = None
    mtime = 0
    pos = 0
    while pos < len(extra):
        rec_size, pos2 = read_vint(extra, pos)
        if rec_size == 0:
            break
        rec_end = pos2 + rec_size
        if rec_end > len(extra):
            break
        rec_type, p = read_vint(extra, pos2)
        body = extra[p:rec_end]
        creature.stress(1, "rar5-extra")
        if rec_type == EXTRA_CRYPT:
            encrypted = True
            crypt_record = body
        elif rec_type == EXTRA_REDIR:
            redir = body
        elif rec_type == EXTRA_HASH:
            # hash_type(vint) + сам хеш; 0 = BLAKE2sp (32 байта)
            htype, hp = read_vint(body, 0)
            if htype == 0 and len(body) - hp >= 32:
                blake = body[hp:hp + 32]
        elif rec_type == EXTRA_HTIME:
            # флаги(vint): 0x01 — время unix по 4 байта, иначе FILETIME по 8;
            # 0x02 — первым идёт время изменения
            tflags, tp = read_vint(body, 0)
            if tflags & 0x02:
                if tflags & 0x01 and len(body) - tp >= 4:
                    mtime = struct.unpack("<I", body[tp:tp + 4])[0]
                elif not tflags & 0x01 and len(body) - tp >= 8:
                    mtime = filetime_to_unix(struct.unpack("<Q", body[tp:tp + 8])[0])
        pos = rec_end
    return encrypted, crypt_record, redir, blake, mtime


class Rar5Encryption:
    """Разобранная ENCRYPTION-запись RAR5 (шифрование заголовков)."""
    __slots__ = ("version", "flags", "kdf_count", "salt", "check_value", "iv")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))


def parse_encryption_block(block):
    """Разобрать ENCRYPTION-блок (type=4) → Rar5Encryption."""
    raw = block.raw
    p = block.fields_pos
    version, p = read_vint(raw, p)
    flags, p = read_vint(raw, p)
    kdf_count = raw[p]
    p += 1
    salt = raw[p:p + 16]
    p += 16
    iv = None
    check_value = None
    # в ENCRYPTION-блоке заголовков iv может присутствовать до check
    if flags & 0x01:   # check present
        check_value = raw[p:p + 12]
        p += 12
    return Rar5Encryption(version=version, flags=flags, kdf_count=kdf_count,
                          salt=salt, check_value=check_value, iv=iv)
