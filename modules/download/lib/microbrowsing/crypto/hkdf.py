# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""HKDF (RFC 5869) и HKDF-Expand-Label / Derive-Secret из TLS 1.3 (RFC 8446 §7.1)."""

import hashlib
import hmac
import struct

__all__ = ['hkdf_extract', 'hkdf_expand', 'hkdf_expand_label', 'derive_secret']


def hkdf_extract(hash_name: str, salt: bytes, ikm: bytes) -> bytes:
    if not salt:
        salt = b'\0' * hashlib.new(hash_name).digest_size
    return hmac.new(salt, ikm, hash_name).digest()


def hkdf_expand(hash_name: str, prk: bytes, info: bytes, length: int) -> bytes:
    hlen = hashlib.new(hash_name).digest_size
    if length > 255 * hlen:
        raise ValueError('HKDF: запрошено слишком много байт')
    out = b''
    t = b''
    i = 1
    while len(out) < length:
        t = hmac.new(prk, t + info + bytes([i]), hash_name).digest()
        out += t
        i += 1
    return out[:length]


def hkdf_expand_label(hash_name: str, secret: bytes, label: bytes, context: bytes, length: int) -> bytes:
    full = b'tls13 ' + label
    info = struct.pack('>HB', length, len(full)) + full + bytes([len(context)]) + context
    return hkdf_expand(hash_name, secret, info, length)


def derive_secret(hash_name: str, secret: bytes, label: bytes, transcript_hash: bytes) -> bytes:
    return hkdf_expand_label(hash_name, secret, label, transcript_hash, len(transcript_hash))
