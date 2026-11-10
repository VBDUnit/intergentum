# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""AES-128/256 (FIPS 197), только шифрование блока — для режимов CTR и GCM.

Скорость на чистом Python достигается «вертикальной» раскладкой: N блоков счётчика шифруются разом.
Состояние хранится как 16 отрезков по N байт: отрезок p — байт p всех N блоков. Тогда
  SubBytes — один bytes.translate на всё состояние (работает на скорости C);
  ShiftRows — просто перестановка отрезков;
  MixColumns — сложение (XOR) четырёх переставленных копий, умноженных на 2, 3, 1, 1: умножение на
  константу совмещено с S-блоком в таблицах S2 = 2·S(x) и S3 = 3·S(x); XOR — над большими целыми.
Таблицы S-блока не переписаны из стандарта, а вычислены при импорте по его определению (§5.1.1 FIPS 197):
обратный элемент в GF(2^8) и аффинное преобразование.
"""

import struct

__all__ = ['AES', 'SBOX', 'INV_SBOX']


def _xtime(a: int) -> int:
    a <<= 1
    return (a ^ 0x11B) if a & 0x100 else a


def _gf_mul(a: int, b: int) -> int:
    r = 0
    while b:
        if b & 1:
            r ^= a
        a = _xtime(a)
        b >>= 1
    return r


def _build_sbox() -> bytes:
    inv = [0] * 256
    for a in range(1, 256):
        for b in range(1, 256):
            if _gf_mul(a, b) == 1:
                inv[a] = b
                break
    out = []
    for x in range(256):
        b = inv[x]
        s = b
        for sh in range(1, 5):
            s ^= ((b << sh) | (b >> (8 - sh))) & 0xFF
        out.append(s ^ 0x63)
    return bytes(out)


SBOX = _build_sbox()
_S1 = SBOX
_S2 = bytes(_xtime(s) for s in SBOX)
_S3 = bytes(_xtime(s) ^ s for s in SBOX)
assert SBOX[0x00] == 0x63 and SBOX[0x53] == 0xED  # пример из FIPS 197 §5.1.1

# Обратный шифр — «эквивалентный» (FIPS 197 §5.3.5): InvSubBytes склеивается с InvMixColumns в таблицы
# k·InvS(x) для k = 14, 11, 13, 9 — так же, как S2/S3 при зашифровании.
INV_SBOX = bytes(SBOX.index(i) for i in range(256))
_IS = INV_SBOX
_I14 = bytes(_gf_mul(14, v) for v in _IS)
_I11 = bytes(_gf_mul(11, v) for v in _IS)
_I13 = bytes(_gf_mul(13, v) for v in _IS)
_I09 = bytes(_gf_mul(9, v) for v in _IS)


def _perm(k: int) -> tuple:
    """Для слагаемого k (коэффициент [2,3,1,1][k]) — откуда брать байт для каждой позиции выхода.

    Позиция p = r + 4c (строка r, столбец c). Выход (r, c) = Σ_k коэф_k · S(s[(r+k)%4][(c + (r+k)%4) % 4]).
    """
    out = []
    for p in range(16):
        r, c = p % 4, p // 4
        ri = (r + k) % 4
        ci = (c + ri) % 4
        out.append(ri + 4 * ci)
    return tuple(out)


_PERMS = tuple(_perm(k) for k in range(4))
_SHIFT_ROWS = _PERMS[0]  # слагаемое 0 — это ровно ShiftRows


def _iperm(k: int) -> tuple:
    """Как _perm, но для InvShiftRows: s'(r, c) = s(r, (c − r) mod 4)."""
    out = []
    for p in range(16):
        r, c = p % 4, p // 4
        ri = (r + k) % 4
        out.append(ri + 4 * ((c - ri) % 4))
    return tuple(out)


_IPERMS = tuple(_iperm(k) for k in range(4))
_INV_SHIFT_ROWS = _IPERMS[0]


