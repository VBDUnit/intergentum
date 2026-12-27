# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib — чтение архивов на чистой стандартной библиотеке Python с
вегетативной защитой от враждебного входа.

Читает: ZIP (store, deflate, bzip2, LZMA; WinZip-AES, ZipCrypto; Zip64),
RAR 3.x и RAR5 (все методы, фильтры, solid, многотомные, шифрование), 7z
(copy, LZMA, LZMA2, PPMd, BCJ, BCJ2, AES-256), tar (ustar, GNU, PAX), cpio, ar,
gzip / bzip2 / xz — внутри tar и одиночным файлом.
Пишет ZIP (store, deflate), TAR, TAR.GZ, TAR.BZ2, TAR.XZ и потоки gzip, bzip2 и xz.
Плюс base16/32/64/85 и Ascii85 в обе стороны, разом и потоком.

Каждый процесс (открытие, распаковка, кодирование) сопровождает организм
(Creature) с двумя гормонами: серотонин — запас работы, кортизол — потолок
одновременно живой памяти. Бомба, петля или абсурдный заявленный размер
исчерпывают гормон, и процесс обрывается исключением VegetativePanic (отдельно
от CorruptArchive — «файл битый»). Тяжёлую честную работу разрешают множители
serotonin_mult / cortisol_mult.

Файловая система — только через дверь хоста (set_host / HostMethods); функции,
принимающие и отдающие bytes, двери не требуют.
"""

from .exceptions import (
    ArchiveError, SnapshotUnavailable,
    VegetativePanic,
    SerotoninExhausted,
    CortisolCeiling,
    CorruptArchive,
    UnsupportedFeature,
    MemberNotFound,
    PasswordRequired,
    BadPassword,
    SafetyViolation,
    UnsafeMember,
)
from .host import HostMethods, set_host, get_host
from .veg import Creature, Limits, CreatureShare
from .safety import (
    ExtractionPolicy, MemberKind, OnCorrupt, ExtractReport,
    scan_name, resolve_within, normalize_unicode, find_collisions,
)
from .io import VolumeStream, SingleFileVolume
from .codec import Filter, Passthrough, Pipeline
from .codec import (
    B64Encoder, B32Encoder, B16Encoder, B85Encoder, A85Encoder,
    B64Decoder, B32Decoder, B16Decoder, B85Decoder, A85Decoder, make_base_filter,
)
from .codec import (
    b64encode, b64decode, standard_b64encode, standard_b64decode,
    urlsafe_b64encode, urlsafe_b64decode, b32encode, b32decode, b32hexencode,
    b32hexdecode, b16encode, b16decode, b85encode, b85decode, a85encode,
    a85decode, encodebytes, decodebytes, hexlify, unhexlify, a2b_base64,
    b2a_base64, DecodeError,
)
from .crypto import CryptoScheme, kdf_gate
from .formats import Archive, Entry, MemberStream, TarArchive, CpioArchive, ArArchive, ZipArchive
from .formats import open, open_nested, create, sniff
from .formats import ZipWriter, TarWriter, SingleFileWriter, SevenZipArchive
from .formats import SingleFileArchive, gzip_stored_name, gzip_stored_mtime

__version__ = "2.3.0"

__all__ = [
    # открыть / создать
    "open", "open_nested", "create", "sniff",
    "Archive", "Entry", "MemberStream", "TarArchive", "CpioArchive",
    "ArArchive", "ZipArchive", "ZipWriter", "TarWriter", "SingleFileWriter",
    "SevenZipArchive",
    "SingleFileArchive", "gzip_stored_name", "gzip_stored_mtime",
    # base-кодировки
    "b64encode", "b64decode", "standard_b64encode", "standard_b64decode",
    "urlsafe_b64encode", "urlsafe_b64decode", "b32encode", "b32decode",
    "b32hexencode", "b32hexdecode", "b16encode", "b16decode", "b85encode",
    "b85decode", "a85encode", "a85decode", "encodebytes", "decodebytes",
    "hexlify", "unhexlify", "a2b_base64", "b2a_base64", "DecodeError",
    "B64Encoder", "B32Encoder", "B16Encoder", "B85Encoder", "A85Encoder",
    "B64Decoder", "B32Decoder", "B16Decoder", "B85Decoder", "A85Decoder",
    "make_base_filter",
    # вегетативка
    "Creature", "Limits", "CreatureShare",
    # дверь хоста
    "HostMethods", "set_host", "get_host",
    # безопасность записи на диск
    "ExtractionPolicy", "MemberKind", "OnCorrupt",
    "ExtractReport", "scan_name", "resolve_within", "normalize_unicode",
    "find_collisions",
    # потоки и фильтры
    "VolumeStream", "SingleFileVolume", "Filter", "Passthrough", "Pipeline",
    "CryptoScheme", "kdf_gate",
    # исключения
    "ArchiveError", "SnapshotUnavailable", "VegetativePanic", "SerotoninExhausted", "CortisolCeiling",
    "CorruptArchive", "UnsupportedFeature", "MemberNotFound", "PasswordRequired", "BadPassword",
    "SafetyViolation", "UnsafeMember",
]
