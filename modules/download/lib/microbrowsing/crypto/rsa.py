# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""RSA (RFC 8017): проверка подписей RSASSA-PKCS1-v1_5 и RSASSA-PSS, зашифрование RSAES-PKCS1-v1_5."""

import hashlib
import hmac

from ..veg import own_creature
from .errors import InvalidSignature

__all__ = ['rsa_verify_pkcs1', 'rsa_verify_pss', 'rsa_encrypt_pkcs1', 'DIGEST_INFO_PREFIX', 'MIN_RSA_BITS']

MIN_RSA_BITS = 1024  # меньшие ключи не принимаем вовсе (Chrome требует ≥1024 для всех и ≥2048 для листов)

# DER-префиксы DigestInfo (RFC 8017 §9.2, примечание 1)
DIGEST_INFO_PREFIX = (
    ('sha1', bytes.fromhex('3021300906052b0e03021a05000414')),
    ('sha256', bytes.fromhex('3031300d060960864801650304020105000420')),
    ('sha384', bytes.fromhex('3041300d060960864801650304020205000430')),
    ('sha512', bytes.fromhex('3051300d060960864801650304020305000440')),
)


def _gate(n: int, e: int, creature) -> None:
    """Плати за оценку (§14 канона): сначала — за биты модуля и экспоненты, и только потом pow().

    Честно: модуль 2048–4096 бит (корни до 8192), экспонента 17 бит (65537). Ключ в 16 тысяч бит или
    экспонента в тысячи бит выжигают запас на гейте, ещё до тяжёлой арифметики.
    """
    c = own_creature(creature)
    c.stress(1, 'RSA')
    nb, eb = n.bit_length(), e.bit_length()
    over = nb - 8192
    c.stress(over * over if over > 0 else 0, 'RSA: длина модуля')
    over = eb - 64
    c.stress(over * over if over > 0 else 0, 'RSA: длина экспоненты')
    c.stress(1 + (((nb >> 6) ** 2 * eb) >> 10), 'RSA: возведение в степень')


def _rsavp1(n: int, e: int, sig: bytes, creature=None) -> bytes:
    _gate(n, e, creature)
    k = (n.bit_length() + 7) // 8
    if n.bit_length() < MIN_RSA_BITS:
        raise InvalidSignature(f'ключ RSA слишком короткий: {n.bit_length()} бит')
    if e < 3 or e % 2 == 0:
        raise InvalidSignature(f'негодная открытая экспонента RSA: {e}')
    if len(sig) != k:
        raise InvalidSignature(f'длина подписи RSA {len(sig)} вместо {k}')
    s = int.from_bytes(sig, 'big')
    if s >= n:
        raise InvalidSignature('подпись RSA ≥ модуля')
    return pow(s, e, n).to_bytes(k, 'big')


def rsa_verify_pkcs1(n: int, e: int, sig: bytes, msg: bytes, hash_name: str, creature=None) -> None:
    """RSASSA-PKCS1-v1_5: сравнение с эталонной кодировкой EM (без разбора — так безопаснее)."""
    prefix = dict(DIGEST_INFO_PREFIX).get(hash_name)
    if prefix is None:
        raise InvalidSignature(f'хеш {hash_name} для PKCS#1 v1.5 не поддержан')
    em = _rsavp1(n, e, sig, creature)
    t = prefix + hashlib.new(hash_name, msg).digest()
    k = len(em)
    if k < len(t) + 11:
        raise InvalidSignature('модуль RSA слишком мал для хеша')
    expected = b'\x00\x01' + b'\xff' * (k - len(t) - 3) + b'\x00' + t
    if not hmac.compare_digest(em, expected):
        raise InvalidSignature('подпись RSA PKCS#1 v1.5 не сошлась')


def _mgf1(seed: bytes, length: int, hash_name: str) -> bytes:
    out = b''
    c = 0
    while len(out) < length:
        out += hashlib.new(hash_name, seed + c.to_bytes(4, 'big')).digest()
        c += 1
    return out[:length]


def rsa_verify_pss(n: int, e: int, sig: bytes, msg: bytes, hash_name: str, salt_len: int,
                   mgf_hash: str | None = None, creature=None) -> None:
    """RSASSA-PSS (RFC 8017 §8.1.2, EMSA-PSS-VERIFY §9.1.2)."""
    mgf_hash = mgf_hash or hash_name
    em_full = _rsavp1(n, e, sig, creature)
    mod_bits = n.bit_length() - 1
    em_len = (mod_bits + 7) // 8
    if len(em_full) - em_len not in (0, 1) or (len(em_full) > em_len and em_full[0] != 0):
        raise InvalidSignature('PSS: неверная длина EM')
    em = em_full[-em_len:]
    m_hash = hashlib.new(hash_name, msg).digest()
    hlen = len(m_hash)
    if em_len < hlen + salt_len + 2:
        raise InvalidSignature('PSS: EM слишком короткий')
    if em[-1] != 0xBC:
        raise InvalidSignature('PSS: нет завершающего 0xBC')
    masked_db = em[:em_len - hlen - 1]
    h = em[em_len - hlen - 1:-1]
    zero_bits = 8 * em_len - mod_bits
    if masked_db[0] >> (8 - zero_bits):
        raise InvalidSignature('PSS: старшие биты не нулевые')
    db_mask = _mgf1(h, len(masked_db), mgf_hash)
    db = bytearray(a ^ b for a, b in zip(masked_db, db_mask))
    db[0] &= 0xFF >> zero_bits
    ps_len = em_len - hlen - salt_len - 2
    if any(db[:ps_len]) or db[ps_len] != 1:
        raise InvalidSignature('PSS: неверное заполнение')
    salt = bytes(db[len(db) - salt_len:]) if salt_len else b''
    h2 = hashlib.new(hash_name, b'\0' * 8 + m_hash + salt).digest()
    if not hmac.compare_digest(h, h2):
        raise InvalidSignature('подпись RSA-PSS не сошлась')


def rsa_encrypt_pkcs1(n: int, e: int, msg: bytes, random_bytes, creature=None) -> bytes:
    """RSAES-PKCS1-v1_5 (RFC 8017 §7.2.1): EM = 00 02 PS 00 M, PS — ненулевые случайные байты (≥ 8).

    Нужен только для обмена ключом RSA в TLS 1.2 (premaster секрет). random_bytes — дверь случайности.
    """
    _gate(n, e, creature)
    if n.bit_length() < MIN_RSA_BITS:
        raise InvalidSignature(f'ключ RSA слишком короткий: {n.bit_length()} бит')
    if e < 3 or e % 2 == 0:
        raise InvalidSignature(f'негодная открытая экспонента RSA: {e}')
    k = (n.bit_length() + 7) // 8
    ps_len = k - 3 - len(msg)
    if ps_len < 8:
        raise ValueError('сообщение слишком длинное для RSAES-PKCS1-v1_5')
    ps = bytearray()
    while len(ps) < ps_len:
        chunk = random_bytes(ps_len - len(ps) + 16)
        if not chunk:
            raise ValueError('дверь random_bytes вернула пустоту')
        ps += bytes(b for b in chunk if b)
    em = b'\x00\x02' + bytes(ps[:ps_len]) + b'\x00' + msg
    return pow(int.from_bytes(em, 'big'), e, n).to_bytes(k, 'big')