def _inv_mix_column_bytes(rk: bytes) -> bytes:
    out = bytearray(16)
    for c in range(0, 16, 4):
        a0, a1, a2, a3 = rk[c:c + 4]
        out[c] = _gf_mul(14, a0) ^ _gf_mul(11, a1) ^ _gf_mul(13, a2) ^ _gf_mul(9, a3)
        out[c + 1] = _gf_mul(9, a0) ^ _gf_mul(14, a1) ^ _gf_mul(11, a2) ^ _gf_mul(13, a3)
        out[c + 2] = _gf_mul(13, a0) ^ _gf_mul(9, a1) ^ _gf_mul(14, a2) ^ _gf_mul(11, a3)
        out[c + 3] = _gf_mul(11, a0) ^ _gf_mul(13, a1) ^ _gf_mul(9, a2) ^ _gf_mul(14, a3)
    return bytes(out)


def _rot_word(w):
    return w[1:] + w[:1]


class AES:
    """Шифр AES с ключом 16 или 32 байта. Только зашифрование (для CTR/GCM)."""

    __slots__ = ('rounds', '_rk', '_rk_cache', '_dk', '_dk_cache')

    def __init__(self, key: bytes):
        if not isinstance(key, (bytes, bytearray)):
            raise TypeError('ключ AES — bytes')
        nk = len(key) // 4
        if len(key) not in (16, 32):
            raise ValueError(f'ключ AES — 16 или 32 байта, пришло {len(key)}')
        self.rounds = nk + 6
        words = [bytes(key[4 * i:4 * i + 4]) for i in range(nk)]
        rcon = 1
        for i in range(nk, 4 * (self.rounds + 1)):
            t = words[i - 1]
            if i % nk == 0:
                t = _rot_word(t).translate(SBOX)
                t = bytes([t[0] ^ rcon]) + t[1:]
                rcon = _xtime(rcon)
            elif nk > 6 and i % nk == 4:
                t = t.translate(SBOX)
            words.append(bytes(a ^ b for a, b in zip(words[i - nk], t)))
        # ключ раунда r — 16 байт; байт позиции p = r_row + 4c — это байт r_row слова 4r + c
        self._rk = tuple(b''.join(words[4 * r:4 * r + 4]) for r in range(self.rounds + 1))
        self._rk_cache = None
        self._dk = None
        self._dk_cache = None

    def _round_keys_vertical(self, n: int):
        cache = self._rk_cache
        if cache is not None and cache[0] == n:
            return cache[1]
        rks = tuple(int.from_bytes(b''.join(bytes([rk[p]]) * n for p in range(16)), 'big') for rk in self._rk)
        self._rk_cache = (n, rks)
        return rks

    def encrypt_vertical(self, state: bytes, n: int) -> bytes:
        """Зашифровать n блоков в вертикальной раскладке (16 отрезков по n байт) → то же в той же раскладке."""
        rks = self._round_keys_vertical(n)
        size = 16 * n
        x = int.from_bytes(state, 'big') ^ rks[0]
        p0, p1, p2, p3 = _PERMS
        segs = [None] * 16
        for rnd in range(1, self.rounds):
            st = x.to_bytes(size, 'big')
            a = st.translate(_S2)
            b = st.translate(_S3)
            c = st.translate(_S1)
            t0 = b''.join([a[q * n:(q + 1) * n] for q in p0])
            t1 = b''.join([b[q * n:(q + 1) * n] for q in p1])
            for i in range(16):
                segs[i] = c[p2[i] * n:(p2[i] + 1) * n]
            t2 = b''.join(segs)
            for i in range(16):
                segs[i] = c[p3[i] * n:(p3[i] + 1) * n]
            t3 = b''.join(segs)
            x = (int.from_bytes(t0, 'big') ^ int.from_bytes(t1, 'big') ^ int.from_bytes(t2, 'big')
                 ^ int.from_bytes(t3, 'big') ^ rks[rnd])
        st = x.to_bytes(size, 'big').translate(_S1)
        last = b''.join([st[q * n:(q + 1) * n] for q in _SHIFT_ROWS])
        return (int.from_bytes(last, 'big') ^ rks[self.rounds]).to_bytes(size, 'big')

    def _dec_keys_vertical(self, n: int):
        if self._dk is None:
            nr = self.rounds
            self._dk = tuple(self._rk[r] if r in (0, nr) else _inv_mix_column_bytes(self._rk[r])
                             for r in range(nr + 1))
        cache = self._dk_cache
        if cache is not None and cache[0] == n:
            return cache[1]
        dks = tuple(int.from_bytes(b''.join(bytes([dk[p]]) * n for p in range(16)), 'big') for dk in self._dk)
        self._dk_cache = (n, dks)
        return dks

    def decrypt_vertical(self, state: bytes, n: int) -> bytes:
        """Расшифровать n блоков в вертикальной раскладке (эквивалентный обратный шифр)."""
        dks = self._dec_keys_vertical(n)
        size = 16 * n
        x = int.from_bytes(state, 'big') ^ dks[self.rounds]
        p0, p1, p2, p3 = _IPERMS
        for rnd in range(self.rounds - 1, 0, -1):
            st = x.to_bytes(size, 'big')
            a, b, c, d = st.translate(_I14), st.translate(_I11), st.translate(_I13), st.translate(_I09)
            t0 = b''.join([a[q * n:(q + 1) * n] for q in p0])
            t1 = b''.join([b[q * n:(q + 1) * n] for q in p1])
            t2 = b''.join([c[q * n:(q + 1) * n] for q in p2])
            t3 = b''.join([d[q * n:(q + 1) * n] for q in p3])
            x = (int.from_bytes(t0, 'big') ^ int.from_bytes(t1, 'big') ^ int.from_bytes(t2, 'big')
                 ^ int.from_bytes(t3, 'big') ^ dks[rnd])
        st = x.to_bytes(size, 'big').translate(_IS)
        last = b''.join([st[q * n:(q + 1) * n] for q in _INV_SHIFT_ROWS])
        return (int.from_bytes(last, 'big') ^ dks[0]).to_bytes(size, 'big')

    def decrypt_block(self, block: bytes) -> bytes:
        if len(block) != 16:
            raise ValueError('блок AES — 16 байт')
        return self.decrypt_vertical(bytes(block), 1)

    def cbc_decrypt(self, iv: bytes, data: bytes) -> bytes:
        """CBC-расшифровка без снятия дополнения; длина кратна 16. Все блоки — разом (вертикально)."""
        if len(iv) != 16 or len(data) % 16:
            raise ValueError('CBC: IV 16 байт, данные кратны 16')
        n = len(data) // 16
        if not n:
            return b''
        out = []
        step = 4096 * 16
        prev = iv
        for off in range(0, len(data), step):
            chunk = data[off:off + step]
            k = len(chunk) // 16
            state = b''.join([chunk[p::16] for p in range(16)])
            dec = self.decrypt_vertical(state, k)
            plain = bytearray(16 * k)
            for p in range(16):
                plain[p::16] = dec[p * k:(p + 1) * k]
            chain = prev + chunk[:-16]
            out.append((int.from_bytes(plain, 'big') ^ int.from_bytes(chain, 'big')).to_bytes(16 * k, 'big'))
            prev = chunk[-16:]
        return b''.join(out)

    def cbc_encrypt(self, iv: bytes, data: bytes) -> bytes:
        """CBC-зашифрование (строго последовательное — по блоку; для запросов скорость не важна)."""
        if len(iv) != 16 or len(data) % 16:
            raise ValueError('CBC: IV 16 байт, данные кратны 16')
        out = []
        prev = int.from_bytes(iv, 'big')
        for i in range(0, len(data), 16):
            blk = (int.from_bytes(data[i:i + 16], 'big') ^ prev).to_bytes(16, 'big')
            c = self.encrypt_vertical(blk, 1)
            out.append(c)
            prev = int.from_bytes(c, 'big')
        return b''.join(out)

    def encrypt_block(self, block: bytes) -> bytes:
        if len(block) != 16:
            raise ValueError('блок AES — 16 байт')
        return self.encrypt_vertical(bytes(block), 1)

    def ctr_keystream(self, prefix12: bytes, counter: int, nblocks: int) -> bytes:
        """Поток ключа CTR в режиме GCM: блоки prefix12 || inc32(counter), counter, counter+1, …"""
        if nblocks <= 0:
            return b''
        n = nblocks
        if counter + n > 0x100000000:
            first = 0x100000000 - counter
            return (self.ctr_keystream(prefix12, counter, first) +
                    self.ctr_keystream(prefix12, 0, n - first))
        cb = struct.pack(f'>{n}I', *range(counter, counter + n))
        state = b''.join([bytes([prefix12[p]]) * n for p in range(12)] + [cb[k::4] for k in range(4)])
        enc = self.encrypt_vertical(state, n)
        out = bytearray(16 * n)
        for p in range(16):
            out[p::16] = enc[p * n:(p + 1) * n]
        return bytes(out)
