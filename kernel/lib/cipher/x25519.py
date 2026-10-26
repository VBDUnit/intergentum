# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""X25519 (RFC 7748): обмен ключами Диффи — Хеллмана на кривой Curve25519. Закрытый ключ — 32 случайных байта,
открытый — u-координата его кратной базовой точки (u = 9), общий секрет — u-координата закрытого, умноженного на
открытый собеседника; оба собеседника получают одно и то же, а по каналу едут только открытые ключи.

Устройство — по RFC 7748 §5: скаляр «зажимается» (три младших бита и старший сбрасываются, бит 254 ставится),
u-координата читается little-endian со сброшенным старшим битом, лестница Монтгомери — 255 шагов с условным обменом
арифметикой, без ветвей по битам скаляра; обращение по модулю — степенью p − 2. Целые Python — не постоянного
времени, поэтому от тайминговой атаки на машине, где живёт сам процесс, эта либа не защищает; её дело — канал.

Случайности внутри нет: закрытый ключ приходит аргументом — свежие байты берёт вызывающий у ядра."""

KEY_BYTES = 32
_P = 2 ** 255 - 19
_A24 = 121665
_BASE_U = (9).to_bytes(KEY_BYTES, 'little')


def _check(name, value):
    if len(value) != KEY_BYTES:
        raise ValueError(f'{name} X25519 — {KEY_BYTES} байта, получено {len(value)}')


def _clamp(scalar):
    k = bytearray(scalar)
    k[0] &= 248
    k[31] &= 127
    k[31] |= 64
    return int.from_bytes(k, 'little')


def x25519(scalar, u):
    """Функция X25519 RFC 7748 §5: скаляр (32 байта) × точка с u-координатой (32 байта) → u-координата, 32 байта."""
    _check('скаляр', scalar)
    _check('u-координата', u)
    k = _clamp(scalar)
    x1 = int.from_bytes(u, 'little') & ((1 << 255) - 1)
    x2, z2, x3, z3, swap = 1, 0, x1, 1, 0
    for t in range(254, -1, -1):
        bit = (k >> t) & 1
        swap ^= bit
        mask = -swap
        dx, dz = mask & (x2 ^ x3), mask & (z2 ^ z3)
        x2, x3, z2, z3 = x2 ^ dx, x3 ^ dx, z2 ^ dz, z3 ^ dz
        swap = bit
        a = (x2 + z2) % _P
        aa = a * a % _P
        b = (x2 - z2) % _P
        bb = b * b % _P
        e = (aa - bb) % _P
        c = (x3 + z3) % _P
        d = (x3 - z3) % _P
        da = d * a % _P
        cb = c * b % _P
        x3 = (da + cb) % _P
        x3 = x3 * x3 % _P
        z3 = (da - cb) % _P
        z3 = x1 * (z3 * z3 % _P) % _P
        x2 = aa * bb % _P
        z2 = e * (aa + _A24 * e) % _P
    mask = -swap
    dx, dz = mask & (x2 ^ x3), mask & (z2 ^ z3)
    x2, z2 = x2 ^ dx, z2 ^ dz
    return (x2 * pow(z2, _P - 2, _P) % _P).to_bytes(KEY_BYTES, 'little')


def public_key(private):
    """Открытый ключ по закрытому: закрытый × базовая точка."""
    _check('закрытый ключ', private)
    return x25519(private, _BASE_U)


def shared_secret(private, peer_public):
    """Общий секрет: свой закрытый × открытый собеседника. Секрет из одних нулей (открытый ключ — точка малого
    порядка) — отказ `ValueError` (RFC 7748 §6.1): иначе подставной собеседник навязал бы заранее известный ключ."""
    _check('закрытый ключ', private)
    _check('открытый ключ собеседника', peer_public)
    secret = x25519(private, peer_public)
    if not any(secret):
        raise ValueError('общий секрет X25519 — одни нули: открытый ключ собеседника — точка малого порядка, '
                         'обмен отвергнут (RFC 7748 §6.1)')
    return secret
