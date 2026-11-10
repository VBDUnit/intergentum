# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Слой записей TLS: чтение/запись, шифрование TLS 1.3 и TLS 1.2 (AEAD и AES-CBC с HMAC-SHA1)."""

import hashlib
import hmac
import struct

from ..crypto.aes import AES

from ..crypto.chacha import ChaCha20Poly1305
from ..crypto.gcm import AESGCM
from ..doors import RecvBuffer
from ..errors import ConnectionClosedError, ProtocolError
from .constants import (ALERT_BAD_RECORD_MAC, ALERT_DECODE_ERROR, ALERT_RECORD_OVERFLOW, ALERT_UNEXPECTED_MESSAGE, CT_ALERT,
                        CT_APPLICATION_DATA, CT_CHANGE_CIPHER_SPEC, CT_HANDSHAKE, MAX_PLAINTEXT)

__all__ = ['RecordLayer', 'Cipher13', 'Cipher12', 'CipherCBC', 'make_aead']


def make_aead(kind: str, key: bytes):
    if kind == 'aes-gcm':
        return AESGCM(key)
    if kind == 'chacha20-poly1305':
        return ChaCha20Poly1305(key)
    raise ValueError(f'неизвестный AEAD {kind}')


class Cipher13:
    """Защита записей TLS 1.3 (RFC 8446 §5.2–5.3)."""

    __slots__ = ('aead', 'iv', 'seq')
    overhead = 256  # RFC 8446 §5.2: шифротекст не длиннее 2^14 + 256

    def __init__(self, kind, key, iv):
        self.aead = make_aead(kind, key)
        self.iv = int.from_bytes(iv, 'big')
        self.seq = 0

    def _nonce(self):
        n = (self.iv ^ self.seq).to_bytes(12, 'big')
        self.seq += 1
        if self.seq >= 1 << 64:
            raise ProtocolError('исчерпан счётчик записей TLS')
        return n

    def seal(self, ctype: int, data: bytes) -> bytes:
        inner = data + bytes([ctype])
        length = len(inner) + 16
        header = struct.pack('>BHH', CT_APPLICATION_DATA, 0x0303, length)
        return header + self.aead.encrypt(self._nonce(), inner, header)

    def open(self, header: bytes, ctype: int, payload: bytes):
        if ctype != CT_APPLICATION_DATA:
            raise ProtocolError(f'зашифрованная запись с внешним типом {ctype}', alert=ALERT_UNEXPECTED_MESSAGE)
        inner = self.aead.decrypt(self._nonce(), payload, header)
        i = len(inner) - 1
        while i >= 0 and inner[i] == 0:
            i -= 1
        if i < 0:
            raise ProtocolError('запись TLS 1.3 без типа содержимого', alert=ALERT_UNEXPECTED_MESSAGE)
        if i > MAX_PLAINTEXT:
            raise ProtocolError('открытый текст записи больше 2^14', alert=ALERT_RECORD_OVERFLOW)
        return inner[i], inner[:i]


class Cipher12:
    """Защита записей TLS 1.2 для AEAD: AES-GCM (RFC 5288) и ChaCha20-Poly1305 (RFC 7905)."""

    __slots__ = ('aead', 'kind', 'iv', 'seq')
    overhead = 2048  # RFC 5246 §6.2.3

    def __init__(self, kind, key, iv):
        self.aead = make_aead(kind, key)
        self.kind = kind
        self.iv = iv
        self.seq = 0

    def _aad(self, ctype, length):
        return struct.pack('>QBHH', self.seq, ctype, 0x0303, length)

    def seal(self, ctype, data):
        aad = self._aad(ctype, len(data))
        if self.kind == 'aes-gcm':
            explicit = self.seq.to_bytes(8, 'big')
            nonce = self.iv + explicit
            body = explicit + self.aead.encrypt(nonce, data, aad)
        else:
            nonce = (int.from_bytes(self.iv, 'big') ^ self.seq).to_bytes(12, 'big')
            body = self.aead.encrypt(nonce, data, aad)
        self.seq += 1
        return struct.pack('>BHH', ctype, 0x0303, len(body)) + body

    def open(self, header, ctype, payload):
        if self.kind == 'aes-gcm':
            if len(payload) < 24:
                raise ProtocolError('запись TLS 1.2 короче минимума', alert=ALERT_DECODE_ERROR)
            nonce = self.iv + payload[:8]
            ct = payload[8:]
        else:
            nonce = (int.from_bytes(self.iv, 'big') ^ self.seq).to_bytes(12, 'big')
            ct = payload
        if len(ct) < 16:
            raise ProtocolError('запись TLS 1.2 короче тега', alert=ALERT_DECODE_ERROR)
        aad = self._aad(ctype, len(ct) - 16)
        data = self.aead.decrypt(nonce, ct, aad)
        self.seq += 1
        if len(data) > MAX_PLAINTEXT:
            raise ProtocolError('открытый текст записи больше 2^14', alert=ALERT_RECORD_OVERFLOW)
        return ctype, data


