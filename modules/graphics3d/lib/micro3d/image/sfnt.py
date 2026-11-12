# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""image.sfnt — контейнер SFNT (OpenType / TrueType / коллекции) и общий интерфейс начертания
(АРХ_ШРИФТЫ §2.1, §2.4). Перенос `_sfnt.py` microimg (код Дмитрия), по спецификации OpenType
(Microsoft) и TrueType Reference Manual (Apple).

Читает только КОНТЕЙНЕР: каталог таблиц (и член коллекции `.ttc`/`.otc`), `head`, `maxp`,
`hhea`/`hmtx`, `cmap` (4, 12, 13 и символьный), лениво `name` и `OS/2`. Контуры — у наследников
`SfntFace`: CFF — `image/font.CffFace`, TrueType — `image/ttglyf.TrueTypeFace`.

Байты могут прийти от чужого (АРХ_ШРИФТЫ §3, КАНОН §25: верить худшему, что файл о себе заявил):
каждое смещение и длина — проверка ДО среза; каждое заявленное количество — страх за точкой (§10)
до построения того, что им размерено, и кортизол на списки; всё, что проскользнуло как
`IndexError`/`struct.error`/…, на входе разбора становится `DecodeError` (`font_backstop`), а
гибель существа проходит как есть (КАНОН §28).
"""
import functools
import struct
from collections import namedtuple

from ..core.errors import DecodeError, UnsupportedError, AbstractMethodError
from ..core.limits import _builder_h

#: ошибки, которые порченый шрифт может вызвать в нашем разборе; сетка превращает их в DecodeError.
#: Гибели существа среди них нет: она обязана дойти до вызывающего собой (КАНОН §28)
_PARSE_FAULTS = (IndexError, KeyError, struct.error, OverflowError, ZeroDivisionError,
                 UnicodeDecodeError, RecursionError, TypeError, ValueError)


def font_backstop(fn):
    """Сетка входа: сбой разбора порченого шрифта → DecodeError."""
    @functools.wraps(fn)
    def wrapper(*a, **k):
        try:
            return fn(*a, **k)
        except _PARSE_FAULTS as e:
            raise DecodeError("the font is damaged (%s: %s)" % (type(e).__name__, e)) from None
    return wrapper


def _u16(d, o):
    return struct.unpack_from(">H", d, o)[0]


def _i16(d, o):
    return struct.unpack_from(">h", d, o)[0]


def _u32(d, o):
    return struct.unpack_from(">I", d, o)[0]


#: точки страха (КАНОН §10: типичное / тяжело-честное → ×10) для количеств, которые ЗАЯВЛЯЕТ файл
P_COLLECTION = 200          # шрифтов в .ttc: 2–20, тяжело ~20 (семейство CJK)
P_TABLES = 400              # таблиц: 10–25, тяжело ~40
_P_CMAP_RECORDS = 200       # записей cmap: 2–6, тяжело ~20
_P_CMAP12_GROUPS = 100_000  # групп cmap 12/13: 10–100, тяжело ~10 тыс. (CJK)
_P_CMAP4_SEGMENTS = 50_000  # сегментов cmap 4: 50–500, тяжело ~5 тыс.
_P_NAME_RECORDS = 5_000     # записей name: 20–60, тяжело ~500 (много языков)
_P_NAME_CHARS = 100_000     # строка имени: 5–100, тяжело ~10 тыс. (текст лицензии)
_INT_COST = 32              # кортизол на элемент списка (int + слот), в опасную сторону

NAME_IDS = (1, 2, 4, 6, 16, 17)    # семейство, начертание, полное, PostScript, типографские ×2

FontInfo = namedtuple("FontInfo", "family style weight italic path index kind missing")
FontInfo.__doc__ = """Face: family and style as the font names itself (typographic names
first), weight 1..1000, italic, file and collection member index, kind 'truetype' | 'cff' | 'builtin',
`missing` — '' | 'bold' | 'italic' | 'bold+italic': what the family lacked (the nearest was taken)."""


def parse_name_table(d, o, ln, h):
    """Таблица `name` в d[o:o+ln] → {nameID: str} для NAME_IDS: Windows/Unicode UTF-16BE (английский
    США впереди, любой язык следом), Mac Roman — последним. Запись вне таблицы — пропуск (одна
    битая запись не губит шрифт)."""
    if ln < 6:
        raise DecodeError("font: the name table is shorter than its header")
    count = _u16(d, o + 2)
    sto = o + _u16(d, o + 4)
    h.strangeness(count, _P_NAME_RECORDS)             # заявленное — страх до чтения
    h.stress()
    h.stress_amount(count / 16.0)
    if o + 6 + count * 12 > o + ln:
        raise DecodeError("font: name records past the table")
    best = {}
    for i in range(count):
        r = o + 6 + i * 12
        pid, eid, lang, nid, sl, off = struct.unpack_from(">HHHHHH", d, r)
        if nid not in NAME_IDS:
            continue
        if pid in (0, 3) and (pid == 0 or eid in (0, 1, 10)):
            rank = 3 if (pid == 3 and lang == 0x409) else 2
            enc = "utf-16-be"
        elif pid == 1 and eid == 0:
            rank = 1
            enc = "mac_roman"
        else:
            continue
        if nid in best and best[nid][0] >= rank:
            continue
        h.strangeness(sl, _P_NAME_CHARS)
        h.stress_amount(sl / 64.0)
        a = sto + off
        if a + sl > o + ln or a < o:
            continue
        try:
            s = bytes(d[a:a + sl]).decode(enc)
        except UnicodeDecodeError:
            continue
        best[nid] = (rank, s.strip("\x00").strip())
    return {k: v[1] for k, v in best.items()}


def parse_style(os2, mac_style):
    """(жирность 1..1000, наклон) из первых 64 байт `OS/2` (или None) и head.macStyle:
    usWeightClass и fsSelection ITALIC|OBLIQUE главнее, когда есть."""
    weight = 700 if (mac_style & 1) else 400
    italic = bool(mac_style & 2)
    if os2 is not None and len(os2) >= 64:
        w = _u16(os2, 4)
        if 1 <= w <= 1000:
            weight = w
        italic = bool(_u16(os2, 62) & 0x201) or italic
    return weight, italic


class SfntReader:
    """Контейнер ОДНОГО шрифта: одиночный .ttf/.otf или член `index` коллекции .ttc/.otc (смещения
    в коллекции — от начала файла)."""

    def __init__(self, data, h, index=0):
        self.data = data
        h.stress()
        h.stress_amount(len(data) / 4096.0)          # вес разбора — заранее
        self._read_dir(index, h)
        self._read_head()
        self._read_maxp()
        self._read_hmtx(h)
        self._read_cmap(h)
        self._name = None
        if "CFF " in self.tables:
            self.outline_kind = "cff"
        elif "glyf" in self.tables and "loca" in self.tables:
            self.outline_kind = "truetype"
        elif "CFF2" in self.tables:
            self.outline_kind = "cff2"               # узнаётся, не рисуется [Д]
        else:
            self.outline_kind = None

    def need(self, name):
        if name not in self.tables:
            raise DecodeError("font: no table %r" % name)
        o, ln = self.tables[name]
        if o + ln > len(self.data) or o < 0 or ln < 0:
            raise DecodeError("font: table %r past the end of data" % name)
        return o, ln

    def table(self, name):
        """(смещение, длина) присутствующей таблицы в границах, или None."""
        if name not in self.tables:
            return None
        return self.need(name)

    def _read_dir(self, index, h):
        d = self.data
        if len(d) < 12:
            raise DecodeError("font: a stub shorter than the header")
        tag = bytes(d[:4])
        base = 0
        if tag == b"ttcf":
            n = _u32(d, 8)
            h.strangeness(n, P_COLLECTION)
            if 12 + 4 * n > len(d):
                raise DecodeError("font: collection header past the end of data")
            if not 0 <= index < n:
                raise DecodeError("font: member %d is not in a collection of %d" % (index, n))
            self.collection_size = n
            base = _u32(d, 12 + 4 * index)
            if base + 12 > len(d):
                raise DecodeError("font: collection member past the end of data")
            tag = bytes(d[base:base + 4])
        else:
            if index != 0:
                raise DecodeError("font: member %d of a single font" % index)
            self.collection_size = 1
        if tag not in (b"OTTO", b"\x00\x01\x00\x00", b"true"):
            raise UnsupportedError("font: not SFNT (%r)" % tag)
        num = _u16(d, base + 4)
        h.strangeness(num, P_TABLES)
        if base + 12 + num * 16 > len(d):
            raise DecodeError("font: table directory past the end of data")
        h.stress_amount(num / 16.0)
        self.tables = {}
        for i in range(num):
            rec = base + 12 + i * 16
            t = bytes(d[rec:rec + 4]).decode("latin-1")
            self.tables[t] = (_u32(d, rec + 8), _u32(d, rec + 12))

    def _read_head(self):
        o, ln = self.need("head")
        if ln < 54:
            raise DecodeError("font: head table shorter than 54 bytes")
        upm = _u16(self.data, o + 18) or 1000
        if not 16 <= upm <= 16384:                   # диапазон спецификации; иное — мусор
            raise DecodeError("font: unitsPerEm %d outside 16..16384" % upm)
        self.units_per_em = upm
        self.mac_style = _u16(self.data, o + 44)
        self.index_to_loc_format = _i16(self.data, o + 50)

    def _read_maxp(self):
        o, ln = self.need("maxp")
        if ln < 6:
            raise DecodeError("font: maxp table shorter than 6 bytes")
        self.num_glyphs = _u16(self.data, o + 4)

    def _read_hmtx(self, h):
        oh, lh = self.need("hhea")
        if lh < 36:
            raise DecodeError("font: hhea table shorter than 36 bytes")
        self.ascender = _i16(self.data, oh + 4)
        self.descender = _i16(self.data, oh + 6)     # отрицательный
        self.line_gap = _i16(self.data, oh + 8)
        num_hm = _u16(self.data, oh + 34)            # поле 16 бит — не больше 65535
        om, lm = self.need("hmtx")
        if num_hm < 1 or num_hm * 4 > lm:
            raise DecodeError("font: hmtx and hhea disagree")
        h.stress_amount(num_hm / 16.0)
        self._hmtx = om
        self._hmtx_len = lm
        self._nhm = num_hm

    def advance(self, gid):
        """Ширина глифа (единицы шрифта); за последним — ширина последнего (так велит hmtx)."""
        i = gid if 0 <= gid < self._nhm else self._nhm - 1
        return _u16(self.data, self._hmtx + i * 4)

    def lsb(self, gid):
        """Левый отступ из hmtx (единицы шрифта); нет в таблице — 0."""
        n = self._nhm
        p = self._hmtx + gid * 4 + 2 if gid < n else self._hmtx + n * 4 + (gid - n) * 2
        if gid < 0 or p + 2 > self._hmtx + self._hmtx_len:
            return 0
        return _i16(self.data, p)

    def _read_cmap(self, h):
        o, ln = self.need("cmap")
        d = self.data
        if ln < 4:
            raise DecodeError("font: cmap table shorter than its header")
        nt = _u16(d, o + 2)
        h.strangeness(nt, _P_CMAP_RECORDS)
        h.stress_amount(nt / 16.0)
        best = None
        symbol = None
        for i in range(nt):
            rec = o + 4 + i * 8
            if rec + 8 > o + ln:
                break
            pid = _u16(d, rec)
            eid = _u16(d, rec + 2)
            so = o + _u32(d, rec + 4)
            if so + 2 > o + ln:
                continue                             # запись вне таблицы — следующая
            fmt = _u16(d, so)
            if pid == 3 and eid == 0 and fmt == 4:
                symbol = so                          # символьный шрифт (Wingdings и т. п.)
                continue
            if fmt == 12:
                score = 4
            elif fmt == 13 and pid == 0 and eid == 6:
                score = 4                            # «многие к одному» (LastResort)
            elif fmt == 4:
                score = 2
            else:
                continue
            if pid == 3 and eid in (1, 10):
                score += 1
            if best is None or score > best[0]:
                best = (score, so, fmt)
        self.symbol = False
        if best is None and symbol is not None:
            # спецификация: символьный (3,0) кладёт коды в U+F000..U+F0FF; из текста — 0x20..0xFF
            best = (0, symbol, 4)
            self.symbol = True
        if best is None:
            raise UnsupportedError("font: no Unicode cmap of format 4, 12 or 13")
        _, so, fmt = best
        self._cmap_fmt = fmt
        if fmt == 4:
            self._parse_cmap4(so, h)
        else:
            self._parse_cmap12(so, o + ln, h)        # 12 и 13 — одна раскладка

    def _parse_cmap4(self, so, h):
        d = self.data
        if so + 14 > len(d):
            raise DecodeError("font: cmap 4 header past the end of data")
        segx2 = _u16(d, so + 6)
        segc = segx2 // 2
        h.strangeness(segc, _P_CMAP4_SEGMENTS)
        h.stress_amount(segc / 16.0)
        eo = so + 14
        start_o = eo + segx2 + 2
        delta_o = start_o + segx2
        range_o = delta_o + segx2
        if segc < 1 or range_o + segx2 > len(d):
            raise DecodeError("font: cmap 4 past the end of data")
        h.charge(4 * segc * _INT_COST)
        self._ends = list(struct.unpack_from(">%dH" % segc, d, eo))
        self._starts = list(struct.unpack_from(">%dH" % segc, d, start_o))
        self._deltas = list(struct.unpack_from(">%dh" % segc, d, delta_o))
        self._ranges = list(struct.unpack_from(">%dH" % segc, d, range_o))
        self._range_o = range_o

    def _parse_cmap12(self, so, end, h):
        d = self.data
        if so + 16 > end:
            raise DecodeError("font: cmap 12 header past the table")
        ng = _u32(d, so + 12)
        h.strangeness(ng, _P_CMAP12_GROUPS)
        if so + 16 + ng * 12 > len(d):
            raise DecodeError("font: cmap 12 past the end of data")
        h.stress_amount(ng / 16.0)
        h.charge(ng * 4 * _INT_COST)
        self._groups = [struct.unpack_from(">III", d, so + 16 + g * 12) for g in range(ng)]

    def gid(self, cp):
        """Номер глифа символа (код Unicode); 0 (.notdef) — нет в шрифте."""
        if self.symbol and 0x20 <= cp <= 0xFF:
            cp = 0xF000 + cp
        if self._cmap_fmt == 4:
            ends = self._ends
            lo, hi = 0, len(ends) - 1
            while lo < hi:
                mid = (lo + hi) // 2
                if ends[mid] < cp:
                    lo = mid + 1
                else:
                    hi = mid
            s = lo
            if cp < self._starts[s] or cp > ends[s]:
                return 0
            if self._ranges[s] == 0:
                g = (cp + self._deltas[s]) & 0xFFFF
            else:
                gio = self._range_o + s * 2 + self._ranges[s] + (cp - self._starts[s]) * 2
                if gio + 2 > len(self.data):
                    return 0
                g = _u16(self.data, gio)
                g = (g + self._deltas[s]) & 0xFFFF if g else 0
        else:
            groups = self._groups
            lo, hi = 0, len(groups) - 1
            g = 0
            while lo <= hi:
                mid = (lo + hi) // 2
                s, e, gg = groups[mid]
                if cp < s:
                    hi = mid - 1
                elif cp > e:
                    lo = mid + 1
                else:
                    g = gg if self._cmap_fmt == 13 else gg + (cp - s)
                    break
        return g if g < self.num_glyphs else 0      # глиф за шрифтом — не глиф

    def names(self, h):
        """{nameID: str} для поиска шрифта (лениво)."""
        if self._name is None:
            t = self.table("name")
            self._name = {} if t is None else parse_name_table(self.data, t[0], t[1], h)
        return self._name

    def style_info(self, h):
        """(жирность, наклон, семейство, начертание)."""
        h.stress()
        nm = self.names(h)
        t = self.table("OS/2")
        os2 = None if t is None else bytes(self.data[t[0]:t[0] + min(t[1], 64)])
        weight, italic = parse_style(os2, self.mac_style)
        return weight, italic, nm.get(16) or nm.get(1) or "", nm.get(17) or nm.get(2) or ""

    def os2_cap_height(self):
        """sCapHeight из OS/2 v2+ (единицы шрифта) или None."""
        t = self.table("OS/2")
        if t is None or t[1] < 90 or _u16(self.data, t[0]) < 2:
            return None
        return _i16(self.data, t[0] + 88)


class SfntFace:
    """Начертание: метрики, cmap, ширины и (у наследника) контуры. Интерфейс, которым пользуются ВСЕ
    потребители шрифтов (3D-текст, подписи, ASCII — АРХ_ШРИФТЫ §2.4)."""

    kind = None

    def __init__(self, reader, h, path=None, index=0, builtin=False):
        self.sfnt = reader
        self.upem = reader.units_per_em
        self.ascender = reader.ascender
        self.descender = reader.descender
        self.line_gap = reader.line_gap
        self.glyph_count = reader.num_glyphs
        self._info_src = (path, index, builtin)
        self._info = None
        self.cap_height = None

    def _finish(self, h):
        """После контуров наследника: высота прописной — верх «H» (как у встроенных: кегль подписей
        задаётся ею, ТЗ Т4), нет «H» — OS/2 sCapHeight, иначе 0.7 em."""
        top = [op[-1] for op in self.glyph_path(self.gid(ord("H")), h) if op[0] != "Z"]
        if top:
            self.cap_height = max(top)
        else:
            c = self.sfnt.os2_cap_height()
            self.cap_height = c if c and c > 0 else 0.7 * self.upem

    def gid(self, cp):
        return self.sfnt.gid(cp)

    def advance(self, gid):
        return self.sfnt.advance(gid)

    def glyph_path(self, gid, h=None):
        raise AbstractMethodError()

    def blue_zones(self, gid):
        return ()

    def has_outline(self, gid, h=None):
        """Есть ли у глифа контур — по исполненной программе (у Noto контур «Y» — в субрутине)."""
        return bool(self.glyph_path(gid, h))

    def contours(self, gid, h=None):
        """Контуры глифа: список путей `[("M", x, y), ("L", …)|("C", …), …]` без "Z"."""
        out = []
        for op in self.glyph_path(gid, h):
            if op[0] == "M":
                out.append([op])
            elif op[0] != "Z":
                out[-1].append(op)
        return out

    def info_with(self, h):
        """`FontInfo` начертания (имена — лениво, под существом вызывающего)."""
        if self._info is None:
            weight, italic, family, style = self.sfnt.style_info(h)
            path, index, builtin = self._info_src
            self._info = FontInfo(family, style, weight, italic, path, index,
                                  "builtin" if builtin else self.kind, "")
        return self._info

    @property
    def info(self):
        return self.info_with(_builder_h(None))
