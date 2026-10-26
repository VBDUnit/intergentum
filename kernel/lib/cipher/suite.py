# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Наборы шифров и конверт (ТЗ `TZ_kernel_protected_settings` §2.1; черновик архитектуры §4).

Конверт: `magic` 4 байта | `version` 1 | `suite` 1 | соль 16 | счётчик AES 16 | одноразовое число ChaCha20 12 | тело |
подпись 32. Открытым остаётся только заголовок, подпись покрывает и его: подменить «каким набором» нельзя.

Набор 1 — каскад: `тело = открытое ⊕ поток AES-256-CTR ⊕ поток ChaCha20`. Три ключа (AES, ChaCha20, подпись) —
HKDF-SHA256 из главного ключа и соли файла с тремя разными метками: ключи независимы, и каскад стоек, пока стоек
хотя бы один из двух шифров. Соль и одноразовые числа — свежие на каждую запись (аргумент `fresh`), поэтому повтор
потока ключа невозможен по построению. Подпись — HMAC-SHA256 «сначала шифруем, потом подписываем»; при открытии
подпись сверяется до расшифровки (`hmac.compare_digest`), негодное тело не расшифровывается вовсе.

Смена набора: неизвестные `version` или `suite` — отказ с причиной; новый набор — новый номер и новая ветка здесь."""
import collections
import hashlib
import hmac

from kernel.lib.cipher import aes, chacha, kdf

MAGIC = b'\x19\x92\x09\x05'
VERSION = 1
SUITE_CASCADE = 1
KNOWN_SUITES = (SUITE_CASCADE,)
MASTER_BYTES = 32
SALT_BYTES = 16
AES_COUNTER_BYTES = aes.BLOCK_BYTES
CHACHA_NONCE_BYTES = chacha.NONCE_BYTES
#: Свежие байты одной записи: соль, начальный счётчик AES, одноразовое число ChaCha20.
FRESH_BYTES = SALT_BYTES + AES_COUNTER_BYTES + CHACHA_NONCE_BYTES
HEADER_BYTES = len(MAGIC) + 2 + FRESH_BYTES
TAG_BYTES = 32

_LABEL_AES = b'cascade-1/aes-256-ctr'
_LABEL_CHACHA = b'cascade-1/chacha20'
_LABEL_MAC = b'cascade-1/hmac-sha256'

Keys = collections.namedtuple('Keys', 'aes chacha mac')


class CipherFormatError(ValueError):
    """Байты — не конверт этого формата: короткие, чужая сигнатура, неизвестные версия или набор."""


class CipherIntegrityError(ValueError):
    """Подпись не сошлась: байты испорчены или подменены, либо ключ не тот."""


def derive_keys(master, salt):
    """Три независимых ключа набора 1 из главного ключа и соли записи."""
    prk = kdf.extract(salt, master)
    return Keys(kdf.expand(prk, _LABEL_AES, 32), kdf.expand(prk, _LABEL_CHACHA, chacha.KEY_BYTES),
                kdf.expand(prk, _LABEL_MAC, TAG_BYTES))


def _xor(left, right):
    size = len(left)
    return (int.from_bytes(left, 'big') ^ int.from_bytes(right, 'big')).to_bytes(size, 'big')


def _check_master(master):
    if not isinstance(master, (bytes, bytearray)) or len(master) != MASTER_BYTES:
        raise ValueError(f'главный ключ — {MASTER_BYTES} байта')


def _cascade(keys, counter, nonce, data):
    if not data:
        return b''
    stream = _xor(aes.ctr_keystream(keys.aes, counter, len(data)), chacha.keystream(keys.chacha, nonce, len(data)))
    return _xor(bytes(data), stream)


def seal(master, plain, fresh):
    """Зашифровать и подписать `plain` набором 1 → конверт; `fresh` — `FRESH_BYTES` свежих случайных байт."""
    _check_master(master)
    if len(fresh) != FRESH_BYTES:
        raise ValueError(f'свежих байт — ровно {FRESH_BYTES}, получено {len(fresh)}')
    fresh = bytes(fresh)
    salt, counter, nonce = fresh[:SALT_BYTES], fresh[SALT_BYTES:SALT_BYTES + AES_COUNTER_BYTES], \
        fresh[SALT_BYTES + AES_COUNTER_BYTES:]
    keys = derive_keys(master, salt)
    head = MAGIC + bytes((VERSION, SUITE_CASCADE)) + fresh
    body = _cascade(keys, counter, nonce, plain)
    return head + body + hmac.new(keys.mac, head + body, hashlib.sha256).digest()


def open_sealed(master, data):
    """Проверить подпись и расшифровать конверт → открытые байты."""
    _check_master(master)
    data = bytes(data)
    if len(data) < HEADER_BYTES + TAG_BYTES:
        raise CipherFormatError(f'конверт короче заголовка и подписи ({len(data)} байт)')
    if data[:len(MAGIC)] != MAGIC:
        raise CipherFormatError('сигнатура конверта не та')
    version, suite_id = data[len(MAGIC)], data[len(MAGIC) + 1]
    if version != VERSION:
        raise CipherFormatError(f'версия конверта {version} неизвестна (известна {VERSION})')
    if suite_id not in KNOWN_SUITES:
        raise CipherFormatError(f'набор шифров {suite_id} неизвестен (известны {KNOWN_SUITES})')
    fresh = data[len(MAGIC) + 2:HEADER_BYTES]
    salt, counter, nonce = fresh[:SALT_BYTES], fresh[SALT_BYTES:SALT_BYTES + AES_COUNTER_BYTES], \
        fresh[SALT_BYTES + AES_COUNTER_BYTES:]
    keys = derive_keys(master, salt)
    signed, tag = data[:-TAG_BYTES], data[-TAG_BYTES:]
    if not hmac.compare_digest(hmac.new(keys.mac, signed, hashlib.sha256).digest(), tag):
        raise CipherIntegrityError('подпись конверта не сошлась: байты испорчены или ключ не тот')
    return _cascade(keys, counter, nonce, data[HEADER_BYTES:-TAG_BYTES])
