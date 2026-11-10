# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сборка ClientHello по профилю браузера (§15.1 ТЗ).

Случайность — только из переданной функции random_bytes (дверь). Порядок расширений перемешивается
на каждое соединение, как у Chrome: GREASE-расширения стоят на своих местах из профиля, остальные
перемешиваются; pre_shared_key (возобновление) ставится самым последним (RFC 8446 §4.2.11) — после
завершающего GREASE, как в захвате Chrome.
"""

import struct

from ..profile import GREASE, Profile
from ..x509.verify import parse_ip
from .constants import EXT_COOKIE, EXT_PRE_SHARED_KEY, HS_CLIENT_HELLO

__all__ = ['GreaseValues', 'HelloBuilder', 'u8_bytes', 'u16_bytes', 'u24_bytes']


def u8_bytes(b: bytes) -> bytes:
    return bytes([len(b)]) + b


def u16_bytes(b: bytes) -> bytes:
    return struct.pack('>H', len(b)) + b


def u24_bytes(b: bytes) -> bytes:
    return len(b).to_bytes(3, 'big') + b


class GreaseValues:
    """Значения GREASE на соединение: по слоту — своё случайное 0x?A?A (как в BoringSSL)."""

    __slots__ = ('values',)

    def __init__(self, random_bytes):
        seed = random_bytes(8)
        vals = {}
        for i, slot in enumerate(('cipher', 'group', 'ext1', 'ext2', 'version', 'sigalg')):
            v = (seed[i] & 0xF0) | 0x0A
            vals[slot] = (v << 8) | v
        if vals['ext2'] == vals['ext1']:
            vals['ext2'] ^= 0x1010
        self.values = vals

    def __getitem__(self, slot):
        return self.values[slot]


def _shuffle(items, random_bytes):
    """Перемешивание Фишера–Йетса на случайности двери (без смещения: отбор с отказами)."""
    items = list(items)
    n = len(items)
    if n < 2:
        return items
    rnd = random_bytes(4 * n * 2)
    pos = 0
    for i in range(n - 1, 0, -1):
        bound = i + 1
        limit = (1 << 32) - ((1 << 32) % bound)
        while True:
            if pos + 4 > len(rnd):
                rnd = random_bytes(4 * n)
                pos = 0
            r = int.from_bytes(rnd[pos:pos + 4], 'big')
            pos += 4
            if r < limit:
                break
        j = r % bound
        items[i], items[j] = items[j], items[i]
    return items


class HelloBuilder:
    """Собирает ClientHello. Один объект — на одно соединение (держит GREASE, порядок, random, session_id)."""

    def __init__(self, profile: Profile, host: str, alpn, random_bytes):
        self.p = profile.tls
        self.host = host
        self.alpn = tuple(alpn)
        self.random_bytes = random_bytes
        self.grease = GreaseValues(random_bytes)
        self.client_random = random_bytes(32)
        self.session_id = random_bytes(self.p.session_id_length)
        self.sni = None if parse_ip(host) is not None else host.rstrip('.').encode('idna').lower()
        exts = list(self.p.extensions)
        if self.p.permute_extensions:
            movable_idx = [i for i, e in enumerate(exts) if e.type != GREASE and e.type != EXT_PRE_SHARED_KEY]
            shuffled = _shuffle([exts[i] for i in movable_idx], random_bytes)
            for i, e in zip(movable_idx, shuffled):
                exts[i] = e
        self.order = tuple(exts)
        self.ech_payload_len = None
        self.ech_bytes = None

    # --- значения с подставленным GREASE ---
    def _codes(self, lst, slot):
        return [self.grease[slot] if v == GREASE else v for v in lst]

    def ciphers(self):
        return self._codes(self.p.ciphers, 'cipher')

    def offered_ciphers(self):
        return [c for c in self.p.ciphers if c != GREASE]

    def groups(self):
        return self._codes(self.p.groups, 'group')

    def sig_algs(self):
        return self._codes(self.p.signature_algorithms, 'sigalg')

    def offered_sig_algs(self):
        return [s for s in self.p.signature_algorithms if s != GREASE]

    def offered_versions(self):
        return [v for v in self.p.versions if v != GREASE]

    def alps_protocols(self):
        return [a for a in self.p.alps if a in self.alpn]

    # --- построители содержимого расширений ---
    def _ext_body(self, spec, key_shares, cookie):
        b = spec.build
        if not b:
            return bytes.fromhex(spec.data)
        if b == 'server_name':
            if self.sni is None:
                return None
            name = self.sni
            return u16_bytes(b'\x00' + u16_bytes(name))
        if b == 'supported_groups':
            return u16_bytes(b''.join(struct.pack('>H', g) for g in self.groups()))
        if b == 'signature_algorithms':
            return u16_bytes(b''.join(struct.pack('>H', s) for s in self.sig_algs()))
        if b == 'supported_versions':
            return u8_bytes(b''.join(struct.pack('>H', v) for v in self._codes(self.p.versions, 'version')))
        if b == 'key_share':
            entries = []
            for group, data in key_shares:
                entries.append(struct.pack('>H', group) + u16_bytes(data))
            return u16_bytes(b''.join(entries))
        if b == 'alpn':
            if not self.alpn:
                return None
            return u16_bytes(b''.join(u8_bytes(a.encode('ascii')) for a in self.alpn))
        if b == 'alps':
            protos = self.alps_protocols()
            if not protos:
                return None
            return u16_bytes(b''.join(u8_bytes(a.encode('ascii')) for a in protos))
        if b == 'ech_grease':
            return self._ech_grease()
        if b == 'padding':
            return b''  # длина вычисляется после сборки (см. build)
        raise ValueError(f'неизвестный построитель расширения {b!r}')

    def _ech_grease(self):
        """GREASE-ECH (draft-ietf-tls-esni §6.2): внешний ECHClientHello со случайным содержимым."""
        if self.ech_bytes is not None:
            return self.ech_bytes
        params = dict(self.p.ech_grease)
        if not params:
            return None
        kdf = params.get('kdf', 1)
        aead = params.get('aead', 1)
        enc_len = params.get('enc_len', 32)
        lens = params.get('payload_lens', (144, 176, 208, 240))
        pick = self.random_bytes(1)[0] % len(lens)
        payload_len = lens[pick]
        config_id = self.random_bytes(1)
        body = (b'\x00' + struct.pack('>HH', kdf, aead) + config_id + u16_bytes(self.random_bytes(enc_len)) +
                u16_bytes(self.random_bytes(payload_len)))
        self.ech_bytes = body
        return body

    def build(self, key_shares, cookie: bytes | None = None, psk=None) -> bytes:
        """Сообщение ClientHello целиком (с заголовком рукопожатия).

        psk — (identity, obfuscated_age, длина binder, binder_fn): binder_fn получает ClientHello, обрезанный
        перед списком binders (RFC 8446 §4.2.11.2), и возвращает binder.
        """
        exts = []
        pad_index = None
        for spec in self.order:
            body = self._ext_body(spec, key_shares, cookie)
            if body is None:
                continue
            t = self.grease[spec.slot] if spec.type == GREASE else spec.type
            if spec.build == 'padding':
                pad_index = len(exts)
            exts.append([t, body])
        if cookie is not None:
            # cookie (RFC 8446 §4.2.2) — только во втором ClientHello; ставим перед последним GREASE, как BoringSSL
            pos = len(exts) - 1 if exts and self.order[-1].type == GREASE else len(exts)
            exts.insert(pos, [EXT_COOKIE, u16_bytes(cookie)])
            if pad_index is not None and pad_index >= pos:
                pad_index += 1
        if psk is not None:
            identity, age, blen, _ = psk
            ids = u16_bytes(u16_bytes(identity) + struct.pack('>I', age))
            exts.append([EXT_PRE_SHARED_KEY, ids + u16_bytes(u8_bytes(b'\x00' * blen))])

        def assemble():
            ext_bytes = b''.join(struct.pack('>H', t) + u16_bytes(b) for t, b in exts)
            body = (struct.pack('>H', self.p.legacy_version) + self.client_random + u8_bytes(self.session_id) +
                    u16_bytes(b''.join(struct.pack('>H', c) for c in self.ciphers())) +
                    u8_bytes(bytes(self.p.compression_methods)) + u16_bytes(ext_bytes))
            return body

        body = assemble()
        if pad_index is not None:
            # правило BoringSSL: если длина Hello (с заголовком) в (0xFF, 0x200), добить до 0x200
            rules = dict(self.p.padding)
            lo, target = rules.get('min', 0xFF), rules.get('target', 0x200)
            n = len(body) + 4
            if lo < n < target:
                need = target - n
                need = need - 4 if need >= 5 else 1
                exts[pad_index][1] = b'\x00' * need
            else:
                del exts[pad_index]
            body = assemble()
        msg = bytes([HS_CLIENT_HELLO]) + u24_bytes(body)
        if psk is not None:
            blen, binder_fn = psk[2], psk[3]
            truncated = msg[:-(3 + blen)]
            binder = binder_fn(truncated)
            if len(binder) != blen:
                raise ValueError('binder неверной длины')
            msg = truncated + u16_bytes(u8_bytes(binder))
        return msg

    def ext_types(self):
        return [self.grease[s.slot] if s.type == GREASE else s.type for s in self.order]

