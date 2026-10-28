# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""archivelib.formats — чтение и запись форматов.

Чтение: tar (ustar, PAX, GNU) и его сжатые варианты, одиночные gz/bz2/xz, cpio,
ar, ZIP, 7z, RAR 3.x и RAR5; распаковка на диск под политикой безопасности.
Запись: ZIP, tar и tar.gz/tar.bz2/tar.xz, одиночные gz/bz2/xz.
"""

from .base import Archive, Entry, MemberStream
from .tar import TarArchive
from .cpio import CpioArchive
from .ar import ArArchive
from .zip import ZipArchive
from .zipwriter import ZipWriter
from .tarwriter import TarWriter, SingleFileWriter
from .sevenzip import SevenZipArchive
from .detect import open, open_nested, create, sniff
from .singlefile import (SingleFileArchive, gzip_stored_name,
                         gzip_stored_mtime)

__all__ = [
    "SingleFileArchive", "gzip_stored_name", "gzip_stored_mtime","Archive", "Entry", "MemberStream",
           "TarArchive", "CpioArchive", "ArArchive", "ZipArchive",
           "ZipWriter", "TarWriter", "SingleFileWriter", "SevenZipArchive",
           "open", "open_nested", "create", "sniff"]
