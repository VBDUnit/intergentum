# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""archivelib.formats.rar — чтение RAR (read-only). RAR3 (2.9/3.x) и RAR5."""

from .rar3_reader import Rar3Archive
from .rar5_reader import Rar5Archive

__all__ = ["Rar3Archive", "Rar5Archive"]