class CipherCBC:
    """TLS 1.2 AES-CBC + HMAC-SHA1, «MAC, затем шифрование» (RFC 5246 §6.2.3.2), явный IV в каждой записи.

    Проверка дополнения и MAC — без раннего выхода: MAC считается всегда, дополнение сверяется целиком
    через compare_digest, ошибка у всех одна (bad_record_mac). Соединение после неё рвётся — второй
    попытки «оракулу» не дадим.
    """

    __slots__ = ('aes', 'mac_key', 'seq', 'random_bytes')
    overhead = 2048
    MAC_LEN = 20

    def __init__(self, key, mac_key, random_bytes):
        self.aes = AES(key)
        self.mac_key = mac_key
        self.seq = 0
        self.random_bytes = random_bytes

    def _mac(self, ctype, data):
        head = struct.pack('>QBHH', self.seq, ctype, 0x0303, len(data))
        return hmac.new(self.mac_key, head + data, hashlib.sha1).digest()

    def seal(self, ctype, data):
        mac = self._mac(ctype, data)
        n = len(data) + self.MAC_LEN + 1
        pad = (16 - n % 16) % 16
        plain = data + mac + bytes([pad]) * (pad + 1)
        iv = self.random_bytes(16)
        if len(iv) != 16:
            raise ValueError('дверь random_bytes вернула не 16 байт')
        body = iv + self.aes.cbc_encrypt(iv, plain)
        self.seq += 1
        return struct.pack('>BHH', ctype, 0x0303, len(body)) + body

    def open(self, header, ctype, payload):
        # минимум: IV + один блок, в который влезли MAC (20) и байт длины дополнения → 16 + 32
        if len(payload) < 48 or len(payload) % 16:
            raise ProtocolError('запись TLS 1.2 (CBC) неверной длины', alert=ALERT_BAD_RECORD_MAC)
        plain = self.aes.cbc_decrypt(payload[:16], payload[16:])
        pad = plain[-1]
        good = pad + 1 + self.MAC_LEN <= len(plain)
        cut = pad + 1 if good else 1
        pad_ok = hmac.compare_digest(plain[-cut:], bytes([pad]) * cut)
        data = plain[:len(plain) - cut - self.MAC_LEN]
        mac = plain[len(plain) - cut - self.MAC_LEN:len(plain) - cut]
        mac_ok = hmac.compare_digest(mac, self._mac(ctype, data))
        if not (good and pad_ok and mac_ok):
            raise ProtocolError('запись TLS 1.2 (CBC) не прошла проверку', alert=ALERT_BAD_RECORD_MAC)
        self.seq += 1
        if len(data) > MAX_PLAINTEXT:
            raise ProtocolError('открытый текст записи больше 2^14', alert=ALERT_RECORD_OVERFLOW)
        return ctype, data


class RecordLayer:
    """Записи поверх дверей. Расшифрованные записи отдаёт как (тип, данные)."""

    def __init__(self, doors, handle):
        self.doors = doors
        self.handle = handle
        self.rx = RecvBuffer(doors, handle)
        self.read_cipher = None
        self.write_cipher = None
        self.allow_ccs = True  # ChangeCipherSpec допустим только во время рукопожатия
        self.skip_ccs = True   # TLS 1.3: служебный CCS (режим совместимости) — пропускать; TLS 1.2 — отдавать

    def read_record(self, timeout: float):
        """Следующая запись: (тип, данные) или None, если собеседник закрыл соединение на границе записи."""
        while True:
            header = self.rx.read_exact(5, timeout)
            if header is None:
                if self.rx.available():
                    raise ConnectionClosedError('соединение закрыто посреди заголовка записи TLS')
                return None
            ctype, version, length = struct.unpack('>BHH', header)
            if ctype not in (CT_CHANGE_CIPHER_SPEC, CT_ALERT, CT_HANDSHAKE, CT_APPLICATION_DATA):
                raise ProtocolError(f'неизвестный тип записи TLS {ctype} (это точно TLS?)',
                                    alert=ALERT_UNEXPECTED_MESSAGE)
            if version >> 8 != 3:
                raise ProtocolError(f'неверная версия записи TLS 0x{version:04x}', alert=ALERT_DECODE_ERROR)
            limit = MAX_PLAINTEXT + self.read_cipher.overhead if self.read_cipher is not None else MAX_PLAINTEXT
            if length > limit:
                raise ProtocolError(f'запись TLS длиной {length} больше допустимого {limit}',
                                    alert=ALERT_RECORD_OVERFLOW)
            payload = self.rx.read_exact(length, timeout)
            if payload is None:
                raise ConnectionClosedError('соединение закрыто посреди записи TLS')
            if ctype == CT_CHANGE_CIPHER_SPEC:
                if not self.allow_ccs or payload != b'\x01':
                    raise ProtocolError('неожиданный ChangeCipherSpec', alert=ALERT_UNEXPECTED_MESSAGE)
                if self.skip_ccs:
                    continue
                return ctype, payload
            if self.read_cipher is not None:
                ctype, payload = self.read_cipher.open(header, ctype, payload)
                if ctype == CT_CHANGE_CIPHER_SPEC:
                    raise ProtocolError('ChangeCipherSpec внутри шифрованной записи',
                                        alert=ALERT_UNEXPECTED_MESSAGE)
            if not payload and ctype != CT_APPLICATION_DATA:
                raise ProtocolError(f'пустая запись типа {ctype}', alert=ALERT_UNEXPECTED_MESSAGE)
            return ctype, payload

    def write(self, ctype: int, data: bytes, timeout: float, record_version: int = 0x0303):
        out = []
        for i in range(0, max(len(data), 1), MAX_PLAINTEXT):
            chunk = data[i:i + MAX_PLAINTEXT]
            if self.write_cipher is None:
                out.append(struct.pack('>BHH', ctype, record_version, len(chunk)) + chunk)
            else:
                out.append(self.write_cipher.seal(ctype, chunk))
        self.doors.send(self.handle, b''.join(out), timeout)

    def write_raw(self, data: bytes, timeout: float):
        self.doors.send(self.handle, data, timeout)
