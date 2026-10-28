# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""archivelib.formats.sevenzip — чтение 7z.

Контейнер (в том числе сжатый и зашифрованный заголовок), папки как графы
кодеров, solid-папки. Кодеры: copy, LZMA, LZMA2, BCJ-фильтры (через lzma из
стандартной библиотеки), BCJ2, PPMd, AES-256.
"""

from .reader import SevenZipArchive

__all__ = ["SevenZipArchive"]
