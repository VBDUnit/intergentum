# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ChaCha20, Poly1305 и AEAD ChaCha20-Poly1305 (RFC 8439).

ChaCha20 считается для многих блоков разом: каждое из 16 слов состояния — большое целое, в котором
N «дорожек» по 64 бита, в младших 32 битах каждой — слово своего блока. Сложение по модулю 2^32 —
обычное сложение и маска (перенос уходит в старшую половину дорожки и срезается), XOR — как есть,
поворот — два сдвига и маска. Так все операции идут на скорости C над N блоками сразу.
"""

import hmac
import struct

from .errors import InvalidTag

__all__ = ['chacha20_block', 'chacha20_xor', 'poly1305', 'ChaCha20Poly1305']

_CONST = (0x61707865, 0x3320646E, 0x79622D32, 0x6B206574)
_P1305 = (1 << 130) - 5


def _ones(n: int) -> int:
    """Единица в младшем бите каждой из n 64-битных дорожек."""
    return int.from_bytes(b'\x01\0\0\0\0\0\0\0' * n, 'little')


def _keystream(key: bytes, counter: int, nonce: bytes, n: int) -> bytes:
    """n блоков ключевого потока (64n байт)."""
    k = struct.unpack('<8I', key)
    nw = struct.unpack('<3I', nonce)
    ones = _ones(n)
    m = 0xFFFFFFFF * ones  # маска младших 32 бит в каждой дорожке
    if counter + n > 0x100000000:
        raise ValueError('ChaCha20: счётчик блоков переполнился')
    ctr = int.from_bytes(struct.pack(f'<{2 * n}I', *[v for c in range(counter, counter + n) for v in (c, 0)]),
                         'little')
    init = [c * ones for c in _CONST] + [w * ones for w in k] + [ctr] + [w * ones for w in nw]
    x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15 = init

    for _ in range(10):
        # столбцы
        x0 = (x0 + x4) & m; x12 ^= x0; x12 = ((x12 << 16) | (x12 >> 16)) & m  # noqa: E702
        x8 = (x8 + x12) & m; x4 ^= x8; x4 = ((x4 << 12) | (x4 >> 20)) & m  # noqa: E702
        x0 = (x0 + x4) & m; x12 ^= x0; x12 = ((x12 << 8) | (x12 >> 24)) & m  # noqa: E702
        x8 = (x8 + x12) & m; x4 ^= x8; x4 = ((x4 << 7) | (x4 >> 25)) & m  # noqa: E702
        x1 = (x1 + x5) & m; x13 ^= x1; x13 = ((x13 << 16) | (x13 >> 16)) & m  # noqa: E702
        x9 = (x9 + x13) & m; x5 ^= x9; x5 = ((x5 << 12) | (x5 >> 20)) & m  # noqa: E702
        x1 = (x1 + x5) & m; x13 ^= x1; x13 = ((x13 << 8) | (x13 >> 24)) & m  # noqa: E702
        x9 = (x9 + x13) & m; x5 ^= x9; x5 = ((x5 << 7) | (x5 >> 25)) & m  # noqa: E702
        x2 = (x2 + x6) & m; x14 ^= x2; x14 = ((x14 << 16) | (x14 >> 16)) & m  # noqa: E702
        x10 = (x10 + x14) & m; x6 ^= x10; x6 = ((x6 << 12) | (x6 >> 20)) & m  # noqa: E702
        x2 = (x2 + x6) & m; x14 ^= x2; x14 = ((x14 << 8) | (x14 >> 24)) & m  # noqa: E702
        x10 = (x10 + x14) & m; x6 ^= x10; x6 = ((x6 << 7) | (x6 >> 25)) & m  # noqa: E702
        x3 = (x3 + x7) & m; x15 ^= x3; x15 = ((x15 << 16) | (x15 >> 16)) & m  # noqa: E702
        x11 = (x11 + x15) & m; x7 ^= x11; x7 = ((x7 << 12) | (x7 >> 20)) & m  # noqa: E702
        x3 = (x3 + x7) & m; x15 ^= x3; x15 = ((x15 << 8) | (x15 >> 24)) & m  # noqa: E702
        x11 = (x11 + x15) & m; x7 ^= x11; x7 = ((x7 << 7) | (x7 >> 25)) & m  # noqa: E702
        # диагонали
        x0 = (x0 + x5) & m; x15 ^= x0; x15 = ((x15 << 16) | (x15 >> 16)) & m  # noqa: E702
        x10 = (x10 + x15) & m; x5 ^= x10; x5 = ((x5 << 12) | (x5 >> 20)) & m  # noqa: E702
        x0 = (x0 + x5) & m; x15 ^= x0; x15 = ((x15 << 8) | (x15 >> 24)) & m  # noqa: E702
        x10 = (x10 + x15) & m; x5 ^= x10; x5 = ((x5 << 7) | (x5 >> 25)) & m  # noqa: E702
        x1 = (x1 + x6) & m; x12 ^= x1; x12 = ((x12 << 16) | (x12 >> 16)) & m  # noqa: E702
        x11 = (x11 + x12) & m; x6 ^= x11; x6 = ((x6 << 12) | (x6 >> 20)) & m  # noqa: E702
        x1 = (x1 + x6) & m; x12 ^= x1; x12 = ((x12 << 8) | (x12 >> 24)) & m  # noqa: E702
        x11 = (x11 + x12) & m; x6 ^= x11; x6 = ((x6 << 7) | (x6 >> 25)) & m  # noqa: E702
        x2 = (x2 + x7) & m; x13 ^= x2; x13 = ((x13 << 16) | (x13 >> 16)) & m  # noqa: E702
        x8 = (x8 + x13) & m; x7 ^= x8; x7 = ((x7 << 12) | (x7 >> 20)) & m  # noqa: E702
        x2 = (x2 + x7) & m; x13 ^= x2; x13 = ((x13 << 8) | (x13 >> 24)) & m  # noqa: E702
        x8 = (x8 + x13) & m; x7 ^= x8; x7 = ((x7 << 7) | (x7 >> 25)) & m  # noqa: E702
        x3 = (x3 + x4) & m; x14 ^= x3; x14 = ((x14 << 16) | (x14 >> 16)) & m  # noqa: E702
        x9 = (x9 + x14) & m; x4 ^= x9; x4 = ((x4 << 12) | (x4 >> 20)) & m  # noqa: E702
        x3 = (x3 + x4) & m; x14 ^= x3; x14 = ((x14 << 8) | (x14 >> 24)) & m  # noqa: E702
        x9 = (x9 + x14) & m; x4 ^= x9; x4 = ((x4 << 7) | (x4 >> 25)) & m  # noqa: E702

    final = (x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15)
    out = bytearray(64 * n)
    for j in range(16):
        w = ((final[j] + init[j]) & m).to_bytes(8 * n, 'little')
        for b in range(4):
            out[4 * j + b::64] = w[b::8]
    return bytes(out)


def chacha20_block(key: bytes, counter: int, nonce: bytes) -> bytes:
    return _keystream(key, counter, nonce, 1)


def chacha20_xor(key: bytes, counter: int, nonce: bytes, data: bytes) -> bytes:
    if len(key) != 32 or len(nonce) != 12:
        raise ValueError('ChaCha20: ключ 32 байта, nonce 12 байт')
    out = []
    step = 1024 * 64
    for off in range(0, len(data), step):
        chunk = data[off:off + step]
        nb = (len(chunk) + 63) // 64
        ks = _keystream(key, counter, nonce, nb)
        counter += nb
        m = len(chunk)
        out.append((int.from_bytes(chunk, 'little') ^ int.from_bytes(ks[:m], 'little')).to_bytes(m, 'little'))
    return b''.join(out)


def poly1305(key: bytes, msg: bytes) -> bytes:
    r = int.from_bytes(key[:16], 'little') & 0x0FFFFFFC0FFFFFFC0FFFFFFC0FFFFFFF
    s = int.from_bytes(key[16:32], 'little')
    acc = 0
    p = _P1305
    n = len(msg)
    full = n - n % 16
    fb = int.from_bytes
    hibit = 1 << 128
    for i in range(0, full, 16):
        acc = ((acc + (fb(msg[i:i + 16], 'little') | hibit)) * r) % p
    if full != n:
        tail = msg[full:]
        acc = ((acc + (fb(tail, 'little') | (1 << (8 * len(tail))))) * r) % p
    return ((acc + s) & ((1 << 128) - 1)).to_bytes(16, 'little')


def _pad16(n: int) -> bytes:
    return b'\0' * ((-n) % 16)


class ChaCha20Poly1305:
    """AEAD ChaCha20-Poly1305 (RFC 8439 §2.8). encrypt/decrypt — ciphertext||tag."""

    __slots__ = ('_key',)

    def __init__(self, key: bytes):
        if len(key) != 32:
            raise ValueError('ключ ChaCha20-Poly1305 — 32 байта')
        self._key = bytes(key)

    def _tag(self, nonce, aad, ct):
        otk = _keystream(self._key, 0, nonce, 1)[:32]
        mac_data = aad + _pad16(len(aad)) + ct + _pad16(len(ct)) + struct.pack('<QQ', len(aad), len(ct))
        return poly1305(otk, mac_data)

    def encrypt(self, nonce: bytes, plaintext: bytes, aad: bytes = b'') -> bytes:
        if len(nonce) != 12:
            raise ValueError('nonce ChaCha20-Poly1305 — 12 байт')
        ct = chacha20_xor(self._key, 1, nonce, plaintext)
        return ct + self._tag(nonce, aad, ct)

    def decrypt(self, nonce: bytes, data: bytes, aad: bytes = b'') -> bytes:
        if len(nonce) != 12:
            raise ValueError('nonce ChaCha20-Poly1305 — 12 байт')
        if len(data) < 16:
            raise InvalidTag('ChaCha20-Poly1305: данные короче тега')
        ct, tag = data[:-16], data[-16:]
        if not hmac.compare_digest(self._tag(nonce, aad, ct), tag):
            raise InvalidTag('ChaCha20-Poly1305: тег не совпал')
        return chacha20_xor(self._key, 1, nonce, ct)
