# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Распаковщик brotli (RFC 7932): потоковый, с потолком на вывод (защита от «бомб»).

Потоковость: декодер работает «командами» (RFC 7932 §9.3). Перед каждой командой и перед каждым
заголовком мета-блока запоминается небольшая контрольная точка (позиция в битах, длина вывода, счётчики
блоков, кольцо расстояний). Если вход кончился посреди команды, состояние откатывается к точке и декодер
ждёт следующую порцию. Сжатие не реализовано (не нужно).
"""

from .brotli_data import DICTIONARY, LUT0, LUT1, LUT2, NDBITS, TRANSFORMS
from .veg import own_creature

__all__ = ['brotli_decompress', 'BrotliDecompressor', 'BrotliError']


class BrotliError(ValueError):
    """Поток brotli повреждён или превышен потолок вывода."""


class _NeedInput(Exception):
    """Внутреннее: входа не хватило — откатиться и ждать."""


def _build_doffset():
    off = [0] * 25
    for ln in range(24):
        off[ln + 1] = off[ln] + (ln * (1 << NDBITS[ln]) if ln >= 4 else 0)
    return tuple(off)


DOFFSET = _build_doffset()
assert DOFFSET[24] + 24 * (1 << NDBITS[24]) == len(DICTIONARY)


def _bases(extra, first):
    out = [first]
    for e in extra[:-1]:
        out.append(out[-1] + (1 << e))
    return tuple(out)


# RFC 7932 §5 и §6: число дополнительных бит; основания выводятся из него и первого значения
INS_EXTRA = (0, 0, 0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 7, 8, 9, 10, 12, 14, 24)
INS_BASE = _bases(INS_EXTRA, 0)
COPY_EXTRA = (0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 7, 8, 9, 10, 24)
COPY_BASE = _bases(COPY_EXTRA, 2)
BLEN_EXTRA = (2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 6, 6, 7, 8, 9, 10, 11, 12, 13, 24)
BLEN_BASE = _bases(BLEN_EXTRA, 1)
assert INS_BASE[23] == 22594 and COPY_BASE[23] == 2118 and BLEN_BASE[25] == 16625
# ячейки таблицы insert-and-copy (§5): (смещение кода вставки, смещение кода копирования)
CELLS = ((0, 0), (0, 8), (0, 0), (0, 8), (8, 0), (8, 8), (0, 16), (16, 0), (8, 16), (16, 8), (16, 16))
CODE_LEN_ORDER = (1, 2, 3, 4, 0, 5, 17, 6, 16, 7, 8, 9, 10, 11, 12, 13, 14, 15)
ROOT_BITS = 8


def _rev(code: int, n: int) -> int:
    r = 0
    for _ in range(n):
        r = (r << 1) | (code & 1)
        code >>= 1
    return r


def _build_table(lengths, creature):
    """Канонический префиксный код (§3.2) → таблица для чтения младшими битами вперёд.

    Возвращает (root_bits, root, subs): root[v] >= 0 — (символ << 4) | длина; иначе ~id подтаблицы.
    Сборка таблиц — главная работа на заголовке мета-блока: платим до неё (алфавит + корень + подтаблицы).
    """
    maxlen = max(lengths)
    creature.stress(len(lengths) + (1 << min(maxlen, ROOT_BITS)) + (1 << max(maxlen - ROOT_BITS, 0)),
                    'таблица Хаффмана brotli')
    nonzero = [(s, ln) for s, ln in enumerate(lengths) if ln]
    if not nonzero:
        raise BrotliError('brotli: пустой префиксный код')
    bl_count = [0] * 16
    for _, ln in nonzero:
        bl_count[ln] += 1
    code = 0
    next_code = [0] * 16
    for bits in range(1, 16):
        code = (code + bl_count[bits - 1]) << 1
        next_code[bits] = code
    rbits = min(maxlen, ROOT_BITS)
    root = [None] * (1 << rbits)
    long_codes = {}
    for s, ln in nonzero:
        c = next_code[ln]
        next_code[ln] += 1
        r = _rev(c, ln)
        if ln <= rbits:
            e = (s << 4) | ln
            for k in range(r, 1 << rbits, 1 << ln):
                root[k] = e
        else:
            long_codes.setdefault(r & ((1 << rbits) - 1), []).append((s, ln, r >> rbits))
    subs = []
    for idx, items in long_codes.items():
        sb = max(ln for _, ln, _ in items) - rbits
        st = [None] * (1 << sb)
        for s, ln, hi in items:
            step = 1 << (ln - rbits)
            for k in range(hi, 1 << sb, step):
                st[k] = (s << 4) | ln
        root[idx] = ~len(subs)
        subs.append((sb, tuple(st)))
    return rbits, tuple(root), tuple(subs)


def _single(sym):
    return 0, ((sym << 4),), ()


class _Bits:
    """Чтение бит младшими вперёд из растущего буфера."""

    __slots__ = ('buf', 'pos')

    def __init__(self):
        self.buf = bytearray()
        self.pos = 0  # в битах

    def avail(self) -> int:
        return len(self.buf) * 8 - self.pos

    def bits(self, n: int) -> int:
        if not n:
            return 0
        p = self.pos
        if p + n > len(self.buf) * 8:
            raise _NeedInput
        b = p >> 3
        v = int.from_bytes(self.buf[b:b + (((p & 7) + n + 7) >> 3)], 'little') >> (p & 7)
        self.pos = p + n
        return v & ((1 << n) - 1)

    def sym(self, table) -> int:
        rbits, root, subs = table
        p = self.pos
        b = p >> 3
        v = int.from_bytes(self.buf[b:b + 3], 'little') >> (p & 7)
        e = root[v & ((1 << rbits) - 1)]
        if e < 0:
            sb, st = subs[~e]
            e = st[(v >> rbits) & ((1 << sb) - 1)]
            if e is None:
                raise BrotliError('brotli: неверный префиксный код')
        elif e is None:
            raise BrotliError('brotli: неверный префиксный код')
        n = e & 15
        if p + n > len(self.buf) * 8:
            raise _NeedInput
        self.pos = p + n
        return e >> 4

    def align_zero(self):
        r = (-self.pos) & 7
        if r and self.bits(r):
            raise BrotliError('brotli: биты выравнивания не нулевые')

    def compact(self):
        b = self.pos >> 3
        if b > 65536:
            del self.buf[:b]
            self.pos -= b * 8


def _ferment(w: bytearray, pos: int) -> int:
    c = w[pos]
    if c < 192:
        if 97 <= c <= 122:
            w[pos] = c ^ 32
        return 1
    if c < 224:
        if pos + 1 < len(w):
            w[pos + 1] ^= 32
        return 2
    if pos + 2 < len(w):
        w[pos + 2] ^= 5
    return 3


def _transform(word: bytes, tid: int) -> bytes:
    prefix, kind, suffix = TRANSFORMS[tid]
    w = bytearray(word)
    if kind == 1:
        if w:
            _ferment(w, 0)
    elif kind == 2:
        i = 0
        while i < len(w):
            i += _ferment(w, i)
    elif 3 <= kind <= 11:
        k = kind - 2
        w = w[k:] if len(w) >= k else bytearray()
    elif 12 <= kind <= 20:
        k = kind - 11
        w = w[:len(w) - k] if len(w) >= k else bytearray()
    return prefix + bytes(w) + suffix


class BrotliDecompressor:
    """Потоковый распаковщик: decompress(порция, max_output) → не больше max_output байт; .eof — поток кончился.

    creature — организм процесса (не задан — свой). Окно и неотданный вывод держат кортизол; по концу потока
    (или close()) память отпускается.
    """

    def __init__(self, creature=None):
        self._c = own_creature(creature)
        self._charged = 0
        self._br = _Bits()
        self._out = bytearray()       # окно истории + ещё не отданный вывод
        self._emitted = 0             # индекс в _out первого неотданного байта
        self._total = 0               # всего байт распаковано
        self._phase = 'stream'
        self._window = 0
        self._dist = [16, 15, 11, 4]  # кольцо: [-1] — последнее расстояние
        self._eof = False
        self.unused_data = b''
        self._mb = None               # параметры текущего мета-блока
        self._mb_left = 0

    @property
    def eof(self) -> bool:
        return self._eof and self._emitted == len(self._out)

    @property
    def needs_input(self) -> bool:
        return not self._eof and self._emitted == len(self._out)

    def decompress(self, data: bytes = b'', max_output: int = 65536) -> bytes:
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError('brotli: вход — bytes')
        if max_output <= 0:
            raise ValueError('brotli: max_output должен быть > 0')
        self._c.stress(1 + (len(data) >> 10), 'вход brotli')
        if data:
            if self._eof:
                self.unused_data += bytes(data)
            else:
                self._br.buf += data
        if not self._eof:
            self._run(max_output)
        avail = len(self._out) - self._emitted
        n = min(avail, max_output)
        res = bytes(self._out[self._emitted:self._emitted + n])
        self._emitted += n
        # окно: держим не больше window байт уже отданного вывода
        keep = self._window
        if self._emitted > keep + 65536:
            cut = self._emitted - keep
            del self._out[:cut]
            self._emitted -= cut
            self._mem(-cut)
        if self._eof and self._emitted == len(self._out):
            self.close()
        return res

    def _mem(self, n):
        """Кортизол за окно/вывод: + перед ростом, − при освобождении."""
        if n > 0:
            self._c.charge(n, 'вывод brotli')
            self._charged += n
        elif n < 0:
            n = min(-n, self._charged)
            self._c.release(n)
            self._charged -= n

    def close(self):
        """Отпустить память (окно и неотданный вывод). Дальше распаковывать нельзя."""
        self._mem(-self._charged)
        self._out = bytearray()
        self._emitted = 0

    # --- основной цикл ---
    def _run(self, limit):
        br = self._br
        while not self._eof and len(self._out) - self._emitted < limit:
            save = br.pos
            try:
                if self._phase == 'stream':
                    self._read_stream_header()
                    self._phase = 'mb'
                elif self._phase == 'mb':
                    self._read_mb_header()
                elif self._phase == 'raw':
                    self._copy_raw(limit)
                elif self._phase == 'skip':
                    self._skip_meta()
                elif not self._commands(limit):
                    break  # команда откатилась сама — ждём вход
            except _NeedInput:
                br.pos = save
                break
            except IndexError:
                raise BrotliError('brotli: поток повреждён (выход за границы)') from None
        br.compact()

    def _read_stream_header(self):
        br = self._br
        if br.bits(1) == 0:
            wbits = 16
        else:
            n = br.bits(3)
            if n:
                wbits = 17 + n
            else:
                m = br.bits(3)
                if m == 1:
                    raise BrotliError('brotli: недопустимый размер окна (большое окно не поддержано)')
                wbits = 8 + m if m else 17
        self._window = (1 << wbits) - 16

    def _varlen_types(self):
        br = self._br
        if not br.bits(1):
            return 1
        n = br.bits(3)
        if n == 0:
            return 2
        return (1 << n) + br.bits(n) + 1

    def _read_prefix(self, alphabet):
        br = self._br
        hskip = br.bits(2)
        if hskip == 1:
            nsym = br.bits(2) + 1
            abits = (alphabet - 1).bit_length()
            syms = []
            for _ in range(nsym):
                s = br.bits(abits)
                if s >= alphabet or s in syms:
                    raise BrotliError('brotli: неверный простой префиксный код')
                syms.append(s)
            if nsym == 1:
                return _single(syms[0])
            if nsym == 2:
                lens = (1, 1)
            elif nsym == 3:
                lens = (1, 2, 2)
            else:
                lens = (1, 2, 3, 3) if br.bits(1) else (2, 2, 2, 2)
            lengths = [0] * alphabet
            for s, ln in zip(syms, lens):
                lengths[s] = ln
            return _build_table(lengths, self._c)
        # сложный код (§3.5)
        cl = [0] * 18
        space = 32
        num = 0
        for i in range(hskip, 18):
            p = br.pos
            b = p >> 3
            v4 = (int.from_bytes(br.buf[b:b + 2], 'little') >> (p & 7)) & 15
            low2 = v4 & 3
            if low2 == 0:
                ln, nb = 0, 2
            elif low2 == 2:
                ln, nb = 3, 2
            elif low2 == 1:
                ln, nb = 4, 2
            elif v4 & 7 == 3:
                ln, nb = 2, 3
            elif v4 == 7:
                ln, nb = 1, 4
            else:
                ln, nb = 5, 4
            br.bits(nb)
            sym = CODE_LEN_ORDER[i]
            cl[sym] = ln
            if ln:
                space -= 32 >> ln
                num += 1
                if space <= 0:
                    break
        if num != 1 and space != 0:
            raise BrotliError('brotli: неверный код длин кодов')
        if num == 1:
            clt = _single(next(s for s in range(18) if cl[s]))
        else:
            clt = _build_table(cl, self._c)
        lengths = [0] * alphabet
        prev_len = 8
        repeat = 0
        repeat_len = 0
        space = 32768
        i = 0
        while i < alphabet and space > 0:
            s = br.sym(clt)
            if s < 16:
                lengths[i] = s
                i += 1
                repeat = 0
                if s:
                    prev_len = s
                    space -= 32768 >> s
            else:
                extra = 2 if s == 16 else 3
                new_len = prev_len if s == 16 else 0
                if repeat_len != new_len:
                    repeat = 0
                    repeat_len = new_len
                old = repeat
                if repeat > 0:
                    repeat = (repeat - 2) << extra
                repeat += br.bits(extra) + 3
                delta = repeat - old
                if i + delta > alphabet:
                    raise BrotliError('brotli: повтор длин кода выходит за алфавит')
                for k in range(i, i + delta):
                    lengths[k] = repeat_len
                i += delta
                if repeat_len:
                    space -= delta * (32768 >> repeat_len)
        if space != 0:
            raise BrotliError('brotli: неполный префиксный код')
        if sum(1 for x in lengths if x) < 2:
            raise BrotliError('brotli: в сложном коде меньше двух символов')
        return _build_table(lengths, self._c)

    def _block_count(self, table):
        c = self._br.sym(table)
        return BLEN_BASE[c] + self._br.bits(BLEN_EXTRA[c])

    def _context_map(self, size, ntrees):
        self._c.stress(1 + (size >> 6), 'карта контекстов brotli')
        br = self._br
        rlemax = br.bits(4) + 1 if br.bits(1) else 0
        table = self._read_prefix(ntrees + rlemax)
        cmap = [0] * size
        i = 0
        while i < size:
            c = br.sym(table)
            if c == 0:
                i += 1
            elif c <= rlemax:
                reps = (1 << c) + br.bits(c)
                if i + reps > size:
                    raise BrotliError('brotli: повтор нулей выходит за карту контекстов')
                i += reps
            else:
                cmap[i] = c - rlemax
                i += 1
        if br.bits(1):
            mtf = list(range(256))
            for k in range(size):
                idx = cmap[k]
                val = mtf[idx]
                cmap[k] = val
                if idx:
                    del mtf[idx]
                    mtf.insert(0, val)
        return cmap

    def _read_mb_header(self):
        self._c.stress(1, 'мета-блок brotli')
        br = self._br
        islast = br.bits(1)
        if islast and br.bits(1):
            br.align_zero()
            self._finish()
            return
        mn = br.bits(2)
        if mn == 3:
            if br.bits(1):
                raise BrotliError('brotli: зарезервированный бит не ноль')
            nb = br.bits(2)
            skip = 0
            if nb:
                skip = br.bits(8 * nb)
                if nb > 1 and not skip >> (8 * (nb - 1)):
                    raise BrotliError('brotli: лишний нулевой байт длины метаданных')
                skip += 1
            br.align_zero()
            self._mb_left = skip
            self._mb_last = islast
            self._phase = 'skip'
            return
        nibbles = mn + 4
        mlen = br.bits(4 * nibbles)
        if nibbles > 4 and not mlen >> (4 * (nibbles - 1)):
            raise BrotliError('brotli: лишний нулевой полубайт длины мета-блока')
        mlen += 1
        if not islast and br.bits(1):
            br.align_zero()
            self._mb_left = mlen
            self._mb_last = False
            self._phase = 'raw'
            return
        types = []
        for alphabet_kind in range(3):  # L, I, D
            n = self._varlen_types()
            if n >= 2:
                tt = self._read_prefix(n + 2)
                ct = self._read_prefix(26)
                cnt = self._block_count(ct)
                types.append([n, tt, ct, 0, 1, cnt])  # nbl, таблица типов, таблица длин, тип, пред. тип, счётчик
            else:
                types.append([1, None, None, 0, 1, 1 << 24])
        npostfix = br.bits(2)
        ndirect = br.bits(4) << npostfix
        nbl_l = types[0][0]
        cmodes = [br.bits(2) for _ in range(nbl_l)]
        ntrees_l = self._varlen_types()
        cmap_l = self._context_map(64 * nbl_l, ntrees_l) if ntrees_l >= 2 else [0] * (64 * nbl_l)
        nbl_d = types[2][0]
        ntrees_d = self._varlen_types()
        cmap_d = self._context_map(4 * nbl_d, ntrees_d) if ntrees_d >= 2 else [0] * (4 * nbl_d)
        lit = [self._read_prefix(256) for _ in range(ntrees_l)]
        ins = [self._read_prefix(704) for _ in range(types[1][0])]
        dist_alpha = 16 + ndirect + (48 << npostfix)
        dist = [self._read_prefix(dist_alpha) for _ in range(ntrees_d)]
        self._mb = {
            'types': types, 'npostfix': npostfix, 'ndirect': ndirect, 'cmodes': cmodes,
            'cmap_l': cmap_l, 'cmap_d': cmap_d, 'lit': lit, 'ins': ins, 'dist': dist,
        }
        self._mb_left = mlen
        self._mb_last = bool(islast)
        self._phase = 'cmd'

    def _end_mb(self):
        if self._mb_last:
            self._br.align_zero()
            self._finish()
        else:
            self._phase = 'mb'

    def _finish(self):
        self._eof = True
        br = self._br
        rest = bytes(br.buf[(br.pos + 7) >> 3:])
        self.unused_data = rest
        br.buf = bytearray()
        br.pos = 0

    def _copy_raw(self, limit):
        br = self._br
        if br.pos & 7:
            raise BrotliError('brotli: несжатый блок не выровнен')
        b = br.pos >> 3
        n = min(self._mb_left, len(br.buf) - b)
        if n <= 0:
            raise _NeedInput
        self._c.stress(1 + (n >> 10), 'несжатый блок brotli')
        self._mem(n)
        self._out += br.buf[b:b + n]
        self._total += n
        br.pos += 8 * n
        self._mb_left -= n
        if not self._mb_left:
            self._end_mb()

    def _skip_meta(self):
        br = self._br
        b = br.pos >> 3
        n = min(self._mb_left, len(br.buf) - b)
        if self._mb_left and n <= 0:
            raise _NeedInput
        br.pos += 8 * n
        self._mb_left -= n
        if not self._mb_left:
            self._end_mb()

    def _switch(self, st):
        """Переключение блока (§6): st = [nbl, таблица типов, таблица длин, тип, пред. тип, счётчик]."""
        br = self._br
        c = br.sym(st[1])
        if c == 0:
            new = st[4]
        elif c == 1:
            new = (st[3] + 1) % st[0]
        else:
            new = c - 2
        if new >= st[0]:
            raise BrotliError('brotli: тип блока вне диапазона')
        st[4] = st[3]
        st[3] = new
        st[5] = self._block_count(st[2])

    def _commands(self, limit) -> bool:
        """Команды мета-блока; каждая — атомарно. False — входа не хватило (состояние откачено к команде)."""
        br = self._br
        mb = self._mb
        tl, ti, td = mb['types']
        out = self._out
        lit_tables = mb['lit']
        cmap_l = mb['cmap_l']
        cmodes = mb['cmodes']
        npostfix = mb['npostfix']
        ndirect = mb['ndirect']
        pmask = (1 << npostfix) - 1
        window = self._window
        while self._mb_left > 0 and len(out) - self._emitted < limit:
            # контрольная точка
            cp = (br.pos, len(out), self._total, self._mb_left, tl[3:], ti[3:], td[3:], list(self._dist))
            charged_before = self._charged
            try:
                if ti[5] == 0:
                    self._switch(ti)
                ti[5] -= 1
                code = br.sym(mb['ins'][ti[3]])
                if code >= 704:
                    raise BrotliError('brotli: код insert-and-copy вне алфавита')
                io, co = CELLS[code >> 6]
                ic = io + ((code >> 3) & 7)
                cc = co + (code & 7)
                ilen = INS_BASE[ic] + br.bits(INS_EXTRA[ic])
                clen = COPY_BASE[cc] + br.bits(COPY_EXTRA[cc])
                implicit0 = code < 128
                if ilen > self._mb_left:
                    raise BrotliError('brotli: вставка выходит за мета-блок')
                c = self._c
                c.stress(1 + (ilen >> 4) + (min(clen, self._mb_left) >> 10), 'команда brotli')
                if ilen:
                    self._mem(ilen)
                # литералы
                if ilen:
                    p1 = out[-1] if out else 0
                    p2 = out[-2] if len(out) > 1 else 0
                    for _ in range(ilen):
                        if tl[5] == 0:
                            self._switch(tl)
                        tl[5] -= 1
                        bt = tl[3]
                        m = cmodes[bt]
                        if m == 0:
                            cid = p1 & 63
                        elif m == 1:
                            cid = p1 >> 2
                        elif m == 2:
                            cid = LUT0[p1] | LUT1[p2]
                        else:
                            cid = (LUT2[p1] << 3) | LUT2[p2]
                        b = br.sym(lit_tables[cmap_l[64 * bt + cid]])
                        out.append(b)
                        p2 = p1
                        p1 = b
                    self._total += ilen
                    self._mb_left -= ilen
                if self._mb_left == 0:
                    break
                # расстояние
                dring = self._dist
                if implicit0:
                    distance = dring[-1]
                    push = False
                else:
                    if td[5] == 0:
                        self._switch(td)
                    td[5] -= 1
                    cidd = clen - 2 if clen < 5 else 3
                    dcode = br.sym(mb['dist'][mb['cmap_d'][4 * td[3] + cidd]])
                    push = dcode != 0
                    if dcode < 16:
                        if dcode < 4:
                            distance = dring[-1 - dcode]
                        else:
                            base = dring[-1] if dcode < 10 else dring[-2]
                            k = dcode - 4 if dcode < 10 else dcode - 10
                            delta = (k >> 1) + 1
                            distance = base - delta if k % 2 == 0 else base + delta
                        if distance <= 0:
                            raise BrotliError('brotli: особое расстояние ≤ 0')
                    elif dcode < 16 + ndirect:
                        distance = dcode - 15
                    else:
                        x = dcode - ndirect - 16
                        ndistbits = 1 + (x >> (npostfix + 1))
                        hcode = x >> npostfix
                        lcode = x & pmask
                        offset = ((2 + (hcode & 1)) << ndistbits) - 4
                        distance = ((offset + br.bits(ndistbits)) << npostfix) + lcode + ndirect + 1
                max_dist = min(window, self._total)
                if distance > max_dist:
                    # слово словаря
                    if clen < 4 or clen > 24:
                        raise BrotliError('brotli: длина слова словаря вне 4..24')
                    nd = NDBITS[clen]
                    word_id = distance - max_dist - 1
                    idx = word_id & ((1 << nd) - 1)
                    tid = word_id >> nd
                    if tid > 120:
                        raise BrotliError('brotli: номер трансформации > 120')
                    off = DOFFSET[clen] + idx * clen
                    word = _transform(DICTIONARY[off:off + clen], tid)
                    if len(word) > self._mb_left:
                        raise BrotliError('brotli: слово словаря выходит за мета-блок')
                    self._mem(len(word))
                    out += word
                    self._total += len(word)
                    self._mb_left -= len(word)
                else:
                    if push:
                        dring.append(distance)
                        del dring[0]
                    if clen > self._mb_left:
                        raise BrotliError('brotli: копия выходит за мета-блок')
                    start = len(out) - distance
                    if start < 0:
                        raise BrotliError('brotli: расстояние за началом окна')
                    self._mem(clen)
                    if distance >= clen:
                        out += out[start:start + clen]
                    else:
                        pat = out[start:]
                        reps = clen // distance + 1
                        out += (pat * reps)[:clen]
                    self._total += clen
                    self._mb_left -= clen
            except _NeedInput:
                br.pos, ln, self._total, self._mb_left, tl[3:], ti[3:], td[3:], self._dist = cp
                self._mem(-(self._charged - charged_before))   # всё заряженное за эту команду
                del out[ln:]
                return False
        if self._mb_left == 0:
            self._end_mb()
        return True


def brotli_decompress(data: bytes, max_output: int, creature=None) -> bytes:
    """Распаковать поток целиком. Больше max_output байт — BrotliError (наследник ValueError).

    creature — организм процесса (не задан — свой): сторожит работу и память распаковки.
    """
    d = BrotliDecompressor(creature)
    out = d.decompress(data, max_output + 1)
    d.close()
    if len(out) > max_output:
        raise BrotliError(f'brotli: распакованное больше потолка {max_output} байт')
    if not d.eof:
        raise BrotliError('brotli: поток оборван')
    return out
