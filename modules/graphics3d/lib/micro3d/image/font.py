# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""image.font — встроенные шрифты: OpenType/CFF → пути глифов (АРХ_РЕНДЕР_МАТЕРИАЛЫ §24, ТЗ_ТЕКСТ_И_ИМЕНА Т1).

ОДИН модуль шрифтов на либу: 3D-текст (`scene/primitives/text.py`) и 2D-текст (подписи разметки)
берут контуры отсюда. Порт из microimg (`_otf.py`, `_fontdata.py` — код Дмитрия): чтение SFNT
(head, maxp, hhea/hmtx, cmap форматов 4/12) и интерпретатор Type2-charstring CFF, включая CID-шрифты
(FDArray/FDSelect — у Noto Sans) и flex. Шрифты — ТОЛЬКО встроенные: STIX Two Text (`serif`) и
Noto Sans (`sans`), по четыре начертания r/b/i/bi. Своих файлов шрифтов либа не грузит (враждебный
парсер наружу не открыт), но разбор всё равно закалён: испорченная программа глифа — честный отказ
(`DecodeError`/`UnsupportedError`), а не тихий пропуск и не чужое исключение.

Путь глифа — кортежи `("M", x, y)`, `("L", x, y)`, `("C", x1, y1, x2, y2, x, y)`, `("Z",)` в единицах
шрифта, Y вверх (как в шрифте); масштаб и переворот — забота вызывающего.

