# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ML-KEM-768 (FIPS 203): генерация ключей, инкапсуляция, декапсуляция.

Многочлены — списки из 256 целых по модулю q = 3329. Корни NTT вычисляются при импорте:
ζ = 17 — примитивный корень 256-й степени из единицы (FIPS 203 §4.3).
"""

import hashlib
import hmac

from .errors import InvalidKey

__all__ = ['MLKEM768', 'mlkem768_keygen', 'mlkem768_encaps', 'mlkem768_decaps']

Q = 3329
N = 256
K = 3
ETA1 = 2
ETA2 = 2
DU = 10
DV = 4


def _bitrev7(i: int) -> int:
    return int(f'{i:07b}'[::-1], 2)


ZETAS = tuple(pow(17, _bitrev7(i), Q) for i in range(128))
GAMMAS = tuple(pow(17, 2 * _bitrev7(i) + 1, Q) for i in range(128))
_INV128 = pow(128, Q - 2, Q)  # 3303


def _ntt(f):
    f = list(f)
    q = Q
    i = 1
    length = 128
    while length >= 2:
        for start in range(0, 256, 2 * length):
            z = ZETAS[i]
            i += 1
            for j in range(start, start + length):
                t = z * f[j + length] % q
                f[j + length] = (f[j] - t) % q
                f[j] = (f[j] + t) % q
        length >>= 1
    return f


def _intt(f):
    f = list(f)
    q = Q
    i = 127
    length = 2
    while length <= 128:
        for start in range(0, 256, 2 * length):
            z = ZETAS[i]
            i -= 1
            for j in range(start, start + length):
                t = f[j]
                u = f[j + length]
                f[j] = (t + u) % q
                f[j + length] = z * (u - t) % q
        length <<= 1
    inv = _INV128
    return [x * inv % q for x in f]


def _mul_ntt(f, g):
    q = Q
    h = [0] * 256
    for i in range(128):
        a0, a1, b0, b1 = f[2 * i], f[2 * i + 1], g[2 * i], g[2 * i + 1]
        h[2 * i] = (a0 * b0 + a1 * b1 % q * GAMMAS[i]) % q
        h[2 * i + 1] = (a0 * b1 + a1 * b0) % q
    return h


def _add(f, g):
    q = Q
    return [(a + b) % q for a, b in zip(f, g)]


def _sub(f, g):
    q = Q
    return [(a - b) % q for a, b in zip(f, g)]


def _sample_ntt(seed: bytes):
    """SampleNTT (алгоритм 7): отбор коэффициентов < q из потока SHAKE128."""
    q = Q
    n = 168 * 4
    while True:
        buf = hashlib.shake_128(seed).digest(n)
        out = []
        for p in range(0, n - 2, 3):
            c0, c1, c2 = buf[p], buf[p + 1], buf[p + 2]
            d1 = c0 + 256 * (c1 & 15)
            d2 = (c1 >> 4) + 16 * c2
            if d1 < q:
                out.append(d1)
                if len(out) == 256:
                    return out
            if d2 < q:
                out.append(d2)
                if len(out) == 256:
                    return out
        n += 168 * 2


def _cbd(b: bytes, eta: int):
    """SamplePolyCBD (алгоритм 8)."""
    bits = int.from_bytes(b, 'little')
    q = Q
    out = []
    mask = (1 << eta) - 1
    for i in range(256):
        x = bits >> (2 * i * eta)
        a = (x & mask).bit_count()
        c = ((x >> eta) & mask).bit_count()
        out.append((a - c) % q)
    return out


def _prf(eta: int, s: bytes, b: int) -> bytes:
    return hashlib.shake_256(s + bytes([b])).digest(64 * eta)


def _encode(f, d: int) -> bytes:
    v = 0
    for i in range(255, -1, -1):
        v = (v << d) | f[i]
    return v.to_bytes(32 * d, 'little')


def _decode(b: bytes, d: int):
    v = int.from_bytes(b, 'little')
    m = (1 << d) - 1
    out = [(v >> (d * i)) & m for i in range(256)]
    return out


def _compress(f, d: int):
    q = Q
    m = (1 << d) - 1
    half = q // 2
    return [(((x << d) + half) // q) & m for x in f]


def _decompress(f, d: int):
    q = Q
    half = 1 << (d - 1)
    return [(y * q + half) >> d for y in f]


def _gen_matrix(rho: bytes):
    """A_hat[i][j] = SampleNTT(rho || j || i)."""
    return [[_sample_ntt(rho + bytes([j, i])) for j in range(K)] for i in range(K)]


def _G(data: bytes):
    h = hashlib.sha3_512(data).digest()
    return h[:32], h[32:]


def _H(data: bytes) -> bytes:
    return hashlib.sha3_256(data).digest()


def _J(data: bytes) -> bytes:
    return hashlib.shake_256(data).digest(32)


def _pke_keygen(d: bytes):
    rho, sigma = _G(d + bytes([K]))
    a = _gen_matrix(rho)
    nn = 0
    s = []
    for _ in range(K):
        s.append(_cbd(_prf(ETA1, sigma, nn), ETA1))
        nn += 1
    e = []
    for _ in range(K):
        e.append(_cbd(_prf(ETA1, sigma, nn), ETA1))
        nn += 1
    s_hat = [_ntt(x) for x in s]
    e_hat = [_ntt(x) for x in e]
    t_hat = []
    for i in range(K):
        acc = e_hat[i]
        for j in range(K):
            acc = _add(acc, _mul_ntt(a[i][j], s_hat[j]))
        t_hat.append(acc)
    ek = b''.join(_encode(t, 12) for t in t_hat) + rho
    dk = b''.join(_encode(s, 12) for s in s_hat)
    return ek, dk


def _pke_encrypt(ek: bytes, m: bytes, r: bytes) -> bytes:
    t_hat = [_decode(ek[384 * i:384 * (i + 1)], 12) for i in range(K)]
    rho = ek[384 * K:]
    a = _gen_matrix(rho)
    nn = 0
    y = []
    for _ in range(K):
        y.append(_cbd(_prf(ETA1, r, nn), ETA1))
        nn += 1
    e1 = []
    for _ in range(K):
        e1.append(_cbd(_prf(ETA2, r, nn), ETA2))
        nn += 1
    e2 = _cbd(_prf(ETA2, r, nn), ETA2)
    y_hat = [_ntt(x) for x in y]
    u = []
    for i in range(K):
        acc = [0] * 256
        for j in range(K):
            acc = _add(acc, _mul_ntt(a[j][i], y_hat[j]))
        u.append(_add(_intt(acc), e1[i]))
    mu = _decompress(_decode(m, 1), 1)
    acc = [0] * 256
    for j in range(K):
        acc = _add(acc, _mul_ntt(t_hat[j], y_hat[j]))
    v = _add(_add(_intt(acc), e2), mu)
    c1 = b''.join(_encode(_compress(x, DU), DU) for x in u)
    c2 = _encode(_compress(v, DV), DV)
    return c1 + c2


def _pke_decrypt(dk: bytes, c: bytes) -> bytes:
    u = [_decompress(_decode(c[32 * DU * i:32 * DU * (i + 1)], DU), DU) for i in range(K)]
    v = _decompress(_decode(c[32 * DU * K:], DV), DV)
    s_hat = [_decode(dk[384 * i:384 * (i + 1)], 12) for i in range(K)]
    acc = [0] * 256
    for i in range(K):
        acc = _add(acc, _mul_ntt(s_hat[i], _ntt(u[i])))
    w = _sub(v, _intt(acc))
    return _encode(_compress(w, 1), 1)


EK_LEN = 384 * K + 32          # 1184
DK_LEN = 768 * K + 96          # 2400
CT_LEN = 32 * (DU * K + DV)    # 1088


def mlkem768_keygen(d: bytes, z: bytes):
    """ML-KEM.KeyGen_internal (алгоритм 16): (ek, dk). d и z — по 32 случайных байта."""
    if len(d) != 32 or len(z) != 32:
        raise ValueError('ML-KEM: d и z — по 32 байта')
    ek, dk_pke = _pke_keygen(d)
    return ek, dk_pke + ek + _H(ek) + z


def _check_ek(ek: bytes):
    if len(ek) != EK_LEN:
        raise InvalidKey(f'ML-KEM: ключ инкапсуляции {len(ek)} байт вместо {EK_LEN}')
    for i in range(K):
        part = ek[384 * i:384 * (i + 1)]
        if any(x >= Q for x in _decode(part, 12)):
            raise InvalidKey('ML-KEM: коэффициент ключа инкапсуляции ≥ q')


def mlkem768_encaps(ek: bytes, m: bytes):
    """ML-KEM.Encaps_internal (алгоритм 17): (общий секрет K, шифртекст c). m — 32 случайных байта."""
    _check_ek(ek)
    k, r = _G(m + _H(ek))
    return k, _pke_encrypt(ek, m, r)


def mlkem768_decaps(dk: bytes, c: bytes) -> bytes:
    """ML-KEM.Decaps_internal (алгоритм 18) с неявным отказом."""
    if len(c) != CT_LEN:
        raise InvalidKey(f'ML-KEM: шифртекст {len(c)} байт вместо {CT_LEN}')
    if len(dk) != DK_LEN:
        raise ValueError('ML-KEM: ключ декапсуляции неверной длины')
    dk_pke = dk[:384 * K]
    ek = dk[384 * K:768 * K + 32]
    h = dk[768 * K + 32:768 * K + 64]
    z = dk[768 * K + 64:]
    m2 = _pke_decrypt(dk_pke, c)
    k2, r2 = _G(m2 + h)
    k_bar = _J(z + c)
    c2 = _pke_encrypt(ek, m2, r2)
    # Сравнение шифртекстов: на стороне клиента утечка по времени здесь не даёт атакующему ничего
    # полезного (ключ одноразовый), но сравниваем всё равно за постоянное время.
    return k2 if hmac.compare_digest(c, c2) else k_bar


class MLKEM768:
    """Удобная обёртка: один ключ на соединение."""

    __slots__ = ('ek', '_dk')

    def __init__(self, random64: bytes):
        self.ek, self._dk = mlkem768_keygen(random64[:32], random64[32:64])

    def decaps(self, c: bytes) -> bytes:
        return mlkem768_decaps(self._dk, c)
