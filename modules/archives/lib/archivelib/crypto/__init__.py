# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""archivelib.crypto — шифрование архивов.

Ядро (AES по FIPS-197, RC4, обёртки хешей stdlib), гейт стоимости вывода ключа
и схемы: WinZip-AES, ZipCrypto, 7z-AES.
"""

from .facade import CryptoScheme, kdf_gate
from .schemes import WinZipAesScheme, ZipCryptoScheme, SevenZipAesScheme

__all__ = ["CryptoScheme", "kdf_gate",
           "WinZipAesScheme", "ZipCryptoScheme", "SevenZipAesScheme"]
