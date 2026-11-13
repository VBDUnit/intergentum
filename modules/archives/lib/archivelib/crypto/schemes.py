# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.crypto.schemes — схемы шифрования форматов (только расшифровка).

  * WinZip-AES (ZIP, метод 99, AE-1/AE-2) — PBKDF2-HMAC-SHA1, AES-CTR,
    целостность HMAC-SHA1;
  * ZipCrypto (традиционный PKWARE) — слабый поточный шифр на таблице CRC32;
  * 7z-AES (AES-256-CBC) — ключ итерированным SHA-256.

Каждая схема оплачивает вывод ключа через kdf_gate до его запуска.
"""

import hashlib
import hmac

from .core import aes_ctr, aes_cbc_decrypt
from .facade import CryptoScheme, kdf_gate
from ..exceptions import CorruptArchive, BadPassword, UnsupportedFeature
from ..veg import own_creature


# ==================== WinZip-AES (ZIP AE-1/AE-2) ====================

# длина соли по силе AES (байты): strength 1=AES-128, 2=AES-192, 3=AES-256
_WINZIP_SALT_LEN = {1: 8, 2: 12, 3: 16}
_WINZIP_KEY_LEN = {1: 16, 2: 24, 3: 32}
_WINZIP_ITERATIONS = 1000
_WINZIP_PV_LEN = 2          # password verification value
_WINZIP_AUTH_LEN = 10       # HMAC-SHA1 authentication code (усечён до 10 байт)


class WinZipAesScheme(CryptoScheme):
    """WinZip AES для ZIP. Заголовок члена содержит strength (128/192/256).

    PBKDF2-HMAC-SHA1(pw, salt, 1000) выдаёт: key || hmac_key || pv, где
    len(key)=len(hmac_key)=strength-байт, pv=2 байта. Данные AES-CTR (LE, counter с 1).
    Целостность: HMAC-SHA1(ct)[:10].
    """

    name = "winzip-aes"

    def __init__(self, strength):
        if strength not in _WINZIP_KEY_LEN:
            raise UnsupportedFeature("WinZip-AES strength {0} is not supported".format(strength))
        self.strength = strength
        self.key_len = _WINZIP_KEY_LEN[strength]
        self.salt_len = _WINZIP_SALT_LEN[strength]

    def derive_key(self, password, kdf_params, creature=None):
        """kdf_params: dict с 'salt' (bytes) и 'pv' (2 байта из заголовка, для сверки).
        Возвращает dict {key, hmac_key}."""
        salt = kdf_params["salt"]
        pv_expected = kdf_params.get("pv")

        # KDF-гейт по числу итераций. WinZip фиксирован на 1000 (log2≈10),
        # честный путь бесплатен; гейт стоит на случай будущих форматов с count из файла.
        kdf_gate(creature, _WINZIP_ITERATIONS.bit_length(), "winzip-kdf")

        if isinstance(password, str):
            password = password.encode("utf-8")
        total = self.key_len * 2 + _WINZIP_PV_LEN
        derived = hashlib.pbkdf2_hmac("sha1", password, salt,
                                      _WINZIP_ITERATIONS, dklen=total)
        key = derived[:self.key_len]
        hmac_key = derived[self.key_len:self.key_len * 2]
        pv = derived[self.key_len * 2:]

        if pv_expected is not None:
            # сверка пароля в постоянном времени
            self.verify_password(pv, pv_expected)
        return {"key": key, "hmac_key": hmac_key}

    def decrypt(self, keys, ciphertext, auth_code=None, creature=None):
        """Расшифровать данные члена. Сначала (если дан) СВЕРИТЬ HMAC — иначе
        расшифровка мусора (AE-2: authenticate-then-decrypt)."""
        if auth_code is not None:
            actual = hmac.new(keys["hmac_key"], ciphertext, hashlib.sha1).digest()
            if not hmac.compare_digest(actual[:_WINZIP_AUTH_LEN], auth_code):
                # пароль уже подтверждён проверочным значением в derive_key:
                # несошедшийся HMAC — порча данных
                raise CorruptArchive("WinZip-AES: authentication code mismatch: damaged data; "
                                     "the password is correct")
        # AES-CTR, счётчик LE начиная с 1
        counter0 = (1).to_bytes(16, "little")
        return aes_ctr(keys["key"], ciphertext, counter0,
                            budget=creature, counter_le=True)


# ==================== ZipCrypto (legacy) ====================

def _crc32_tab():
    tab = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (0xEDB88320 ^ (c >> 1)) if (c & 1) else (c >> 1)
        tab.append(c & 0xFFFFFFFF)
    return tab


_CRC_TAB = _crc32_tab()


def _crc32(crc, b):
    return _CRC_TAB[(crc ^ b) & 0xFF] ^ (crc >> 8)


class ZipCryptoScheme(CryptoScheme):
    """Legacy ZipCrypto (традиционный PKWARE). Слабый, но распространённый.
    Три 32-битных ключа, инициализируются паролем; поток гаммируется."""

    name = "zipcrypto"

    def _init_keys(self, password):
        if isinstance(password, str):
            password = password.encode("utf-8")
        k = [0x12345678, 0x23456789, 0x34567890]
        for b in password:
            k[0] = _crc32(k[0], b)
            k[1] = (k[1] + (k[0] & 0xFF)) & 0xFFFFFFFF
            k[1] = (k[1] * 134775813 + 1) & 0xFFFFFFFF
            k[2] = _crc32(k[2], (k[1] >> 24) & 0xFF)
        return k

    def _decrypt_byte(self, k):
        temp = (k[2] | 2) & 0xFFFF
        return ((temp * (temp ^ 1)) >> 8) & 0xFF

    def _update_keys(self, k, b):
        k[0] = _crc32(k[0], b)
        k[1] = (k[1] + (k[0] & 0xFF)) & 0xFFFFFFFF
        k[1] = (k[1] * 134775813 + 1) & 0xFFFFFFFF
        k[2] = _crc32(k[2], (k[1] >> 24) & 0xFF)

    def decrypt(self, password, ciphertext, check_byte=None, creature=None):
        """Расшифровать. Первые 12 байт — заголовок шифрования; последний байт
        заголовка сверяется с check_byte (старший байт CRC или времени)."""
        creature = own_creature(creature)
        creature.stress(1, "zipcrypto")
        creature.stress(1 + (len(ciphertext) >> 4), "zipcrypto-stream")
        k = self._init_keys(password)
        out = bytearray()
        for b in ciphertext:
            c = b ^ self._decrypt_byte(k)
            self._update_keys(k, c)
            out.append(c)
        # первые 12 байт — заголовок; проверка последнего
        if len(out) < 12:
            raise CorruptArchive("ZipCrypto: data shorter than the encryption header")
        header = out[:12]
        if check_byte is not None and header[11] != (check_byte & 0xFF):
            raise BadPassword("ZipCrypto: wrong password (check byte mismatch)")
        return bytes(out[12:])


# ==================== 7z-AES (AES-256-CBC) ====================

class SevenZipAesScheme(CryptoScheme):
    """7z AES-256-CBC. KDF: если numCyclesPower < 0x3F — итерированный SHA-256
    (2^numCyclesPower раз) над (salt+password+counter8); иначе прямой. IV из заголовка."""

    name = "7z-aes"

    def derive_key(self, password, kdf_params, creature=None):
        salt = kdf_params.get("salt", b"")
        num_cycles_power = kdf_params["num_cycles_power"]

        # гейт по показателю числа циклов (вход от врага!)
        kdf_gate(creature, num_cycles_power, "7z-kdf")

        if isinstance(password, str):
            password = password.encode("utf-16-le")

        if num_cycles_power == 0x3F:
            # особый случай: ключ = (salt+password) дополненный нулями до 32
            material = salt + password
            key = (material + bytes(32))[:32]
            return {"key": key}

        # итерированный SHA-256: h = SHA256(concat повторов (salt+password+counter_le8))
        # 7z скармливает всё одним хешем, обновляя counter каждый раунд
        # объём уже оплачен в kdf_gate по 2^power; здесь прямой цикл
        rounds = 1 << num_cycles_power
        h = hashlib.sha256()
        material = salt + password
        for counter in range(rounds):
            h.update(material + counter.to_bytes(8, "little"))
        return {"key": h.digest()}

    def decrypt(self, keys, ciphertext, iv=None, creature=None):
        if iv is None:
            iv = bytes(16)
        else:
            iv = (iv + bytes(16))[:16]
        if len(ciphertext) % 16:
            raise CorruptArchive("7z-AES: ciphertext length is not a multiple of 16")
        return aes_cbc_decrypt(keys["key"], iv, ciphertext, budget=creature)
