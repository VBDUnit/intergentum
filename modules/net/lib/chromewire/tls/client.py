# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Клиент TLS 1.3 (RFC 8446) и TLS 1.2 (RFC 5246, только ECDHE + AEAD) с ClientHello браузера.

Порядок рукопожатия TLS 1.3 — как у Chrome (BoringSSL в режиме совместимости с посредниками):
  ClientHello → [HelloRetryRequest → CCS → ClientHello 2] → ServerHello → (CCS перед первой шифрованной
  посылкой клиента) → EncryptedExtensions → Certificate | CompressedCertificate → CertificateVerify →
  Finished → [EncryptedExtensions клиента с ALPS] → [пустой Certificate, если просили] → Finished клиента.
"""

import hashlib
import hmac
import struct

from .._const import FrozenMap
from ..brotli import BrotliError, brotli_decompress
from ..crypto.ec import P256, P384, decode_der_signature, ecdsa_verify
from ..crypto.errors import InvalidSignature
from ..crypto.hkdf import derive_secret, hkdf_expand_label, hkdf_extract
from ..crypto.rsa import rsa_encrypt_pkcs1, rsa_verify_pkcs1, rsa_verify_pss
from ..errors import (CertificateError, ConnectionClosedError, ProtocolError, TLSAlertError, UnsupportedError)
from ..veg import own_process
from ..x509.verify import verify_server_chain
from .constants import (ALERT_BAD_CERTIFICATE, ALERT_CERTIFICATE_EXPIRED, ALERT_CLOSE_NOTIFY, ALERT_DECODE_ERROR,
                        ALERT_DECRYPT_ERROR, ALERT_HANDSHAKE_FAILURE, ALERT_ILLEGAL_PARAMETER,
                        ALERT_MISSING_EXTENSION, ALERT_PROTOCOL_VERSION, ALERT_UNEXPECTED_MESSAGE, ALERT_UNKNOWN_CA,
                        ALERT_UNSUPPORTED_EXTENSION, CIPHER_NAMES_OTHER, CIPHERS12, CIPHERS13, CT_ALERT,
                        CT_APPLICATION_DATA, CT_CHANGE_CIPHER_SPEC, CT_HANDSHAKE, DOWNGRADE_TLS11, DOWNGRADE_TLS12,
                        EXT_ALPN, EXT_COOKIE, EXT_EXTENDED_MASTER_SECRET, EXT_KEY_SHARE, EXT_PRE_SHARED_KEY,
                        EXT_RENEGOTIATION_INFO, EXT_SUPPORTED_VERSIONS, GROUP_X25519MLKEM768, HRR_RANDOM,
                        HS_CERTIFICATE, HS_CERTIFICATE_REQUEST, HS_CERTIFICATE_STATUS, HS_CERTIFICATE_VERIFY,
                        HS_CLIENT_KEY_EXCHANGE, HS_COMPRESSED_CERTIFICATE, HS_ENCRYPTED_EXTENSIONS, HS_FINISHED,
                        HS_KEY_UPDATE, HS_MESSAGE_HASH, HS_NEW_SESSION_TICKET, HS_SERVER_HELLO,
                        HS_SERVER_HELLO_DONE, HS_SERVER_KEY_EXCHANGE, TLS12, TLS13)
from .hello import HelloBuilder, u8_bytes, u16_bytes, u24_bytes
from .keyshare import SUPPORTED_GROUPS, KeyShare
from .record import Cipher12, Cipher13, CipherCBC, RecordLayer
from .ticket import MAX_TICKET_LIFETIME, Ticket

__all__ = ['TLSClient', 'Reader']

MAX_CERT_UNCOMPRESSED = 16 << 20
# Цена генерации ключа / общего секрета (единица ≈ микросекунда честной работы — грубо и с запасом)
_KEYGEN_COST = FrozenMap({0x11EC: 6000, 0x001D: 1500, 0x0017: 3000, 0x0018: 6000})
MSG_CCS = -1  # «сообщение» ChangeCipherSpec в потоке рукопожатия TLS 1.2 (не путать с Finished = 20)


class Reader:
    """Разбор полей сообщения с проверкой границ; нарушение — ProtocolError(decode_error)."""

    __slots__ = ('d', 'p', 'what')

    def __init__(self, data: bytes, what: str):
        self.d = data
        self.p = 0
        self.what = what

    def _need(self, n):
        if self.p + n > len(self.d):
            raise ProtocolError(f'{self.what}: данные оборваны', alert=ALERT_DECODE_ERROR)

    def u8(self):
        self._need(1)
        v = self.d[self.p]
        self.p += 1
        return v

    def u16(self):
        self._need(2)
        v = struct.unpack_from('>H', self.d, self.p)[0]
        self.p += 2
        return v

    def u24(self):
        self._need(3)
        v = int.from_bytes(self.d[self.p:self.p + 3], 'big')
        self.p += 3
        return v

    def take(self, n):
        self._need(n)
        v = self.d[self.p:self.p + n]
        self.p += n
        return bytes(v)

    def vec8(self):
        return self.take(self.u8())

    def vec16(self):
        return self.take(self.u16())

    def vec24(self):
        return self.take(self.u24())

    def done(self):
        return self.p >= len(self.d)

    def end(self):
        if self.p != len(self.d):
            raise ProtocolError(f'{self.what}: лишние байты', alert=ALERT_DECODE_ERROR)

    def extensions(self):
        """Список расширений → словарь {тип: данные}; повтор — illegal_parameter."""
        data = Reader(self.vec16(), self.what + ' (расширения)')
        out = {}
        while not data.done():
            t = data.u16()
            body = data.vec16()
            if t in out:
                raise ProtocolError(f'{self.what}: расширение {t} повторяется', alert=ALERT_ILLEGAL_PARAMETER)
            out[t] = body
        return out


# алгоритмы подписи: код → (вид, хеш, обязательная кривая для TLS 1.3)
_SIG = FrozenMap({
    0x0403: ('ecdsa', 'sha256', P256), 0x0503: ('ecdsa', 'sha384', P384), 0x0603: ('ecdsa', 'sha512', None),
    0x0804: ('rsa-pss', 'sha256', None), 0x0805: ('rsa-pss', 'sha384', None), 0x0806: ('rsa-pss', 'sha512', None),
    0x0401: ('rsa-pkcs1', 'sha256', None), 0x0501: ('rsa-pkcs1', 'sha384', None),
    0x0601: ('rsa-pkcs1', 'sha512', None), 0x0201: ('rsa-pkcs1', 'sha1', None), 0x0203: ('ecdsa', 'sha1', None),
})
_SIG_NAMES_UNSUPPORTED = FrozenMap({0x0904: 'ML-DSA-44', 0x0905: 'ML-DSA-65', 0x0906: 'ML-DSA-87', 0x0807: 'Ed25519'})


_OLD_VERSIONS = FrozenMap({0x0300: 'SSL 3.0', 0x0301: 'TLS 1.0', 0x0302: 'TLS 1.1'})
_GROUP_NAMES = FrozenMap({0x0019: 'secp521r1', 0x001E: 'x448', 0x0100: 'ffdhe2048', 0x0101: 'ffdhe3072',
                          0x0102: 'ffdhe4096', 0x11EB: 'SecP256r1MLKEM768', 0x11ED: 'SecP384r1MLKEM1024',
                          0x0200: 'MLKEM512', 0x0201: 'MLKEM768', 0x0202: 'MLKEM1024'})


def _group_name(g: int) -> str:
    return _GROUP_NAMES.get(g, f'0x{g:04x}')


def _prf12(hash_name, secret, label, seed, n):
    """PRF TLS 1.2 (RFC 5246 §5): P_hash."""
    seed = label + seed
    out = b''
    a = seed
    while len(out) < n:
        a = hmac.new(secret, a, hash_name).digest()
        out += hmac.new(secret, a + seed, hash_name).digest()
    return out[:n]


class TLSClient:
    """Одно TLS-соединение поверх ручки двери. Состояние — только в объекте."""

    def __init__(self, doors, handle, host: str, profile, alpn, timeout: float, ticket=None, on_ticket=None):
        self.doors = doors
        self.handle = handle
        self.host = host
        self.profile = profile
        self.alpn_offer = tuple(alpn)
        self.timeout = timeout
        self.rl = RecordLayer(doors, handle)
        self.version = None
        self.cipher_suite = None
        self.cipher_name = None
        self.alpn = None
        self.alps_server = None
        self.peer_certificate = None
        self.peer_chain = None
        self.key_group = None
        self.closed = False
        self.eof = False
        self.ccs_sent = False
        self._hs_buf = bytearray()
        self._transcript = bytearray()
        self._hash = None
        self._app_secret_r = None
        self._app_secret_w = None
        self._aead_kind = None
        self._keylen = None
        self._hs_charged = 0
        self._own_proc = None
        self.ticket = ticket          # билет для попытки возобновления (одноразовый) или None
        self.on_ticket = on_ticket    # куда отдавать новые билеты (обычно — хранилище сессии)
        self.resumed = False
        self.extended_master_secret = None  # TLS 1.2: согласован ли RFC 7627
        self._res_master = None
        self._auth_time = None        # когда проверен сертификат (полное рукопожатие) — переходит в билеты
        self._psk_offered = False

    def _p(self):
        """Текущий процесс (из дверей сессии); если двери без процесса — свой (самовооружённость)."""
        p = getattr(self.doors, 'proc', None)
        if p is None:
            if self._own_proc is None:
                self._own_proc = own_process(None, 'TLS', self.doors.now)
            p = self._own_proc
        return p

    # --- служебное ---
    def _th(self) -> bytes:
        return hashlib.new(self._hash, bytes(self._transcript)).digest()

    def _send_alert(self, desc: int, level: int = 2):
        try:
            self.rl.write(CT_ALERT, bytes([level, desc]), self.timeout)
        except OSError:
            pass  # отправить алерт — вежливость; если соединение уже мертво, причина ошибки важнее

    def _fail(self, exc):
        """Отправить алерт по исключению и поднять его."""
        alert = getattr(exc, 'alert', None)
        if isinstance(exc, CertificateError):
            r = exc.reason
            alert = ALERT_CERTIFICATE_EXPIRED if ('истёк' in r or 'не действует' in r) else \
                ALERT_UNKNOWN_CA if ('корень' in r or 'самоподписанный' in r or 'неполная' in r) else \
                ALERT_BAD_CERTIFICATE
        if alert is not None and not isinstance(exc, TLSAlertError):
            self._send_alert(alert)
        self.closed = True
        raise exc

    def _handle_alert(self, payload: bytes, during_handshake: bool):
        if len(payload) != 2:
            raise ProtocolError('алерт неверной длины', alert=ALERT_DECODE_ERROR)
        level, desc = payload
        if desc == ALERT_CLOSE_NOTIFY:
            self.eof = True
            if during_handshake:
                raise ConnectionClosedError('сервер закрыл соединение (close_notify) во время рукопожатия')
            return 'eof'
        if desc == 90 or (level == 1 and self.version != TLS13):
            return 'ignore'  # user_canceled; предупреждения TLS 1.2
        self.closed = True
        raise TLSAlertError(desc)

    def _read_hs(self, expect=None):
        """Следующее сообщение рукопожатия: (тип, тело, сырые байты)."""
        while True:
            if len(self._hs_buf) >= 4:
                ln = int.from_bytes(self._hs_buf[1:4], 'big')
                self._charge_hs(ln)
                if len(self._hs_buf) >= 4 + ln:
                    raw = bytes(self._hs_buf[:4 + ln])
                    del self._hs_buf[:4 + ln]
                    self._release_hs()
                    t = raw[0]
                    if expect is not None and t not in expect:
                        raise ProtocolError(f'неожиданное сообщение рукопожатия {t} (ждали {sorted(expect)})',
                                            alert=ALERT_UNEXPECTED_MESSAGE)
                    return t, raw[4:], raw
            rec = self.rl.read_record(self.timeout)
            if rec is None:
                raise ConnectionClosedError('сервер закрыл соединение во время рукопожатия TLS')
            ctype, payload = rec
            if ctype == CT_HANDSHAKE:
                self._hs_buf += payload
            elif ctype == CT_ALERT:
                self._handle_alert(payload, True)
            elif ctype == CT_CHANGE_CIPHER_SPEC:
                return MSG_CCS, b'', b''
            else:
                raise ProtocolError(f'запись типа {ctype} во время рукопожатия', alert=ALERT_UNEXPECTED_MESSAGE)

    def _charge_hs(self, ln):
        """Сообщение рукопожатия заявило длину: верим худшему (до 16 МиБ по протоколу) — страх до приёма."""
        if not self._hs_charged:
            p = self._p()
            p.stress(1 + (ln >> 10), 'сообщение TLS')
            p.charge(ln + 1, 'сообщение TLS')
            self._hs_charged = ln + 1

    def _release_hs(self):
        if self._hs_charged:
            self._p().release(self._hs_charged)
            self._hs_charged = 0

    def _send_hs(self, raw: bytes, record_version: int = 0x0303):
        self.rl.write(CT_HANDSHAKE, raw, self.timeout, record_version)

    def _send_ccs(self):
        if not self.ccs_sent:
            self.rl.write_raw(struct.pack('>BHH', CT_CHANGE_CIPHER_SPEC, 0x0303, 1) + b'\x01', self.timeout)
            self.ccs_sent = True

    def _key_iv(self, secret):
        key = hkdf_expand_label(self._hash, secret, b'key', b'', self._keylen)
        iv = hkdf_expand_label(self._hash, secret, b'iv', b'', 12)
        return key, iv

    # --- рукопожатие ---
    def handshake(self):
        try:
            self._handshake()
        except (ProtocolError, CertificateError, TLSAlertError, ConnectionClosedError, UnsupportedError) as e:
            self._fail(e)

    def _handshake(self):
        rnd = self.doors.random_bytes
        self.hello = HelloBuilder(self.profile, self.host, self.alpn_offer, rnd)
        hp = self.profile.tls
        p = self._p()
        groups = [g for g in hp.key_share_groups if g != 'GREASE']
        for g in groups:
            p.stress(_KEYGEN_COST.get(g, 5000), 'ключ обмена')
        self.shares = [KeyShare(g, rnd) for g in groups]
        tk = self.ticket
        if tk is not None and (TLS13 not in self.hello.offered_versions() or
                               tk.cipher_suite not in self.hello.offered_ciphers()):
            tk = self.ticket = None
        ch = self.hello.build(self._share_list(self.shares, grease=True), psk=self._psk_spec(b''))
        self._ch_ext_types = {t for t in self.hello.ext_types()}
        if self._psk_offered:
            self._ch_ext_types.add(EXT_PRE_SHARED_KEY)
        self._send_hs(ch, hp.record_version)
        self._transcript += ch
        t, body, raw = self._read_hs({HS_SERVER_HELLO})
        sh = self._parse_server_hello(body)
        if sh['random'] == HRR_RANDOM:
            self._handle_hrr(sh, raw)
            t, body, raw = self._read_hs({HS_SERVER_HELLO})
            sh = self._parse_server_hello(body)
            if sh['random'] == HRR_RANDOM:
                raise ProtocolError('второй HelloRetryRequest', alert=ALERT_UNEXPECTED_MESSAGE)
            if sh['cipher'] != self.cipher_suite:
                raise ProtocolError('шифр в ServerHello не совпал с HelloRetryRequest', alert=ALERT_ILLEGAL_PARAMETER)
        version = self._negotiated_version(sh)
        if version == TLS13:
            self._transcript += raw
            self._handshake13(sh)
        else:
            self._transcript += raw
            self._handshake12(sh)

    def _psk_spec(self, transcript_prefix: bytes):
        """Описание pre_shared_key для HelloBuilder.build (или None, если билета нет)."""
        tk = self.ticket
        if tk is None:
            self._psk_offered = False
            return None
        h = tk.hash_name
        hlen = hashlib.new(h).digest_size
        early = hkdf_extract(h, b'', tk.psk)
        binder_key = derive_secret(h, early, b'res binder', hashlib.new(h, b'').digest())
        fk = hkdf_expand_label(h, binder_key, b'finished', b'', hlen)

        def binder(truncated):
            return hmac.new(fk, hashlib.new(h, transcript_prefix + truncated).digest(), h).digest()
        self._psk_offered = True
        return tk.ticket, tk.obfuscated_age(self.doors.now()), hlen, binder

    def _share_list(self, shares, grease):
        out = []
        for g in self.profile.tls.key_share_groups:
            if g == 'GREASE':
                if grease:
                    out.append((self.hello.grease['group'], bytes.fromhex(self.profile.tls.grease_key_share_data)))
            else:
                ks = next((s for s in shares if s.group == g), None)
                if ks is not None:
                    out.append((g, ks.public))
        for s in shares:
            if s.group not in self.profile.tls.key_share_groups:
                out.append((s.group, s.public))
        return out

    def _parse_server_hello(self, body):
        r = Reader(body, 'ServerHello')
        sh = {'legacy_version': r.u16(), 'random': r.take(32), 'session_id': r.vec8(), 'cipher': r.u16(),
              'compression': r.u8()}
        sh['ext'] = r.extensions() if not r.done() else {}
        r.end()
        if sh['compression'] != 0:
            raise ProtocolError('сервер выбрал сжатие TLS', alert=ALERT_ILLEGAL_PARAMETER)
        for t in sh['ext']:
            if t not in self._ch_ext_types and t != EXT_COOKIE:
                raise ProtocolError(f'сервер прислал расширение {t}, которое мы не предлагали',
                                    alert=ALERT_UNSUPPORTED_EXTENSION)
        return sh

    def _negotiated_version(self, sh):
        sv = sh['ext'].get(EXT_SUPPORTED_VERSIONS)
        if sv is not None:
            if len(sv) != 2:
                raise ProtocolError('supported_versions в ServerHello неверной длины', alert=ALERT_DECODE_ERROR)
            v = struct.unpack('>H', sv)[0]
            if v not in self.hello.offered_versions():
                raise ProtocolError(f'сервер выбрал версию 0x{v:04x}, которую мы не предлагали',
                                    alert=ALERT_ILLEGAL_PARAMETER)
            if v != TLS13:
                raise ProtocolError('supported_versions с версией ниже TLS 1.3', alert=ALERT_ILLEGAL_PARAMETER)
            if sh['legacy_version'] != TLS12:
                raise ProtocolError('legacy_version ServerHello не 0x0303', alert=ALERT_ILLEGAL_PARAMETER)
            return TLS13
        v = sh['legacy_version']
        if v in _OLD_VERSIONS:
            # старый сервер не знает supported_versions и выбрал по legacy_version то, что умеет сам.
            # Chrome эти версии тоже не умеет (убраны в 2020); у ssl в Python по умолчанию минимум — 1.2.
            raise UnsupportedError(_OLD_VERSIONS[v], 'сервер умеет только устаревшую версию TLS',
                                   alert=ALERT_PROTOCOL_VERSION)
        if v != TLS12 or TLS12 not in self.hello.offered_versions():
            raise ProtocolError(f'сервер предложил версию TLS 0x{v:04x}; поддерживаются 1.2 и 1.3',
                                alert=ALERT_PROTOCOL_VERSION)
        if TLS13 in self.hello.offered_versions() and sh['random'][-8:] in (DOWNGRADE_TLS12, DOWNGRADE_TLS11):
            raise ProtocolError('признак отката версии в random сервера (возможна атака)',
                                alert=ALERT_ILLEGAL_PARAMETER)
        return TLS12

    def _set_cipher13(self, suite):
        name = CIPHER_NAMES_OTHER.get(suite, f'0x{suite:04x}')
        if suite not in self.hello.offered_ciphers() or suite in CIPHERS12:
            raise ProtocolError(f'сервер выбрал шифр {name}, недопустимый для TLS 1.3', alert=ALERT_ILLEGAL_PARAMETER)
        if suite not in CIPHERS13:
            # профиль предложил шифр, которого мы не умеем (у Chrome таких нет — бывает в своих профилях)
            raise UnsupportedError(f'TLS 1.3 cipher {name}', 'сервер выбрал предложенный профилем шифр',
                                   alert=ALERT_HANDSHAKE_FAILURE)
        self.cipher_suite = suite
        self.cipher_name, self._aead_kind, self._keylen, self._hash = CIPHERS13[suite]

    def _handle_hrr(self, hrr, raw):
        if self._negotiated_version(hrr) != TLS13:
            raise ProtocolError('HelloRetryRequest не для TLS 1.3', alert=ALERT_ILLEGAL_PARAMETER)
        if hrr['session_id'] != self.hello.session_id:
            raise ProtocolError('session_id в HelloRetryRequest не совпал', alert=ALERT_ILLEGAL_PARAMETER)
        self._set_cipher13(hrr['cipher'])
        ks = hrr['ext'].get(EXT_KEY_SHARE)
        cookie = hrr['ext'].get(EXT_COOKIE)
        for t in hrr['ext']:
            if t not in (EXT_KEY_SHARE, EXT_COOKIE, EXT_SUPPORTED_VERSIONS):
                raise ProtocolError(f'недопустимое расширение {t} в HelloRetryRequest',
                                    alert=ALERT_UNSUPPORTED_EXTENSION)
        if ks is None and cookie is None:
            raise ProtocolError('HelloRetryRequest ничего не меняет', alert=ALERT_ILLEGAL_PARAMETER)
        new_shares = self.shares
        if ks is not None:
            if len(ks) != 2:
                raise ProtocolError('key_share в HelloRetryRequest неверной длины', alert=ALERT_DECODE_ERROR)
            group = struct.unpack('>H', ks)[0]
            offered_groups = [g for g in self.profile.tls.groups if g != 'GREASE']
            if group not in offered_groups:
                raise ProtocolError(f'сервер просит группу 0x{group:04x}, которую мы не предлагали',
                                    alert=ALERT_ILLEGAL_PARAMETER)
            if group not in SUPPORTED_GROUPS:
                raise UnsupportedError(f'key exchange group {_group_name(group)}',
                                       'сервер просит предложенную профилем группу', alert=ALERT_HANDSHAKE_FAILURE)
            if any(s.group == group for s in self.shares):
                raise ProtocolError('сервер просит группу, ключ которой уже был прислан',
                                    alert=ALERT_ILLEGAL_PARAMETER)
            self._p().stress(_KEYGEN_COST.get(group, 5000), 'ключ обмена (HRR)')
            new_shares = [KeyShare(group, self.doors.random_bytes)]
        cookie_val = None
        if cookie is not None:
            cookie_val = Reader(cookie, 'cookie').vec16()
        # транскрипт: message_hash(ClientHello1) + HRR
        ch1_hash = self._th()
        self._transcript = bytearray(bytes([HS_MESSAGE_HASH]) + u24_bytes(ch1_hash) + raw)
        self.shares = new_shares
        self._send_ccs()
        if self.ticket is not None and self.ticket.hash_name != self._hash:
            self.ticket = None  # как BoringSSL: билет с другим хешем во втором ClientHello не предлагаем
        ch2 = self.hello.build(self._share_list(new_shares, grease=False), cookie=cookie_val,
                               psk=self._psk_spec(bytes(self._transcript)))
        self._send_hs(ch2)
        self._transcript += ch2
        self._ch_ext_types.add(EXT_COOKIE)

    def _handshake13(self, sh):
        if sh['session_id'] != self.hello.session_id:
            raise ProtocolError('session_id в ServerHello не совпал с нашим', alert=ALERT_ILLEGAL_PARAMETER)
        if self.cipher_suite is None:
            self._set_cipher13(sh['cipher'])
        psk = None
        if EXT_PRE_SHARED_KEY in sh['ext']:
            if not self._psk_offered:
                raise ProtocolError('сервер выбрал PSK, а мы его не предлагали', alert=ALERT_ILLEGAL_PARAMETER)
            sel = sh['ext'][EXT_PRE_SHARED_KEY]
            if sel != b'\x00\x00':
                raise ProtocolError('сервер выбрал несуществующий PSK', alert=ALERT_ILLEGAL_PARAMETER)
            if CIPHERS13[self.cipher_suite][3] != self.ticket.hash_name:
                raise ProtocolError('при возобновлении сервер выбрал шифр с другим хешем',
                                    alert=ALERT_ILLEGAL_PARAMETER)
            psk = self.ticket.psk
        ks = sh['ext'].get(EXT_KEY_SHARE)
        if ks is None:
            raise ProtocolError('в ServerHello нет key_share', alert=ALERT_MISSING_EXTENSION)
        r = Reader(ks, 'key_share сервера')
        group = r.u16()
        share = r.vec16()
        r.end()
        mine = next((s for s in self.shares if s.group == group), None)
        if mine is None:
            raise ProtocolError(f'сервер ответил ключом группы 0x{group:04x}, для которой мы ключ не слали',
                                alert=ALERT_ILLEGAL_PARAMETER)
        self.key_group = group
        self._p().stress(_KEYGEN_COST.get(group, 5000), 'общий секрет')
        shared = mine.shared(share)
        self.version = TLS13
        h = self._hash
        hlen = hashlib.new(h).digest_size
        zero = b'\0' * hlen
        empty_hash = hashlib.new(h, b'').digest()
        early = hkdf_extract(h, b'', psk if psk is not None else zero)
        hs_secret = hkdf_extract(h, derive_secret(h, early, b'derived', empty_hash), shared)
        th = self._th()
        c_hs = derive_secret(h, hs_secret, b'c hs traffic', th)
        s_hs = derive_secret(h, hs_secret, b's hs traffic', th)
        if self._hs_buf:
            raise ProtocolError('сообщение рукопожатия пересекает смену ключей', alert=ALERT_UNEXPECTED_MESSAGE)
        self.rl.read_cipher = Cipher13(self._aead_kind, *self._key_iv(s_hs))
        master = hkdf_extract(h, derive_secret(h, hs_secret, b'derived', empty_hash), zero)

        # EncryptedExtensions
        t, body, raw = self._read_hs({HS_ENCRYPTED_EXTENSIONS})
        r = Reader(body, 'EncryptedExtensions')
        ee = r.extensions()
        r.end()
        self._transcript += raw
        self._apply_ee(ee)

        cert_request = None
        if psk is not None:
            # возобновление: сертификата и подписи нет (RFC 8446 §2.2) — цепочка из билета
            self.resumed = True
            self.peer_certificate = self.ticket.peer_certificate
            self.peer_chain = self.ticket.peer_chain
            self._auth_time = self.ticket.auth_time
        else:
            cert_request = self._server_auth13()
            self._auth_time = self.doors.now()
        self.ticket = None

        # Finished сервера
        t, body, raw = self._read_hs({HS_FINISHED})
        fk = hkdf_expand_label(h, s_hs, b'finished', b'', hlen)
        expected = hmac.new(fk, self._th(), h).digest()
        if not hmac.compare_digest(expected, body):
            raise ProtocolError('Finished сервера не сошёлся', alert=ALERT_DECRYPT_ERROR)
        self._transcript += raw
        th_sf = self._th()
        self._app_secret_r = derive_secret(h, master, b's ap traffic', th_sf)
        self._app_secret_w = derive_secret(h, master, b'c ap traffic', th_sf)
        if self._hs_buf:
            raise ProtocolError('данные рукопожатия после Finished до смены ключей',
                                alert=ALERT_UNEXPECTED_MESSAGE)
        self.rl.read_cipher = Cipher13(self._aead_kind, *self._key_iv(self._app_secret_r))

        # ответная посылка клиента
        self._send_ccs()
        self.rl.write_cipher = Cipher13(self._aead_kind, *self._key_iv(c_hs))
        out = []
        if self.alps_server is not None:
            data = self._client_alps()
            msg = bytes([HS_ENCRYPTED_EXTENSIONS]) + u24_bytes(
                u16_bytes(struct.pack('>H', self.profile.tls.alps_codepoint) + u16_bytes(data)))
            out.append(msg)
            self._transcript += msg
        if cert_request is not None:
            msg = bytes([HS_CERTIFICATE]) + u24_bytes(u8_bytes(cert_request) + u24_bytes(b''))
            out.append(msg)
            self._transcript += msg
        cfk = hkdf_expand_label(h, c_hs, b'finished', b'', hlen)
        fin = bytes([HS_FINISHED]) + u24_bytes(hmac.new(cfk, self._th(), h).digest())
        out.append(fin)
        self._transcript += fin
        self._send_hs(b''.join(out))
        self.rl.write_cipher = Cipher13(self._aead_kind, *self._key_iv(self._app_secret_w))
        self.rl.allow_ccs = False
        if self.on_ticket is not None:
            self._res_master = derive_secret(h, master, b'res master', self._th())
        self._transcript = bytearray()

    def _server_auth13(self):
        """Полное рукопожатие: [CertificateRequest], Certificate/CompressedCertificate, CertificateVerify."""
        cert_request = None
        t, body, raw = self._read_hs({HS_CERTIFICATE, HS_COMPRESSED_CERTIFICATE, HS_CERTIFICATE_REQUEST})
        if t == HS_CERTIFICATE_REQUEST:
            cert_request = Reader(body, 'CertificateRequest').vec8()
            self._transcript += raw
            t, body, raw = self._read_hs({HS_CERTIFICATE, HS_COMPRESSED_CERTIFICATE})
        if t == HS_COMPRESSED_CERTIFICATE:
            cert_body = self._decompress_certificate(body)
        else:
            cert_body = body
        self._transcript += raw
        ders = self._parse_certificate13(cert_body)
        self._verify_chain(ders)

        # CertificateVerify
        t, body, raw = self._read_hs({HS_CERTIFICATE_VERIFY})
        r = Reader(body, 'CertificateVerify')
        alg = r.u16()
        sig = r.vec16()
        r.end()
        content = b' ' * 64 + b'TLS 1.3, server CertificateVerify\x00' + self._th()
        self._verify_signature(alg, sig, content, tls13=True)
        self._transcript += raw
        return cert_request

    def _client_alps(self) -> bytes:
        if self.alpn == 'h2':
            return bytes.fromhex(self.profile.tls.client_alps_h2)
        return b''

    def _apply_ee(self, ee):
        hp = self.profile.tls
        for t in ee:
            if t not in self._ch_ext_types:
                raise ProtocolError(f'в EncryptedExtensions расширение {t}, которое мы не предлагали',
                                    alert=ALERT_UNSUPPORTED_EXTENSION)
            if t in (EXT_KEY_SHARE, EXT_SUPPORTED_VERSIONS, EXT_PRE_SHARED_KEY, EXT_COOKIE):
                raise ProtocolError(f'расширение {t} недопустимо в EncryptedExtensions',
                                    alert=ALERT_ILLEGAL_PARAMETER)
        self.alpn = self._parse_alpn(ee.get(EXT_ALPN))
        if hp.alps_codepoint in ee:
            if self.alpn is None or self.alpn not in self.hello.alps_protocols():
                raise ProtocolError('сервер прислал ALPS для протокола, для которого мы его не предлагали',
                                    alert=ALERT_ILLEGAL_PARAMETER)
            self.alps_server = ee[hp.alps_codepoint]

    def _parse_alpn(self, data):
        if data is None:
            return None
        r = Reader(data, 'ALPN сервера')
        lst = Reader(r.vec16(), 'ALPN сервера')
        r.end()
        proto = lst.vec8().decode('ascii', 'replace')
        lst.end()
        if proto not in self.alpn_offer:
            raise ProtocolError(f'сервер выбрал ALPN {proto!r}, которого мы не предлагали',
                                alert=ALERT_ILLEGAL_PARAMETER)
        return proto

    def _decompress_certificate(self, body):
        r = Reader(body, 'CompressedCertificate')
        alg = r.u16()
        size = r.u24()
        data = r.vec24()
        r.end()
        offered = []
        for e in self.profile.tls.extensions:
            if e.type == 27:
                d = bytes.fromhex(e.data)
                offered = [struct.unpack_from('>H', d, 1 + 2 * i)[0] for i in range(d[0] // 2)] if d else []
        if alg not in offered:
            raise ProtocolError(f'сертификат сжат алгоритмом {alg}, которого мы не предлагали',
                                alert=ALERT_ILLEGAL_PARAMETER)
        if alg != 2:
            name = {1: 'zlib', 3: 'zstd'}.get(alg, str(alg))
            raise UnsupportedError(f'certificate compression {name}', 'сервер сжал сертификат предложенным '
                                   'профилем алгоритмом', alert=ALERT_BAD_CERTIFICATE)
        if size > MAX_CERT_UNCOMPRESSED or size == 0:
            raise ProtocolError(f'объявленный размер сертификата {size} вне допустимого',
                                alert=ALERT_BAD_CERTIFICATE)
        p = self._p()
        p.charge(size, 'распаковка сертификата')        # заявленному размеру верим худшим образом
        try:
            out = brotli_decompress(data, size, creature=p.creature)
        except BrotliError as e:
            p.release(size)
            raise ProtocolError(f'сжатый сертификат не распаковался: {e}', alert=ALERT_BAD_CERTIFICATE) from None
        p.release(size)
        if len(out) != size:
            raise ProtocolError(f'размер распакованного сертификата {len(out)} вместо объявленных {size}',
                                alert=ALERT_BAD_CERTIFICATE)
        return out

    def _parse_certificate13(self, body):
        r = Reader(body, 'Certificate')
        ctx = r.vec8()
        if ctx:
            raise ProtocolError('непустой certificate_request_context от сервера', alert=ALERT_ILLEGAL_PARAMETER)
        lst = Reader(r.vec24(), 'Certificate (список)')
        r.end()
        ders = []
        while not lst.done():
            der = lst.vec24()
            self._p().stress(1 + (len(der) >> 6), 'сертификат в списке')
            if not der:
                raise ProtocolError('пустой сертификат в списке', alert=ALERT_DECODE_ERROR)
            lst.vec16()  # расширения записи (OCSP, SCT) — принимаем и отбрасываем
            ders.append(der)
        if not ders:
            raise ProtocolError('сервер прислал пустой список сертификатов', alert=ALERT_DECODE_ERROR)
        return ders

    def _verify_chain(self, ders):
        roots = list(self.doors.trusted_roots())
        fetch = getattr(self.doors, 'fetch_intermediate', None)
        path = verify_server_chain(ders, self.host, roots, self.doors.now(), fetch, self.timeout, proc=self._p())
        self.peer_certificate = ders[0]
        self.peer_chain = path

    def _verify_signature(self, alg, sig, content, tls13):
        if alg not in self.hello.offered_sig_algs():
            raise ProtocolError(f'сервер подписал алгоритмом 0x{alg:04x}, которого мы не предлагали',
                                alert=ALERT_ILLEGAL_PARAMETER)
        if alg in _SIG_NAMES_UNSUPPORTED or alg not in _SIG:
            name = _SIG_NAMES_UNSUPPORTED.get(alg, f'0x{alg:04x}')
            raise UnsupportedError(f'{name} signature', 'сервер подписал рукопожатие предложенным, но не '
                                   'поддержанным алгоритмом', alert=ALERT_HANDSHAKE_FAILURE)
        kind, h, curve = _SIG[alg]
        leaf = self.peer_chain[0]
        cr = self._p().creature
        try:
            if kind == 'ecdsa':
                if leaf.key_type != 'ec':
                    raise InvalidSignature('подпись ECDSA, а ключ сертификата не EC')
                key_curve, point = leaf.public_key
                if tls13 and curve is not None and key_curve is not curve:
                    raise InvalidSignature(f'алгоритм 0x{alg:04x} требует кривую {curve.name}, '
                                           f'а ключ на {key_curve.name}')
                r, s = decode_der_signature(sig)
                ecdsa_verify(key_curve, point, content, r, s, h, creature=cr)
            elif kind == 'rsa-pss':
                if leaf.key_type != 'rsa':
                    raise InvalidSignature('подпись RSA-PSS, а ключ сертификата не RSA')
                n, e = leaf.public_key
                rsa_verify_pss(n, e, sig, content, h, hashlib.new(h).digest_size, creature=cr)
            elif kind == 'rsa-pkcs1':
                if tls13:
                    raise ProtocolError('RSA PKCS#1 v1.5 недопустим в CertificateVerify TLS 1.3',
                                        alert=ALERT_ILLEGAL_PARAMETER)
                if leaf.key_type != 'rsa':
                    raise InvalidSignature('подпись RSA, а ключ сертификата не RSA')
                n, e = leaf.public_key
                rsa_verify_pkcs1(n, e, sig, content, h, creature=cr)
        except InvalidSignature as e:
            raise ProtocolError(f'подпись сервера не прошла проверку: {e}', alert=ALERT_DECRYPT_ERROR) from None

    # --- TLS 1.2 ---
    def _handshake12(self, sh):
        suite = sh['cipher']
        if suite not in self.hello.offered_ciphers():
            raise ProtocolError(f'сервер выбрал шифр 0x{suite:04x}, которого мы не предлагали',
                                alert=ALERT_ILLEGAL_PARAMETER)
        if suite not in CIPHERS12:
            name = CIPHER_NAMES_OTHER.get(suite) or CIPHERS13.get(suite, (f'0x{suite:04x}',))[0]
            raise UnsupportedError(f'TLS 1.2 cipher {name}', 'сервер выбрал предложенный профилем шифр',
                                   alert=ALERT_HANDSHAKE_FAILURE)
        if sh['session_id'] and sh['session_id'] == self.hello.session_id:
            raise ProtocolError('сервер пытается возобновить сессию, которой не было', alert=ALERT_ILLEGAL_PARAMETER)
        self.version = TLS12
        self.rl.skip_ccs = False
        self.cipher_suite = suite
        self.cipher_name, self._aead_kind, self._keylen, self._hash, auth = CIPHERS12[suite]
        ext = sh['ext']
        # extended_master_secret: как Chrome — берём, если сервер согласился, но без него не отказываем.
        # Атака «тройного рукопожатия» требует возобновления или пересогласования TLS 1.2, а их у нас нет.
        if ext.get(EXT_EXTENDED_MASTER_SECRET, b'') != b'':
            raise ProtocolError('TLS 1.2: extended_master_secret не пустой', alert=ALERT_DECODE_ERROR)
        self.extended_master_secret = EXT_EXTENDED_MASTER_SECRET in ext
        ri = ext.get(EXT_RENEGOTIATION_INFO)
        if ri is not None and ri != b'\x00':
            raise ProtocolError('TLS 1.2: renegotiation_info не пустой', alert=ALERT_HANDSHAKE_FAILURE)
        for t in (EXT_KEY_SHARE, EXT_PRE_SHARED_KEY, self.profile.tls.alps_codepoint):
            if t in ext:
                raise ProtocolError(f'TLS 1.2: расширение {t} недопустимо', alert=ALERT_UNSUPPORTED_EXTENSION)
        self.alpn = self._parse_alpn(ext.get(EXT_ALPN))
        server_random = sh['random']
        h = self._hash

        t, body, raw = self._read_hs({HS_CERTIFICATE})
        self._transcript += raw
        r = Reader(body, 'Certificate')
        lst = Reader(r.vec24(), 'Certificate (список)')
        r.end()
        ders = []
        while not lst.done():
            der = lst.vec24()
            self._p().stress(1 + (len(der) >> 6), 'сертификат в списке')
            ders.append(der)
        if not ders:
            raise ProtocolError('сервер прислал пустой список сертификатов', alert=ALERT_DECODE_ERROR)
        self._verify_chain(ders)

        if auth == 'rsa-kx':
            leaf = self.peer_chain[0]
            if leaf.key_type != 'rsa':
                raise ProtocolError('TLS 1.2: обмен ключом RSA, а ключ сертификата не RSA',
                                    alert=ALERT_ILLEGAL_PARAMETER)
            if leaf.key_usage is not None and 2 not in leaf.key_usage:
                raise ProtocolError('TLS 1.2: сертификат не разрешает keyEncipherment (обязателен для обмена RSA)',
                                    alert=ALERT_BAD_CERTIFICATE)
            t, body, raw = self._read_hs({HS_CERTIFICATE_STATUS, HS_CERTIFICATE_REQUEST, HS_SERVER_HELLO_DONE})
            if t == HS_CERTIFICATE_STATUS:
                self._transcript += raw
                t, body, raw = self._read_hs({HS_CERTIFICATE_REQUEST, HS_SERVER_HELLO_DONE})
            self._finish12(sh, auth, server_random, None, t, body, raw)
            return

        t, body, raw = self._read_hs({HS_CERTIFICATE_STATUS, HS_SERVER_KEY_EXCHANGE})
        if t == HS_CERTIFICATE_STATUS:
            self._transcript += raw
            t, body, raw = self._read_hs({HS_SERVER_KEY_EXCHANGE})
        self._transcript += raw
        r = Reader(body, 'ServerKeyExchange')
        if r.u8() != 3:
            raise ProtocolError('ServerKeyExchange: не named_curve', alert=ALERT_ILLEGAL_PARAMETER)
        group = r.u16()
        point = r.vec8()
        params_end = r.p
        alg = r.u16()
        sig = r.vec16()
        r.end()
        offered_groups = [g for g in self.profile.tls.groups if g != 'GREASE' and g != GROUP_X25519MLKEM768]
        if group not in offered_groups:
            raise ProtocolError(f'TLS 1.2: сервер выбрал группу 0x{group:04x}', alert=ALERT_ILLEGAL_PARAMETER)
        if group not in SUPPORTED_GROUPS:
            raise UnsupportedError(f'key exchange group {_group_name(group)}',
                                   'TLS 1.2: сервер выбрал предложенную профилем группу', alert=ALERT_HANDSHAKE_FAILURE)
        if (auth == 'ecdsa') != (_SIG.get(alg, ('',))[0] == 'ecdsa'):
            raise ProtocolError('TLS 1.2: вид подписи не соответствует шифру', alert=ALERT_ILLEGAL_PARAMETER)
        self._verify_signature(alg, sig, self.hello.client_random + server_random + body[:params_end],
                               tls13=False)
        self.key_group = group
        t, body, raw = self._read_hs({HS_CERTIFICATE_REQUEST, HS_SERVER_HELLO_DONE})
        self._finish12(sh, auth, server_random, (group, point), t, body, raw)

    def _finish12(self, sh, auth, server_random, ecdhe, t, body, raw):
        """Хвост рукопожатия TLS 1.2: [CertificateRequest], ServerHelloDone, наш обмен ключами, Finished."""
        h = self._hash
        cert_requested = False
        while True:
            self._transcript += raw
            if t == HS_CERTIFICATE_REQUEST:
                if cert_requested:
                    raise ProtocolError('CertificateRequest дважды', alert=ALERT_UNEXPECTED_MESSAGE)
                cert_requested = True
                t, body, raw = self._read_hs({HS_SERVER_HELLO_DONE})
                continue
            if body:
                raise ProtocolError('ServerHelloDone не пустой', alert=ALERT_DECODE_ERROR)
            break

        if ecdhe is not None:
            group, point = ecdhe
            self._p().stress(2 * _KEYGEN_COST.get(group, 5000), 'обмен ключами TLS 1.2')
            ks = KeyShare(group, self.doors.random_bytes)
            pms = ks.shared(point)
            cke_body = u8_bytes(ks.public)
        else:
            # RFC 5246 §7.4.7.1: premaster = версия из нашего ClientHello (0x0303) + 46 случайных байт
            pms = b'\x03\x03' + self.doors.random_bytes(46)
            if len(pms) != 48:
                raise ValueError('дверь random_bytes вернула не 46 байт')
            n, e = self.peer_chain[0].public_key
            try:
                enc = rsa_encrypt_pkcs1(n, e, pms, self.doors.random_bytes, creature=self._p().creature)
            except InvalidSignature as exc:
                raise ProtocolError(f'TLS 1.2: ключ RSA сервера негоден: {exc}', alert=ALERT_BAD_CERTIFICATE) from None
            cke_body = u16_bytes(enc)
        out = []
        if cert_requested:
            msg = bytes([HS_CERTIFICATE]) + u24_bytes(u24_bytes(b''))
            out.append(msg)
            self._transcript += msg
        cke = bytes([HS_CLIENT_KEY_EXCHANGE]) + u24_bytes(cke_body)
        out.append(cke)
        self._transcript += cke
        if self.extended_master_secret:
            master = _prf12(h, pms, b'extended master secret', self._th(), 48)  # RFC 7627
        else:
            master = _prf12(h, pms, b'master secret', self.hello.client_random + server_random, 48)  # RFC 5246
        if self._aead_kind == 'aes-cbc-sha':
            ml, kl = CipherCBC.MAC_LEN, self._keylen
            kb = _prf12(h, master, b'key expansion', server_random + self.hello.client_random, 2 * ml + 2 * kl)
            cmac, smac = kb[:ml], kb[ml:2 * ml]
            ck, sk = kb[2 * ml:2 * ml + kl], kb[2 * ml + kl:]
            make_w = lambda: CipherCBC(ck, cmac, self.doors.random_bytes)  # noqa: E731
            make_r = lambda: CipherCBC(sk, smac, self.doors.random_bytes)  # noqa: E731
        else:
            fixed_iv = 4 if self._aead_kind == 'aes-gcm' else 12
            kb = _prf12(h, master, b'key expansion', server_random + self.hello.client_random,
                        2 * self._keylen + 2 * fixed_iv)
            ck, sk = kb[:self._keylen], kb[self._keylen:2 * self._keylen]
            civ, siv = kb[2 * self._keylen:2 * self._keylen + fixed_iv], kb[2 * self._keylen + fixed_iv:]
            make_w = lambda: Cipher12(self._aead_kind, ck, civ)  # noqa: E731
            make_r = lambda: Cipher12(self._aead_kind, sk, siv)  # noqa: E731
        self._send_hs(b''.join(out))
        self.rl.write_raw(struct.pack('>BHH', CT_CHANGE_CIPHER_SPEC, 0x0303, 1) + b'\x01', self.timeout)
        self.rl.write_cipher = make_w()
        vd = _prf12(h, master, b'client finished', self._th(), 12)
        fin = bytes([HS_FINISHED]) + u24_bytes(vd)
        self._send_hs(fin)
        self._transcript += fin

        # ответ сервера: [NewSessionTicket], CCS, Finished
        while True:
            t, body, raw = self._read_hs({HS_NEW_SESSION_TICKET, MSG_CCS})
            if t == MSG_CCS:
                break
            self._transcript += raw
        if self._hs_buf:
            raise ProtocolError('данные рукопожатия перед ChangeCipherSpec', alert=ALERT_UNEXPECTED_MESSAGE)
        self.rl.read_cipher = make_r()
        t, body, raw = self._read_hs({HS_FINISHED})
        expected = _prf12(h, master, b'server finished', self._th(), 12)
        if not hmac.compare_digest(expected, body):
            raise ProtocolError('Finished сервера не сошёлся', alert=ALERT_DECRYPT_ERROR)
        self.rl.allow_ccs = False
        self._transcript = bytearray()

    # --- данные приложения ---
    def send(self, data: bytes, timeout: float):
        if self.closed:
            raise ConnectionClosedError('соединение TLS закрыто')
        self.rl.write(CT_APPLICATION_DATA, data, timeout)

    def recv(self, timeout: float) -> bytes:
        """Следующая порция данных приложения; b'' — сервер закрыл соединение."""
        if self.eof or self.closed:
            return b''
        try:
            while True:
                rec = self.rl.read_record(timeout)
                if rec is None:
                    self.eof = True
                    return b''
                ctype, payload = rec
                if ctype == CT_APPLICATION_DATA:
                    if payload:
                        return payload
                    self._p().fear('tls_misc', 'пустая запись TLS')
                    continue
                if ctype == CT_ALERT:
                    if self._handle_alert(payload, False) == 'eof':
                        return b''
                    self._p().fear('tls_misc', 'предупреждение TLS')
                    continue
                if ctype == CT_HANDSHAKE:
                    self._post_handshake(payload, timeout)
                    continue
                raise ProtocolError(f'неожиданная запись типа {ctype}', alert=ALERT_UNEXPECTED_MESSAGE)
        except ProtocolError as e:
            self._fail(e)

    def _post_handshake(self, payload, timeout):
        self._hs_buf += payload
        while len(self._hs_buf) >= 4:
            ln = int.from_bytes(self._hs_buf[1:4], 'big')
            self._charge_hs(ln)
            if len(self._hs_buf) < 4 + ln:
                return
            t = self._hs_buf[0]
            body = bytes(self._hs_buf[4:4 + ln])
            del self._hs_buf[:4 + ln]
            self._release_hs()
            self._p().fear('tls_misc', 'служебное сообщение TLS')
            if self.version == TLS13 and t == HS_NEW_SESSION_TICKET:
                self._new_session_ticket(body)
                continue
            if self.version == TLS13 and t == HS_KEY_UPDATE:
                if len(body) != 1 or body[0] > 1:
                    raise ProtocolError('KeyUpdate неверного вида', alert=ALERT_DECODE_ERROR)
                if self._hs_buf:
                    raise ProtocolError('KeyUpdate не на границе записи', alert=ALERT_UNEXPECTED_MESSAGE)
                h = self._hash
                hlen = hashlib.new(h).digest_size
                self._app_secret_r = hkdf_expand_label(h, self._app_secret_r, b'traffic upd', b'', hlen)
                self.rl.read_cipher = Cipher13(self._aead_kind, *self._key_iv(self._app_secret_r))
                if body[0] == 1:
                    self.rl.write(CT_HANDSHAKE, bytes([HS_KEY_UPDATE]) + u24_bytes(b'\x00'), timeout)
                    self._app_secret_w = hkdf_expand_label(h, self._app_secret_w, b'traffic upd', b'', hlen)
                    self.rl.write_cipher = Cipher13(self._aead_kind, *self._key_iv(self._app_secret_w))
                continue
            if self.version == TLS12 and t == 0:
                continue  # HelloRequest: пересогласование не поддерживаем — молча игнорируем, как браузер
            raise ProtocolError(f'неожиданное сообщение рукопожатия {t} после его окончания',
                                alert=ALERT_UNEXPECTED_MESSAGE)

    def _new_session_ticket(self, body):
        """NewSessionTicket (RFC 8446 §4.6.1) → Ticket в хранилище сессии. Без хранилища — просто разбор."""
        r = Reader(body, 'NewSessionTicket')
        lifetime = int.from_bytes(r.take(4), 'big')
        age_add = int.from_bytes(r.take(4), 'big')
        nonce = r.vec8()
        ticket = r.vec16()
        r.extensions()
        r.end()
        if not ticket:
            raise ProtocolError('NewSessionTicket с пустым билетом', alert=ALERT_DECODE_ERROR)
        if self.on_ticket is None or self._res_master is None or lifetime == 0:
            return
        h = self._hash
        psk = hkdf_expand_label(h, self._res_master, b'resumption', nonce, hashlib.new(h).digest_size)
        self.on_ticket(Ticket(ticket=ticket, psk=psk, hash_name=h, cipher_suite=self.cipher_suite,
                              age_add=age_add, lifetime=min(lifetime, MAX_TICKET_LIFETIME),
                              issued_at=self.doors.now(), host=self.host,
                              peer_certificate=self.peer_certificate, peer_chain=tuple(self.peer_chain),
                              auth_time=self._auth_time))

    def close(self):
        if not self.closed:
            self.closed = True
            if self.rl.write_cipher is not None:
                self._send_alert(ALERT_CLOSE_NOTIFY, level=1)

    @property
    def version_name(self) -> str:
        return {TLS13: 'TLSv1.3', TLS12: 'TLSv1.2'}.get(self.version, '')