`FontLibrary` — ОБЪЕКТ (не модульный глобал, ARCHITECTURE п.9): распакованные семейства и
разобранные начертания. Распаковка семейства ~40 мс, разбор начертания ~6 мс, поэтому библиотеку
держит владелец текста (`Scene.fonts`; `Text` без сцены — свою). Пиклится пустой.
"""
import base64 as _b64
import lzma as _lzma
import struct as _struct

from collections import OrderedDict

from ..core import host as _host
from ..core.errors import DecodeError, MalformedError, UnsupportedError
from ..core.limits import _builder_h
from .fontdb import SystemFontIndex
from .sfnt import SfntFace, SfntReader, font_backstop
from .ttglyf import TrueTypeFace
from ._font_sans import SANS_B85
from ._font_serif import SERIF_B85

FAMILIES = ("serif", "sans")
_BLOBS = (("serif", SERIF_B85), ("sans", SANS_B85))    # кортеж — неизменяем (п.9)
VARIANTS = ("r", "b", "i", "bi")

#: ИЗМЕРЕНО: распаковка семейства — base85 (≤ 0.2 МБ) + словарь LZMA 0.5 МБ + контейнер (≤ 0.5 МБ),
#: округлено в опасную сторону. Транзитная память (scope): после распаковки живут только байты.
_UNPACK_PEAK = 2 << 20
#: путь глифа: до одного кортежа (~96 Б) на исполненный байт программы — в опасную сторону
_PATH_BYTES_PER_CODE_BYTE = 96
#: точки страха интерпретатора (КАНОН §10; выведены microimg: типичное / тяжело-честное → ×10)
_P_CS_OPS = 50_000          # операций на ОДИН глиф с субрутинами: 50–1000, тяжело ~5 тыс.
_P_CS_STACK = 480           # стек операндов: спецификация — 48
_P_TASK_OPS = 15_000_000    # операций за задачу: плотная страница CJK ~3000 глифов × ~400 → ×10
_CS_OPS_BATCH = 1024        # как часто страх операций глифа (§22: пачками)


# ─────────────────────────────────────────────────────────────────────────────
# Чтение больших-endian полей с проверкой границ: любое смещение из файла сверяется с длиной ДО
# чтения — обрубок даёт DecodeError, а не struct.error/IndexError.
# ─────────────────────────────────────────────────────────────────────────────

def _rd(fmt, size, d, o):
    if o < 0 or o + size > len(d):
        raise DecodeError("шрифт: чтение за концом данных (смещение %d)" % o)
    return _struct.unpack_from(fmt, d, o)[0]


def _u8(d, o):
    if o < 0 or o >= len(d):
        raise DecodeError("шрифт: чтение за концом данных (смещение %d)" % o)
    return d[o]


def _u16(d, o):
    return _rd(">H", 2, d, o)


def _i16(d, o):
    return _rd(">h", 2, d, o)


def _u32(d, o):
    return _rd(">I", 4, d, o)


# ─────────────────────────────────────────────────────────────────────────────
# Данные: контейнер семейства (lzma + base85) → {начертание: байты OTF}
# ─────────────────────────────────────────────────────────────────────────────

def _unpack_family(family, h):
    """Распаковать семейство → {начертание: байты}. Плата ДО распаковки (§5)."""
    h.stress()
    with h.scope():
        h.charge(_UNPACK_PEAK)                         # §16: транзитный пик — до распаковки
        h.stress_amount(_UNPACK_PEAK / 4096.0)         # §3: работа распаковки ~ объёму
        try:
            raw = _lzma.decompress(_b64.b85decode(dict(_BLOBS)[family]))
        except (ValueError, _lzma.LZMAError) as e:
            raise DecodeError("шрифт %s: бандл повреждён (%s)" % (family, e)) from None
    n = _u16(raw, 0)
    pos = 2
    metas = []
    for _ in range(n):
        h.stress()
        klen = _u8(raw, pos)
        blen = _u32(raw, pos + 1)
        pos += 5
        if pos + klen > len(raw):
            raise DecodeError("шрифт %s: оглавление контейнера обрублено" % family)
        metas.append((raw[pos:pos + klen].decode("ascii", "replace"), blen))
        pos += klen
    out = {}
    for k, blen in metas:
        if pos + blen > len(raw):
            raise DecodeError("шрифт %s: начертание %s обрублено" % (family, k))
        out[k] = raw[pos:pos + blen]
        pos += blen
    h.charge(len(raw))                                 # живут байты начертаний
    return out


# ─────────────────────────────────────────────────────────────────────────────
# CFF: INDEX, DICT
# ─────────────────────────────────────────────────────────────────────────────

def _read_index(d, o, h):
    """CFF INDEX по смещению o → (список кусков, смещение после). Число элементов из файла
    оплачивается ДО построения списков (§25: верь худшему, что вход о себе заявил)."""
    count = _u16(d, o)
    o += 2
    if count == 0:
        return [], o
    osz = _u8(d, o)
    o += 1
    if osz < 1 or osz > 4:
        raise DecodeError("шрифт: INDEX с размером смещения %d" % osz)
    if o + (count + 1) * osz > len(d):
        raise DecodeError("шрифт: таблица смещений INDEX за концом данных")
    h.stress()
    h.stress_amount(count / 16.0)
    h.charge(count * 64)                               # список смещений + кусков (заголовки bytes)
    offs = []
    for i in range(count + 1):
        p = o + i * osz
        v = 0
        for k in range(osz):
            v = (v << 8) | d[p + k]
        offs.append(v)
    o += (count + 1) * osz
    base = o - 1
    if offs[0] != 1 or base + offs[-1] > len(d):
        raise DecodeError("шрифт: данные INDEX за концом")
    items = []
    for i in range(count):
        a, b = offs[i], offs[i + 1]
        if b < a:
            raise DecodeError("шрифт: INDEX со смещениями не по порядку")
        items.append(d[base + a:base + b])
    return items, base + offs[-1]


def _parse_dict(b, h):
    """CFF DICT (Top/Private/FD) → {оператор: [операнды]}; `12 xx` → 1200 + xx."""
    h.stress()
    h.stress_amount(len(b) / 16.0)
    ops = {}
    st = []
    i = 0
    n = len(b)
    while i < n:
        c = b[i]
        if c <= 21:                                    # оператор
            op = c
            i += 1
            if c == 12:
                op = 1200 + _u8(b, i)
                i += 1
            ops[op] = st
            st = []
        elif c == 28:
            st.append(_i16(b, i + 1)); i += 3
        elif c == 29:
            st.append(_rd(">i", 4, b, i + 1)); i += 5
        elif c == 30:                                  # вещественное полубайтами (BCD)
            i += 1
            s = ""
            done = False
            while i < n and not done:
                byte = b[i]; i += 1
                for nib in (byte >> 4, byte & 0xF):
                    if nib <= 9:
                        s += chr(48 + nib)
                    elif nib == 0xa:
                        s += "."
                    elif nib == 0xb:
                        s += "E"
                    elif nib == 0xc:
                        s += "E-"
                    elif nib == 0xe:
                        s += "-"
                    elif nib == 0xf:
                        done = True
                        break
                if len(s) > 64:                         # число длиннее 64 знаков — порча (§14)
                    raise DecodeError("шрифт: вещественное в DICT длиннее 64 знаков")
            try:
                st.append(float(s) if s else 0.0)
            except ValueError:
                raise DecodeError("шрифт: вещественное в DICT нечитаемо (%r)" % s) from None
        elif 32 <= c <= 246:
            st.append(c - 139); i += 1
        elif 247 <= c <= 250:
            st.append((c - 247) * 256 + _u8(b, i + 1) + 108); i += 2
        elif 251 <= c <= 254:
            st.append(-(c - 251) * 256 - _u8(b, i + 1) - 108); i += 2
        else:
            raise DecodeError("шрифт: зарезервированный байт %d в DICT" % c)
    return ops


def _int_operand(ops, op, k=0):
    """Целый операнд оператора DICT или None (нет оператора/операнда, нецелое — порча)."""
    v = ops.get(op)
    if v is None:
        return None
    if len(v) <= k:
        raise DecodeError("шрифт: у оператора DICT %d нет операнда %d" % (op, k))
    x = v[k]
    if not isinstance(x, int) and not (isinstance(x, float) and x.is_integer()):
        raise DecodeError("шрифт: смещение в DICT нецелое (%r)" % (x,))
    return int(x)


def _subr_bias(count):
    if count < 1240:
        return 107
    if count < 33900:
        return 1131
    return 32768


def _decode_blues(bluevals, otherblues):
    """BlueValues/OtherBlues (дельты парами) → зоны [(lo, hi, ref, is_bottom)] в единицах шрифта.

    `is_bottom` — зоны, на которых глиф СТОИТ (база, выносные вниз): их перехлёст стягивается на
    линию при растре. Верхние (x-высота, прописные) — без стягивания: точечная привязка сплющивает
    круглую шапку (как у источника)."""
    def cum(arr):
        out = []
        acc = 0
        for i, d in enumerate(arr):
            acc = int(d) if i == 0 else acc + int(d)
            out.append(acc)
        return out

    zones = []
    bv = cum(bluevals) if bluevals else []
    ob = cum(otherblues) if otherblues else []
    for i in range(0, len(bv) - 1, 2):
        lo, hi = bv[i], bv[i + 1]
        zones.append((lo, hi, hi, True) if i == 0 else (lo, hi, lo, False))
    for i in range(0, len(ob) - 1, 2):
        zones.append((ob[i], ob[i + 1], ob[i + 1], True))
    return tuple(zones)


# ─────────────────────────────────────────────────────────────────────────────
# Начертание
# ─────────────────────────────────────────────────────────────────────────────

class CffFace(SfntFace):
    """Начертание с контурами CFF (`.otf` и встроенные STIX/Noto): CFF-таблица — INDEX'ы, DICT'ы,
    CharStrings, Private/локальные субрутины, у CID-шрифтов — FDArray и FDSelect; контур глифа —
    интерпретатором Type2 (`_interpret`). Конструктор и путь глифа закалены на чужие байты
    (АРХ_ШРИФТЫ §3): только отказы micro3d или гибель существа."""

    kind = "cff"

    @font_backstop
    def __init__(self, data, h=None, index=0, path=None, builtin=False, reader=None):
        h = _builder_h(h)
        h.stress()
        h.bits_cost(len(data), 24)                     # §14: шрифт крупнее 16 МБ — странно
        reader = reader if reader is not None else SfntReader(data, h, index)
        SfntFace.__init__(self, reader, h, path, index, builtin)
        if "CFF " not in reader.tables:
            raise UnsupportedError("шрифт без таблицы 'CFF '")
        o, ln = reader.need("CFF ")
        self._read_cff(bytes(data[o:o + ln]), h)
        self._finish(h)

    # ——— CFF —————————————————————————————————————————————————————————————————
    def _read_cff(self, c, h):
        if len(c) < 4:
            raise DecodeError("шрифт: таблица CFF обрублена")
        p = c[2]                                       # hdrSize
        _names, p = _read_index(c, p, h)
        tops, p = _read_index(c, p, h)
        _strings, p = _read_index(c, p, h)
        self._gsubrs, p = _read_index(c, p, h)
        self._gbias = _subr_bias(len(self._gsubrs))
        if not tops:
            raise DecodeError("шрифт: пустой Top DICT INDEX")
        top = _parse_dict(tops[0], h)
        if _int_operand(top, 1206) not in (None, 2):
            raise UnsupportedError("шрифт: CharstringType ≠ 2")
        cs_off = _int_operand(top, 17)
        if cs_off is None:
            raise DecodeError("шрифт: нет смещения CharStrings")
        self._charstrings, _ = _read_index(c, cs_off, h)
        if 1230 in top:                                 # ROS → CID-шрифт (Noto)
            self._read_fdarray(c, top, h)
            self._read_fdselect(c, top, len(self._charstrings), h)
        else:
            lsubrs, blues = self._read_private(c, top.get(18), h)
            self._fd_local = (lsubrs,)
            self._fd_bias = (_subr_bias(len(lsubrs)),)
            self._fd_blues = (blues,)
            self._fdselect = None

    @staticmethod
    def _read_private(c, operand, h):
        """[размер, смещение] Private DICT → (локальные субрутины, зоны выравнивания)."""
        if not operand or len(operand) < 2:
            return [], ()
        size, off = operand[0], operand[1]
        if not isinstance(size, int) or not isinstance(off, int) or size < 0 or off < 0 \
                or off + size > len(c):
            raise DecodeError("шрифт: Private DICT за концом данных")
        pdict = _parse_dict(c[off:off + size], h)
        lsubrs = []
        so = _int_operand(pdict, 19)                    # Subrs — смещение от начала Private
        if so is not None:
            lsubrs, _ = _read_index(c, off + so, h)
        return lsubrs, _decode_blues(pdict.get(6), pdict.get(7))

    def _read_fdarray(self, c, top, h):
        fdao = _int_operand(top, 1236)
        if fdao is None:
            raise DecodeError("шрифт: CID без FDArray")
        fddicts, _ = _read_index(c, fdao, h)
        local, bias, blues = [], [], []
        for fdb in fddicts:
            h.stress()
            ls, bl = self._read_private(c, _parse_dict(fdb, h).get(18), h)
            local.append(ls)
            bias.append(_subr_bias(len(ls)))
            blues.append(bl)
        if not local:
            raise DecodeError("шрифт: пустой FDArray")
        self._fd_local = tuple(local)
        self._fd_bias = tuple(bias)
        self._fd_blues = tuple(blues)

    def _read_fdselect(self, c, top, nglyphs, h):
        o = _int_operand(top, 1237)
        if o is None:
            raise DecodeError("шрифт: CID без FDSelect")
        fmt = _u8(c, o)
        h.stress()
        h.stress_amount(nglyphs / 64.0)
        h.charge(nglyphs * 8)
        sel = bytearray(nglyphs)
        if fmt == 0:
            if o + 1 + nglyphs > len(c):
                raise DecodeError("шрифт: FDSelect 0 за концом данных")
            sel[:] = c[o + 1:o + 1 + nglyphs]
        elif fmt == 3:
            nr = _u16(c, o + 1)
            base = o + 3
            if base + nr * 3 + 2 > len(c):
                raise DecodeError("шрифт: FDSelect 3 за концом данных")
            h.stress_amount(nr / 16.0)
            prev = -1
            for r in range(nr):
                first = _u16(c, base + r * 3)
                fd = c[base + r * 3 + 2]
                nxt = _u16(c, base + (r + 1) * 3)
                # спецификация: диапазоны с 0 и строго по возрастанию — суммарный охват ≤ числа
                # глифов (оплачен выше); пересекающиеся крутили бы миллиарды шагов даром
                if (r == 0 and first != 0) or first <= prev or nxt <= first:
                    raise DecodeError("шрифт: диапазоны FDSelect не по возрастанию")
                prev = first
                for g in range(first, min(nxt, nglyphs)):
                    sel[g] = fd
        else:
            raise UnsupportedError("шрифт: FDSelect формата %d" % fmt)
        if max(sel, default=0) >= len(self._fd_local):
            raise DecodeError("шрифт: FDSelect ссылается за FDArray")
        self._fdselect = bytes(sel)

    # ——— контуры ———————————————————————————————————————————————————————————
    def _fd_of(self, gid):
        if self._fdselect is None or not (0 <= gid < len(self._fdselect)):
            return 0
        return self._fdselect[gid]

    def blue_zones(self, gid):
        """Зоны выравнивания глифа [(lo, hi, ref, is_bottom)] — для привязки растра к сетке."""
        return self._fd_blues[self._fd_of(gid)]

    @font_backstop
    def glyph_path(self, gid, h=None):
        """Путь глифа (единицы шрифта, Y вверх). Нет глифа — пустой путь."""
        h = _builder_h(h)
        h.stress()
        if gid < 0 or gid >= len(self._charstrings):
            return []
        fd = self._fd_of(gid)
        return self._interpret(self._charstrings[gid], self._fd_local[fd], self._fd_bias[fd], h)

    def _run_program(self, code, h):
        """Исполнить сырую программу глифа (для гейтов закалки интерпретатора)."""
        return self._interpret(bytes(code), self._fd_local[0], self._fd_bias[0], h)

    # ——— интерпретатор Type2 charstring ——————————————————————————————————————
    def _interpret(self, code, lsubrs, lbias, h):
        """Программа глифа → путь. Плата: программа — пол + объём байт (§24: атом — дёшево, упорство —
        на вызове); вызов субрутины — `descend` (экспонента глубины, §15: кольцо субрутин гибнет само)."""
        gsubrs = self._gsubrs
        gbias = self._gbias
        path = []
        st = []                                        # стек операндов
        pos = [0.0, 0.0]                               # текущая точка
        state = [0, False, False]                      # число стемов, ширина снята, контур открыт

        def need(k, what):
            if len(st) < k:
                raise DecodeError("charstring: %s — на стеке %d операндов из %d" % (what, len(st), k))

        def moveto(dx, dy):
            if state[2]:
                path.append(("Z",))
            pos[0] += dx; pos[1] += dy
            path.append(("M", pos[0], pos[1]))
            state[2] = True

        def lineto(dx, dy):
            pos[0] += dx; pos[1] += dy
            path.append(("L", pos[0], pos[1]))

        def curveto(dx1, dy1, dx2, dy2, dx3, dy3):
            x1 = pos[0] + dx1; y1 = pos[1] + dy1
            x2 = x1 + dx2; y2 = y1 + dy2
            x3 = x2 + dx3; y3 = y2 + dy3
            pos[0] = x3; pos[1] = y3
            path.append(("C", x1, y1, x2, y2, x3, y3))

        ops = [0]                                       # исполненные операции глифа (с субрутинами)

        def run(code):
            h.stress()
            h.stress_amount(len(code) / 16.0)
            h.charge(len(code) * _PATH_BYTES_PER_CODE_BYTE)
            i = 0
            n = len(code)
            while i < n:
                ops[0] += 1
                if not ops[0] % _CS_OPS_BATCH:          # §15/§22: страх операций глифа пачками —
                    h.stress()                          # глиф, крутящийся через субрутины, гибнет
                    h.strangeness(ops[0], _P_CS_OPS)    # за доли секунды; сумма за задачу — шрифт,
                    h.fear_total("charstring ops", _CS_OPS_BATCH, _P_TASK_OPS)   # где каждый ниже
                b0 = code[i]; i += 1
                if b0 >= 32 or b0 == 28:               # операнд
                    if b0 == 28:
                        st.append(_i16(code, i)); i += 2
                    elif b0 < 247:
                        st.append(b0 - 139)
                    elif b0 < 251:
                        st.append((b0 - 247) * 256 + _u8(code, i) + 108); i += 1
                    elif b0 < 255:
                        st.append(-(b0 - 251) * 256 - _u8(code, i) - 108); i += 1
                    else:                              # 255: 16.16
                        st.append(_rd(">i", 4, code, i) / 65536.0); i += 4
                    if len(st) > 48:                   # сверх спецификации: стек — тоже память
                        h.strangeness(len(st), _P_CS_STACK)
                    continue
                if b0 in (1, 3, 18, 23, 19, 20):       # стемы; hintmask/cntrmask
                    if not state[1] and len(st) % 2 == 1:
                        del st[0]
                    state[1] = True
                    state[0] += len(st) // 2
                    st.clear()
                    if b0 in (19, 20):
                        i += (state[0] + 7) // 8       # байты маски
                elif b0 == 21:                         # rmoveto
                    if not state[1] and len(st) > 2:
                        del st[0]
                    state[1] = True
                    need(2, "rmoveto")
                    moveto(st[0], st[1]); st.clear()
                elif b0 == 22 or b0 == 4:              # hmoveto / vmoveto
                    if not state[1] and len(st) > 1:
                        del st[0]
                    state[1] = True
                    need(1, "h/vmoveto")
                    if b0 == 22:
                        moveto(st[0], 0.0)
                    else:
                        moveto(0.0, st[0])
                    st.clear()
                elif b0 == 5:                          # rlineto
                    j = 0
                    while j + 1 < len(st):
                        lineto(st[j], st[j + 1]); j += 2
                    st.clear()
                elif b0 == 6 or b0 == 7:               # hlineto / vlineto (чередуясь)
                    horiz = (b0 == 6)
                    for v in st:
                        if horiz:
                            lineto(v, 0.0)
                        else:
                            lineto(0.0, v)
                        horiz = not horiz
                    st.clear()
                elif b0 == 8:                          # rrcurveto
                    j = 0
                    while j + 5 < len(st):
                        curveto(*st[j:j + 6]); j += 6
                    st.clear()
                elif b0 == 24:                         # rcurveline
                    need(8, "rcurveline")
                    j = 0
                    while j + 5 < len(st) - 2:
                        curveto(*st[j:j + 6]); j += 6
                    lineto(st[j], st[j + 1]); st.clear()
                elif b0 == 25:                         # rlinecurve
                    need(8, "rlinecurve")
                    j = 0
                    while j + 1 < len(st) - 6:
                        lineto(st[j], st[j + 1]); j += 2
                    curveto(*st[j:j + 6]); st.clear()
                elif b0 == 26:                         # vvcurveto
                    j = 0
                    dx1 = 0.0
                    if len(st) % 4 == 1:
                        dx1 = st[0]; j = 1
                    while j + 3 < len(st):
                        curveto(dx1, st[j], st[j + 1], st[j + 2], 0.0, st[j + 3])
                        dx1 = 0.0; j += 4
                    st.clear()
                elif b0 == 27:                         # hhcurveto
                    j = 0
                    dy1 = 0.0
                    if len(st) % 4 == 1:
                        dy1 = st[0]; j = 1
                    while j + 3 < len(st):
                        curveto(st[j], dy1, st[j + 1], st[j + 2], st[j + 3], 0.0)
                        dy1 = 0.0; j += 4
                    st.clear()
                elif b0 == 30 or b0 == 31:             # vhcurveto / hvcurveto
                    horiz = (b0 == 31)
                    j = 0
                    nn = len(st)
                    while j + 3 < nn:
                        df = st[j + 4] if (nn - j) == 5 else 0.0
                        if horiz:
                            curveto(st[j], 0.0, st[j + 1], st[j + 2], df, st[j + 3])
                        else:
                            curveto(0.0, st[j], st[j + 1], st[j + 2], st[j + 3], df)
                        horiz = not horiz
                        j += 4
                    st.clear()
                elif b0 == 10 or b0 == 29:             # callsubr / callgsubr
                    need(1, "callsubr")
                    subs, bias = (lsubrs, lbias) if b0 == 10 else (gsubrs, gbias)
                    v = st.pop()
                    idx = int(v) + bias
                    if v != int(v) or not (0 <= idx < len(subs)):
                        raise DecodeError("charstring: субрутина %r вне диапазона" % (v,))
                    with h.descend():
                        if run(subs[idx]):
                            return True
                elif b0 == 11:                         # return
                    return False
                elif b0 == 14:                         # endchar
                    if not state[1] and len(st) in (1, 5):
                        del st[0]
                    state[1] = True
                    if state[2]:
                        path.append(("Z",))
                        state[2] = False
                    return True
                elif b0 == 12:                         # двухбайтовые операторы
                    _flex(_u8(code, i), st, curveto, need)
                    i += 1
                    st.clear()
                else:                                  # зарезервированный — НЕ исполняется
                    st.clear()
            return False

        run(code)
        h.fear_total("charstring ops", ops[0] % _CS_OPS_BATCH, _P_TASK_OPS)
        if state[2]:
            path.append(("Z",))
        return path


def open_face(data, h=None, index=0, path=None):
    """Байты SFNT (член `index` коллекции) → начертание, чьи контуры мы рисуем: CFF — `CffFace`,
    TrueType — `TrueTypeFace`; прочее (CFF2, только растры) — UnsupportedError."""
    h = _builder_h(h)
    h.stress()
    reader = _reader(data, h, index)
    if reader.outline_kind == "cff":
        return CffFace(data, h, index, path, reader=reader)
    if reader.outline_kind == "truetype":
        return TrueTypeFace(data, h, index, path, reader=reader)
    raise UnsupportedError("шрифт: нет рисуемых контуров (%s)" % (reader.outline_kind or "нет"))


@font_backstop
def _reader(data, h, index):
    return SfntReader(data, h, index)


def _flex(op, st, curveto, need):
    """Семейство flex (12 34..37): по две кубические кривые. Прочие двухбайтовые — арифметика,
    хранилище, ветвление (`and or not abs add sub div neg eq drop put get ifelse random mul sqrt dup
    exch index roll`) — вместе с подпрограммами дают полноту по Тьюрингу: НЕ ИСПОЛНЯЮТСЯ НИКОГДА
    (АРХ_ШРИФТЫ §3) — вызывающий сбрасывает стек, контур идёт дальше (в OpenType они устарели)."""
    if op == 34:                                       # hflex
        need(7, "hflex")
        curveto(st[0], 0.0, st[1], st[2], st[3], 0.0)
        curveto(st[4], 0.0, st[5], -st[2], st[6], 0.0)
    elif op == 36:                                     # hflex1
        need(9, "hflex1")
        curveto(st[0], st[1], st[2], st[3], st[4], 0.0)
        curveto(st[5], 0.0, st[6], st[7], st[8], -(st[1] + st[3] + st[7]))
    elif op == 35:                                     # flex
        need(13, "flex")
        curveto(st[0], st[1], st[2], st[3], st[4], st[5])
        curveto(st[6], st[7], st[8], st[9], st[10], st[11])
    elif op == 37:                                     # flex1
        need(11, "flex1")
        dx = st[0] + st[2] + st[4] + st[6] + st[8]
        dy = st[1] + st[3] + st[5] + st[7] + st[9]
        curveto(st[0], st[1], st[2], st[3], st[4], st[5])
        if abs(dx) > abs(dy):
            curveto(st[6], st[7], st[8], st[9], st[10], -dy)
        else:
            curveto(st[6], st[7], st[8], st[9], -dx, st[10])
    # прочие — не исполняются (см. выше)


# ─────────────────────────────────────────────────────────────────────────────
# Библиотека — объект владельца текста
# ─────────────────────────────────────────────────────────────────────────────

#: потолки кэша открытых ВНЕШНИХ начертаний (как microimg): число и байты файлов (CJK — 20–60 МБ);
#: вытеснение — политика кэша, не гейт входа
_XFACE_CAP = 32
_XFACE_BYTES_CAP = 256 * 1024 * 1024
_P_PATH_CHARS = 40_960       # путь от вызывающего: 50–150 знаков, тяжело 4096 (PATH_MAX) → ×10
_P_FONT_INDEX = 200          # номер члена коллекции — как число членов
_OFF = ("0", "off", "false", "no")


def _trusted_font_paths(path, h):
    """Путь файла шрифта из ЧУЖОГО `.m3d` → кандидаты внутри папок шрифтов двери (`font_dirs`):
    голое имя — в каждой папке; путь — если после разрешения двери (`real_path`) он лежит внутри
    одной из них; иначе пусто (не открывать). Сам мир не трогает — только строки и дверь."""
    if not isinstance(path, str) or not path:
        return []
    h.strangeness(len(path), _P_PATH_CHARS)
    dirs = [d for d in (_host.host_call("font_dirs", default=()) or ()) if isinstance(d, str) and d]
    real = lambda p: _host.host_call("real_path", p, default=None) or _host.path_module().normpath(p)   # noqa: E731
    if "/" not in path and "\\" not in path:
        if path in (".", ".."):
            return []
        return [_host.path_module().join(d, path) for d in dirs]
    rp = real(path)
    for d in dirs:
        rd = real(d).rstrip("/\\")
        if rp.startswith(rd + "/") or rp.startswith(rd + "\\"):
            return [rp]
    return []


class FontLibrary:
    """Шрифты владельца текста (АРХ_ШРИФТЫ §2.3): встроенные (`serif` STIX Two Text, `sans` Noto Sans,
    по 4 начертания), явные (`add_file`, `add_bytes` — работают всегда) и установленные в системе
    (по имени семейства, полному или PostScript-имени — если включена ручка `system_fonts`).

    Кэши живут на объекте (не модульный глобал): распакованные встроенные, разобранные начертания
    (внешние — с потолками числа и байтов), индекс системных шрифтов, маски глифов (`image/text.py`,
    свой байтовый потолок). Работа и память разбора платятся существом процесса, который их вызвал.
    Пиклится с ручкой и явными источниками, без кэшей: воркер откроет нужное сам."""
    def persist_args(self):
        """m3d: ручка системных шрифтов и явные источники по порядку (имя, вид, данные, номер)."""
        return {"system_fonts": self._system,
                "sources": [(nm, kind, a, idx) for nm, (kind, a, idx) in self._sources.items()]}

    @classmethod
    def persist_build(cls, args, h, report):
        """Явные источники — публичным API (`add_bytes`/`add_file`, проверка — там); файл, которого
        нет, — в отчёт, библиотека без него. Путь файла из `.m3d` — ДАННЫЕ чужого файла: читается
        только внутри папок шрифтов двери (`_trusted_font_paths`; письмо канона К2), иначе — пропуск
        с отчётом, дверь его не открывает."""
        lib = cls(bool(args.get("system_fonts")))
        for src in args.get("sources") or ():
            if not isinstance(src, tuple) or len(src) != 4 or src[1] not in ("bytes", "file"):
                raise MalformedError("FontLibrary: источник — (имя, bytes|file, данные, номер)")
            nm, kind, a, idx = src
            try:
                if kind == "bytes":
                    got = lib.add_bytes(a, idx, h)
                else:
                    cands = _trusted_font_paths(a, h)
                    if not cands:
                        report.skip("шрифт %r" % (nm,), "путь вне папок шрифтов (из .m3d читаются только они)")
                        continue
                    got = err = None
                    for p in cands:
                        try:
                            got = lib.add_file(p, idx, h)
                            break
                        except (MalformedError, UnsupportedError) as e:
                            err = e
                    if got is None:
                        raise err
            except (MalformedError, UnsupportedError) as e:
                report.skip("шрифт %r" % (nm,), str(e)[:120])
                continue
            if got != nm:
                report.skip("шрифт %r" % (nm,), "после загрузки — имя %r" % (got,))
        return lib

    __slots__ = ("_blobs", "_faces", "_masks", "mask_bytes", "masks_built", "_system", "_index",
                 "_sources", "_xfaces", "_xbytes", "_sysres")

    def __init__(self, system_fonts=None):
        self._blobs = {}
        self._faces = {}
        self._masks = {}            # кэш масок глифов (`image/text.py`): ключ → маска, старые первыми
        self.mask_bytes = 0         # живой объём кэша масок
        self.masks_built = 0        # сколько масок растрировано (гейт: повтор — без растра)
        if system_fonts is None:
            v = _host.host_call("setting", "MICRO3D_SYSTEM_FONTS")
            system_fonts = not (isinstance(v, str) and v.strip().lower() in _OFF)
        self._system = bool(system_fonts)
        self._index = SystemFontIndex()
        self._sources = {}          # имя → ("file", путь, номер) | ("bytes", байты, номер)
        self._xfaces = OrderedDict()   # ключ → внешнее начертание (старые первыми)
        self._xbytes = 0
        self._sysres = {}           # (семейство, вариант) → ключ начертания + FontInfo

    def __reduce__(self):
        return (_restore_library, (self._system, tuple(self._sources.items())))

    @property
    def empty(self):
        """Кэшей нет (встроенные не распакованы, начертаний и масок нет)."""
        return not self._blobs and not self._faces and not self._masks and not self._xfaces

    @property
    def open_faces(self):
        """Сколько внешних начертаний держит кэш (≤ 32)."""
        return len(self._xfaces)

    # ——— ручка ———————————————————————————————————————————————————————————————
    @property
    def system_fonts(self):
        """Включены ли шрифты, установленные в системе (явные файлы работают всегда)."""
        return self._system

    @system_fonts.setter
    def system_fonts(self, on):
        on = bool(on)
        if on != self._system:
            self._system = on
            self._index.forget()
            self._sysres.clear()

    # ——— проверки ————————————————————————————————————————————————————————————
    @staticmethod
    def _check_variant(variant):
        if variant not in VARIANTS:
            raise MalformedError("шрифт: начертание ∈ %s, получено %r" % (list(VARIANTS), variant))

    @staticmethod
    def _check_family(family, h):
        if not isinstance(family, str) or not family.strip():
            raise MalformedError("шрифт: семейство — непустая строка, получено %r" % (family,))
        h.strangeness(len(family), 10_000)
        h.stress_amount(len(family) / 64.0)

    # ——— встроенные ——————————————————————————————————————————————————————————
    def face_bytes(self, family, variant, h=None):
        """Байты встроенного начертания (OTF) — как в бандле."""
        if family not in FAMILIES:
            raise MalformedError("шрифт: встроенные семейства ∈ %s, получено %r" % (list(FAMILIES), family))
        self._check_variant(variant)
        h = _builder_h(h)
        h.stress()
        blobs = self._blobs.get(family)
        if blobs is None:
            blobs = _unpack_family(family, h)
            self._blobs[family] = blobs
        data = blobs.get(variant)
        if data is None:
            raise DecodeError("шрифт %s: в бандле нет начертания %s" % (family, variant))
        return data

    # ——— выбор начертания ————————————————————————————————————————————————————
    def face(self, family="sans", variant="r", h=None):
        """Разобранное начертание: встроенное (`serif`/`sans`), явное (имя из `add_file`/`add_bytes`;
        вариант его не меняет — у файла одно начертание) или системное (ближайшая жирность и наклон;
        чего нет — `info.missing`). Не найдено / ручка выключена — UnsupportedError с причиной."""
        h = _builder_h(h)
        h.stress()
        self._check_variant(variant)
        self._check_family(family, h)
        if family in FAMILIES:
            f = self._faces.get((family, variant))
            if f is None:
                f = CffFace(self.face_bytes(family, variant, h), h, builtin=True)
                self._faces[(family, variant)] = f
            return f
        if family in self._sources:
            return self._source_face(family, h)
        return self._system_face(family, variant, h)

    def find(self, family, variant="r", h=None):
        """Что на самом деле рисует (семейство, вариант) — `FontInfo`, или None (не найдено / выключено)."""
        h = _builder_h(h)
        h.stress()
        self._check_variant(variant)
        self._check_family(family, h)
        if family in FAMILIES or family in self._sources:
            return self.face(family, variant, h).info_with(h)
        if not self._system:
            return None
        return self._index.find(family, "b" in variant, "i" in variant, h)

    def system_faces(self, h=None):
        """Все установленные начертания, которые мы умеем рисовать (по семействам); выключено — ()."""
        h = _builder_h(h)
        h.stress()
        if not self._system:
            return ()
        return tuple(sorted((info for info, _k in self._index.entries(h)),
                            key=lambda i: (i.family.lower(), i.weight, i.italic, i.style, i.path, i.index)))

    def skipped_fonts(self):
        """[(путь, причина)] файлов, которые последняя сборка индекса не смогла прочесть."""
        return self._index.skipped

    # ——— явные источники —————————————————————————————————————————————————————
    def add_file(self, path, index=0, h=None):
        """Явный файл шрифта (.ttf/.otf, член `index` коллекции .ttc/.otc) — через дверь; открывается и
        проверяется сразу (битый — отказ здесь). Работает и при выключенной ручке. → имя для `face`."""
        h = _builder_h(h)
        h.stress()
        if not isinstance(path, str):
            raise MalformedError("add_file: путь — строка")
        h.strangeness(len(path), _P_PATH_CHARS)
        index = self._check_index(index, h)
        face = _load_file(path, index, h)
        return self._register(("file", path, index), face, h)

    def add_bytes(self, data, index=0, h=None):
        """Явные байты файла шрифта (.ttf/.otf/.ttc/.otc). → имя для `face`."""
        h = _builder_h(h)
        h.stress()
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise MalformedError("add_bytes: байты шрифта")
        index = self._check_index(index, h)
        h.stress_amount(len(data) / 4096.0)
        if not isinstance(data, bytes):
            h.charge(len(data))
            data = bytes(data)
        face = open_face(data, h, index)
        return self._register(("bytes", data, index), face, h)

    @staticmethod
    def _check_index(index, h):
        if isinstance(index, bool) or not isinstance(index, int):
            raise MalformedError("шрифт: номер члена коллекции — целое")
        h.bits_cost(index, 16)
        h.strangeness(abs(index), _P_FONT_INDEX)
        if index < 0:
            raise MalformedError("шрифт: номер члена коллекции ≥ 0")
        return index

    def _register(self, src, face, h):
        base = face.info_with(h).family or "шрифт"
        name = base
        k = 2
        while name in FAMILIES or name in self._sources:
            name = "%s #%d" % (base, k)
            k += 1
        self._sources[name] = src
        self._keep(("src", name), face)
        return name

    def _source_face(self, name, h):
        key = ("src", name)
        f = self._xfaces.get(key)
        if f is not None:
            self._xfaces.move_to_end(key)
            return f
        kind, a, index = self._sources[name]
        f = _load_file(a, index, h) if kind == "file" else open_face(a, h, index)
        self._keep(key, f)
        return f

    def _system_face(self, family, variant, h):
        if not self._system:
            raise UnsupportedError("шрифт %r: системные шрифты выключены (FontLibrary.system_fonts); "
                                   "явный файл — add_file" % family)
        res = self._sysres.get((family, variant))
        if res is None:
            info = self._index.find(family, "b" in variant, "i" in variant, h)
            if info is None:
                why = ""
                sk = self._index.skipped
                if sk and sk[0][0] == "<папки шрифтов>":
                    why = " (индекс системных шрифтов не собран: %s)" % sk[0][1]
                raise UnsupportedError("шрифт: семейство %r не установлено%s" % (family, why))
            res = (("file", info.path, info.index), info)
            self._sysres[(family, variant)] = res
        key, info = res
        f = self._xfaces.get(key)
        if f is None:
            f = _load_file(info.path, info.index, h)
            self._keep(key, f)
        else:
            self._xfaces.move_to_end(key)
        f._info = info
        return f

    def _keep(self, key, face):
        self._xfaces[key] = face
        self._xbytes += len(face.sfnt.data)
        while (len(self._xfaces) > _XFACE_CAP or self._xbytes > _XFACE_BYTES_CAP) and len(self._xfaces) > 1:
            _k, old = self._xfaces.popitem(last=False)      # политика кэша, не гейт входа
            self._xbytes -= len(old.sfnt.data)


def _restore_library(system_fonts, sources):
    lib = FontLibrary(system_fonts)
    lib._sources = dict(sources)
    return lib


def _load_file(path, index, h):
    """Файл шрифта через дверь — ЦЕЛИКОМ, ровно на `size` открытого дескриптора, кортизол заранее
    (не mmap: обрезанный во время отображения файл убивает процесс SIGBUS) → начертание."""
    f = _host.open_regular(path)
    with f:
        size = int(f.size)
        if size < 12:
            raise DecodeError("шрифт %r: файл короче заголовка" % (path,))
        h.bits_cost(size, 26)
        h.stress_amount(1 + size / 65536.0)
        h.charge(size)
        try:
            data = f.read_at(0, size)
        except OSError as e:
            raise MalformedError("шрифт %r не читается: %s" % (path, e.strerror or e)) from None
    if len(data) != size:
        raise DecodeError("шрифт %r изменился во время чтения" % (path,))
    return open_face(data, h, index, path)
