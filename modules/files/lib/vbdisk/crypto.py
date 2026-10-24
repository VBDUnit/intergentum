# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
Крипто-слой (чистый stdlib + вкопированный AES).

ДВЕ НЕЗАВИСИМЫЕ ОСИ (не путать):
  - конфиденциальность (шифры) — «не прочитать»;
  - целостность (MAC/CRC) — «не подменить/поймать порчу».

Шифры реализованы как поточные keystream-XOR (enc == dec):
  off       — без шифрования;
  xor       — ОБФУСКАЦИЯ повторяющимся блоком (НЕ крипто, честно помечено);
  shake256  — SHAKE256-XOF keystream (дефолт, весь keystream одним C-вызовом);
  chacha20  — ChaCha20 (RFC 8439), чистый python, «named-стандарт, медленно»;
  aes256    — AES-256-CTR на вкопированном ядре, «стандарт, самый медленный».

Целостность: keyed-BLAKE2b (MAC, с доменной сепарацией через person/salt) и
zlib.crc32 (дешёвый детект случайной порчи).

Вывод ключей: SHAKE256 с доменной сепарацией (K_enc/K_mac); пароль -> ключ через
scrypt.
"""

import hashlib
import hmac
import struct
import zlib

from . import aescore
from .errors import CryptoError, MacError

# набор допустимых backend'ов шифра
CIPHERS = ("off", "xor", "shake256", "chacha20", "aes256")
DEFAULT_CIPHER = "shake256"

# числовые id для заголовков дампа
CIPHER_ID = {"off": 0, "xor": 1, "shake256": 2, "chacha20": 3, "aes256": 4}
CIPHER_BY_ID = {v: k for k, v in CIPHER_ID.items()}


# =====================================================================
#  XOR-помощник (чанками — против оверхеда big-int на больших буферах)
# =====================================================================

def xor_bytes(a: bytes, b: bytes) -> bytes:
    if len(a) != len(b):
        raise CryptoError("xor_bytes: length mismatch")
    n = len(a)
    if n <= 65536:
        return (int.from_bytes(a, "big") ^ int.from_bytes(b, "big")).to_bytes(n, "big")
    out = bytearray(n)
    CH = 1 << 18
    for i in range(0, n, CH):
        sa = a[i:i + CH]
        sb = b[i:i + CH]
        out[i:i + len(sa)] = (int.from_bytes(sa, "big") ^ int.from_bytes(sb, "big")).to_bytes(len(sa), "big")
    return bytes(out)


# =====================================================================
#  Keystream'ы
# =====================================================================

def shake256_keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    """SHAKE256(len||key||nonce) — весь keystream одним C-вызовом digest()."""
    x = hashlib.shake_256()
    x.update(len(key).to_bytes(2, "big"))
    x.update(bytes(key))
    x.update(bytes(nonce))
    return x.digest(length)


def _xor_obfuscation_keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    """ОБФУСКАЦИЯ (не крипто): повторяющийся 64-байтовый блок."""
    block = hashlib.blake2b(bytes(key) + b"\x00" + bytes(nonce), digest_size=64).digest()
    reps = (length // 64) + 1
    return (block * reps)[:length]


# --- ChaCha20 (RFC 8439) ---

def _rotl32(x, n):
    return ((x << n) | (x >> (32 - n))) & 0xFFFFFFFF


def _chacha20_block(key32: bytes, counter: int, nonce12: bytes) -> bytes:
    c = (0x61707865, 0x3320646E, 0x79622D32, 0x6B206574)
    k = struct.unpack("<8I", key32)
    n = struct.unpack("<3I", nonce12)
    state = [c[0], c[1], c[2], c[3],
             k[0], k[1], k[2], k[3], k[4], k[5], k[6], k[7],
             counter & 0xFFFFFFFF, n[0], n[1], n[2]]
    w = state[:]

    def qr(a, b, cc, d):
        w[a] = (w[a] + w[b]) & 0xFFFFFFFF; w[d] ^= w[a]; w[d] = _rotl32(w[d], 16)
        w[cc] = (w[cc] + w[d]) & 0xFFFFFFFF; w[b] ^= w[cc]; w[b] = _rotl32(w[b], 12)
        w[a] = (w[a] + w[b]) & 0xFFFFFFFF; w[d] ^= w[a]; w[d] = _rotl32(w[d], 8)
        w[cc] = (w[cc] + w[d]) & 0xFFFFFFFF; w[b] ^= w[cc]; w[b] = _rotl32(w[b], 7)

    for _ in range(10):
        qr(0, 4, 8, 12); qr(1, 5, 9, 13); qr(2, 6, 10, 14); qr(3, 7, 11, 15)
        qr(0, 5, 10, 15); qr(1, 6, 11, 12); qr(2, 7, 8, 13); qr(3, 4, 9, 14)
    out = [(w[i] + state[i]) & 0xFFFFFFFF for i in range(16)]
    return struct.pack("<16I", *out)


def chacha20_keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    k32 = bytes(key) if len(key) == 32 else hashlib.shake_256(bytes(key)).digest(32)
    n12 = hashlib.blake2b(bytes(nonce), digest_size=12).digest()
    out = bytearray()
    counter = 0
    while len(out) < length:
        out += _chacha20_block(k32, counter, n12)
        counter += 1
    return bytes(out[:length])


# --- AES-256-CTR (на вкопированном ядре) ---

def aes_ctr_keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    k = bytes(key) if len(key) in (16, 24, 32) else hashlib.shake_256(bytes(key)).digest(32)
    rks, nr = aescore.aes_key_schedule(k)
    n16 = hashlib.blake2b(bytes(nonce), digest_size=16).digest()
    base = int.from_bytes(n16, "big")
    mask = (1 << 128) - 1
    out = bytearray()
    i = 0
    while len(out) < length:
        ctr = ((base + i) & mask).to_bytes(16, "big")
        out += aescore.aes_encrypt_block(ctr, rks, nr)
        i += 1
    return bytes(out[:length])


# =====================================================================
#  Единый интерфейс шифра
# =====================================================================

def keystream(cipher: str, key: bytes, nonce: bytes, length: int) -> bytes:
    if cipher == "shake256":
        return shake256_keystream(key, nonce, length)
    if cipher == "xor":
        return _xor_obfuscation_keystream(key, nonce, length)
    if cipher == "chacha20":
        return chacha20_keystream(key, nonce, length)
    if cipher == "aes256":
        return aes_ctr_keystream(key, nonce, length)
    raise CryptoError("no keystream for cipher backend %r" % cipher)


def encrypt(cipher: str, key: bytes, nonce: bytes, data: bytes) -> bytes:
    """Зашифровать (для поточных enc==dec). off -> данные как есть."""
    if cipher == "off" or len(data) == 0:
        return bytes(data)
    if cipher not in CIPHERS:
        raise CryptoError("unknown cipher backend %r" % cipher)
    ks = keystream(cipher, key, nonce, len(data))
    return xor_bytes(bytes(data), ks)


# поточные шифры симметричны
decrypt = encrypt


# =====================================================================
#  Вывод ключей
# =====================================================================

def derive_subkeys(master: bytes):
    """Доменная сепарация: (K_enc, K_mac) из мастер-ключа через SHAKE256."""
    master = bytes(master)
    k_enc = hashlib.shake_256(b"vbd-enc\x00" + master).digest(32)
    k_mac = hashlib.shake_256(b"vbd-mac\x00" + master).digest(32)
    return k_enc, k_mac


def key_from_password(password, salt: bytes, n: int = 1 << 14, r: int = 8, p: int = 1) -> bytes:
    """Пароль -> 32-байтовый мастер-ключ через scrypt (n умеренный — слабое железо)."""
    if isinstance(password, str):
        password = password.encode("utf-8")
    return hashlib.scrypt(password, salt=bytes(salt), n=n, r=r, p=p,
                          dklen=32, maxmem=128 * 1024 * 1024)


# =====================================================================
#  Целостность
# =====================================================================

def _p16(x: bytes) -> bytes:
    if not x:
        return b""
    return bytes(x)[:16].ljust(16, b"\x00")


def mac(key_mac: bytes, data: bytes, person: bytes = b"", salt: bytes = b"",
        digest_size: int = 32) -> bytes:
    """keyed-BLAKE2b MAC. person/salt — доменная сепарация (напр. номер кластера)."""
    return hashlib.blake2b(bytes(data), key=bytes(key_mac)[:64],
                           person=_p16(person), salt=_p16(salt),
                           digest_size=digest_size).digest()


def mac_verify(key_mac: bytes, data: bytes, tag: bytes, person: bytes = b"",
               salt: bytes = b"", digest_size: int = 32) -> bool:
    expected = mac(key_mac, data, person, salt, digest_size)
    return hmac.compare_digest(expected, bytes(tag))


def crc32(data: bytes) -> int:
    """Дешёвый детект СЛУЧАЙНОЙ порчи (не крипто). zlib.crc32."""
    return zlib.crc32(bytes(data)) & 0xFFFFFFFF


# =====================================================================
#  Encrypt-then-MAC (для дампов/персиста)
# =====================================================================

def seal(cipher: str, k_enc: bytes, k_mac: bytes, nonce: bytes,
         plaintext: bytes, aad: bytes = b"") -> tuple:
    """Зашифровать, затем MAC по (aad || ciphertext). Возвращает (ciphertext, tag)."""
    ct = encrypt(cipher, k_enc, nonce, plaintext)
    tag = mac(k_mac, aad + ct, person=b"vbd-etm")
    return ct, tag


def open_sealed(cipher: str, k_enc: bytes, k_mac: bytes, nonce: bytes,
                ciphertext: bytes, tag: bytes, aad: bytes = b"") -> bytes:
    """Проверить MAC, затем расшифровать. MacError при несовпадении."""
    if not mac_verify(k_mac, aad + ciphertext, tag, person=b"vbd-etm"):
        raise MacError("MAC mismatch: damaged data or wrong key")
    return decrypt(cipher, k_enc, nonce, ciphertext)
