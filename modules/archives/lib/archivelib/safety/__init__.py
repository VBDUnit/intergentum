# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""archivelib.safety — безопасность записи на диск и проверка содержимого.

Это правила о поступках, а не пороги размера: запрет побега из каталога,
специмён, небезопасных типов и рассинхрона заголовков. Проверки имён работают
на пути «архив → диск»; проверки содержимого (контрольные суммы) — всегда.
"""

from .path_policy import scan_name, resolve_within, normalize_unicode
from .policy import (
    link_target_escapes,
    ExtractionPolicy, MemberKind, OnCorrupt, ExtractReport,
)
from .collisions import find_collisions, collision_key
from .content_policy import ContentPolicy, Crc32Checker

__all__ = [
    "link_target_escapes",
    "ExtractionPolicy", "MemberKind", "OnCorrupt",
    "ExtractReport",
    "scan_name", "resolve_within", "normalize_unicode",
    "find_collisions", "collision_key",
    "ContentPolicy", "Crc32Checker",
]
