# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""image.ttglyf — контуры TrueType (`glyf` + `loca`) → пути библиотеки; `TrueTypeFace`
(АРХ_ШРИФТЫ §2.1, §3). Перенос `_ttglyf.py` microimg (код Дмитрия), по спецификации OpenType
(главы `glyf`, `loca`) и TrueType Reference Manual (Apple).

Простые глифы (контуры точек на кривой/вне её, флаги с повторами, дельта-координаты) и составные
(компоненты по смещению или по совпадению двух точек, масштаб матрицей 2×2 F2Dot14) → кортежи
пути. Кривые TrueType квадратичные; каждая выдаётся ТОЧНО равной кубической.

ХИНТИНГ НЕ ИСПОЛНЯЕТСЯ НИКОГДА. Инструкции глифа (и `fpgm`/`prep`/`cvt `) — полная по Тьюрингу
виртуальная машина; у глифа читается ТОЛЬКО длина инструкций и они пропускаются, таблицы
`fpgm`/`prep`/`cvt ` не читаются вовсе. Контуры — декларативные данные, только их и толкуем.

Вегетативка (файл может быть враждебным; КАНОН §25 / §15 / §16 / §22):
  * простой глиф боится заявленных чисел контуров и точек ДО чтения точек и платит кортизол за
    списки точек до их построения;
  * составной: каждый компонент — общий уровень вложенности (ссылка на себя и кольца гибнут на
    экспоненте глубины — без проверки циклов); страх размера раскрытого — точки и компоненты ВСЕГО
    дерева (бомба ветвления 40×40×40, дерево пустых листьев); суммы за задачу — `fear_total`;
  * работа по точкам — одной пачкой на контур/глиф, не по точке.
"""
import struct

from ..core.errors import DecodeError
from ..core.limits import _builder_h
from .sfnt import SfntFace, SfntReader, font_backstop, _i16, _u16, _u32

#: точки страха (КАНОН §10; типичное / тяжело-честное → ×10 — выведены microimg)
_P_CONTOURS = 2_000          # контуров глифа: 1–10, тяжело 100–200 (сложный иероглиф)
_P_POINTS = 20_000           # точек простого глифа: 10–150, тяжело 1–2 тыс.
_P_COMPONENTS = 300          # компонентов составного: 2–4, тяжело 20–30
_P_TREE_POINTS = 50_000      # точек всего дерева составного: как у глифа, тяжело ~5 тыс.
_P_TREE_COMPONENTS = 2_000   # раскрытых компонентов дерева: 2–10, тяжело ~100–200 (точки одни не
                             # видят дерева ПУСТЫХ листьев: 300³ = 27 млн визитов без единой точки)
_P_TASK_COMPONENTS = 2_000_000   # компонентов за задачу: тяжело ~3000 × 50 → ×10
_P_TASK_POINTS = 10_000_000  # точек за задачу: плотная страница CJK ~3000 глифов × ~300 → ×10;
                             # ловит шрифт, где каждый глиф чуть ниже _P_POINTS
_POINT_SHIFT = 2             # серотонин за точку — 1/4: точка — МАССОВЫЕ данные (§13), зубы — страхи
_PT_BYTES = 192              # кортизол на точку: флаг + координаты + кортеж (x, y, on)
_SEG_BYTES = 256             # кортизол на кортеж пути (в опасную сторону)

# флаги составного
_ARG_WORDS = 0x0001
_ARGS_XY = 0x0002
_HAVE_SCALE = 0x0008
_MORE = 0x0020
_HAVE_XY_SCALE = 0x0040
_HAVE_2X2 = 0x0080
_SCALED_OFFSET = 0x0800
_UNSCALED_OFFSET = 0x1000

# флаги простого
_ON = 0x01
_X_SHORT = 0x02
_Y_SHORT = 0x04
_REPEAT = 0x08
_X_SAME_POS = 0x10
_Y_SAME_POS = 0x20


def _f2dot14(d, o):
    return _i16(d, o) / 16384.0


class TrueTypeFace(SfntFace):
    """Начертание с контурами TrueType (квадратичными)."""

    kind = "truetype"

    @font_backstop
    def __init__(self, data, h=None, index=0, path=None, builtin=False, reader=None):
        h = _builder_h(h)
        h.stress()
        h.bits_cost(len(data), 26)                     # §14: шрифт крупнее 64 МБ — странно
        reader = reader if reader is not None else SfntReader(data, h, index)
        SfntFace.__init__(self, reader, h, path, index, builtin)
        self._lo, self._ll = reader.need("loca")
        self._go, self._gl = reader.need("glyf")
        fmt = reader.index_to_loc_format
        if fmt not in (0, 1):
            raise DecodeError("font: indexToLocFormat %d" % fmt)
        self._long = fmt == 1
        # зона базовой линии для привязки растра (как первая пара BlueValues CFF): глиф, стоящий на
        # базовой линии, перехлёстывает её на ~1.5 % em
        self._zones = ((-int(round(self.upem * 0.015)), 0, 0, True),)
        self._finish(h)

    def _range(self, gid):
        """[начало, конец) глифа `gid` в файле; (0, 0) — пустой глиф."""
        d = self.sfnt.data
        if not 0 <= gid < self.glyph_count:
            return 0, 0
        if self._long:
            p = self._lo + gid * 4
            if p + 8 > self._lo + self._ll:
                return 0, 0                          # loca короче, чем говорит шрифт
            a, b = _u32(d, p), _u32(d, p + 4)
        else:
            p = self._lo + gid * 2
            if p + 4 > self._lo + self._ll:
                return 0, 0
            a, b = _u16(d, p) * 2, _u16(d, p + 2) * 2
        if a == b:
            return 0, 0
        if b < a or b > self._gl:
            raise DecodeError("font: loca record %d out of order or past glyf" % gid)
        return self._go + a, self._go + b

    def _outline(self, gid, h, acc):
        """Контуры `gid` — списки точек (x, y, на_кривой) в единицах шрифта. `acc` = [точки,
        компоненты], раскрытые до сих пор во всём дереве этого глифа."""
        h.stress()
        a, b = self._range(gid)
        if a == b:
            return []
        if b - a < 10:
            raise DecodeError("font: glyph %d is shorter than its header" % gid)
        nc = _i16(self.sfnt.data, a)
        if nc >= 0:
            return self._simple(a, b, nc, h, acc)
        return self._composite(a, b, h, acc)

    def _simple(self, a, b, nc, h, acc):
        d = self.sfnt.data
        h.strangeness(nc, _P_CONTOURS)                 # заявленное — страх первым
        p = a + 10
        if p + 2 * nc + 2 > b:
            raise DecodeError("font: contour ends past the glyph")
        ends = struct.unpack_from(">%dH" % nc, d, p) if nc else ()
        for i in range(1, nc):
            if ends[i] <= ends[i - 1]:
                raise DecodeError("font: contour ends not ascending")
        npts = ends[-1] + 1 if nc else 0
        h.strangeness(npts, _P_POINTS)
        acc[0] += npts
        h.strangeness(acc[0], _P_TREE_POINTS)
        h.fear_total("glyph points", npts, _P_TASK_POINTS)
        h.stress_amount(1 + (npts >> _POINT_SHIFT))     # весь разбор — заранее (§22)
        h.charge(npts * _PT_BYTES)                      # §16: списки точек — до них
        p += 2 * nc
        il = _u16(d, p)
        p += 2 + il                                     # инструкции: ПРОПУСК, никогда не исполняются
        if p > b:
            raise DecodeError("font: instructions past the glyph")
        flags = bytearray(npts)
        i = 0
        while i < npts:
            if p >= b:
                raise DecodeError("font: flags past the glyph")
            f = d[p]
            p += 1
            flags[i] = f
            i += 1
            if f & _REPEAT:
                if p >= b:
                    raise DecodeError("font: flag repeat past the glyph")
                r = d[p]
                p += 1
                if i + r > npts:
                    raise DecodeError("font: flag repeat past the point count")
                flags[i:i + r] = bytes((f,)) * r
                i += r
        xs = [0] * npts
        v = 0
        for i in range(npts):
            f = flags[i]
            if f & _X_SHORT:
                if p >= b:
                    raise DecodeError("font: x coordinates past the glyph")
                dv = d[p]
                p += 1
                v += dv if f & _X_SAME_POS else -dv
            elif not f & _X_SAME_POS:
                if p + 2 > b:
                    raise DecodeError("font: x coordinates past the glyph")
                v += _i16(d, p)
                p += 2
            xs[i] = v
        ys = [0] * npts
        v = 0
        for i in range(npts):
            f = flags[i]
            if f & _Y_SHORT:
                if p >= b:
                    raise DecodeError("font: y coordinates past the glyph")
                dv = d[p]
                p += 1
                v += dv if f & _Y_SAME_POS else -dv
            elif not f & _Y_SAME_POS:
                if p + 2 > b:
                    raise DecodeError("font: y coordinates past the glyph")
                v += _i16(d, p)
                p += 2
            ys[i] = v
        contours = []
        s = 0
        for e in ends:
            contours.append([(xs[k], ys[k], bool(flags[k] & _ON)) for k in range(s, e + 1)])
            s = e + 1
        return contours

    def _composite(self, a, b, h, acc):
        d = self.sfnt.data
        p = a + 10
        out = []
        n = 0
        while True:
            if p + 4 > b:
                raise DecodeError("font: component past the glyph")
            flags = _u16(d, p)
            gi = _u16(d, p + 2)
            p += 4
            n += 1
            h.stress()
            h.strangeness(n, _P_COMPONENTS)
            acc[1] += 1                                 # каждое раскрытие в дереве — и пустых листьев
            h.strangeness(acc[1], _P_TREE_COMPONENTS)
            h.fear_total("glyph components", 1, _P_TASK_COMPONENTS)
            if flags & _ARG_WORDS:
                if p + 4 > b:
                    raise DecodeError("font: component arguments past the glyph")
                if flags & _ARGS_XY:
                    a1, a2 = _i16(d, p), _i16(d, p + 2)
                else:
                    a1, a2 = _u16(d, p), _u16(d, p + 2)
                p += 4
            else:
                if p + 2 > b:
                    raise DecodeError("font: component arguments past the glyph")
                a1, a2 = d[p], d[p + 1]
                if flags & _ARGS_XY:                    # байты со знаком
                    a1 = a1 - 256 if a1 > 127 else a1
                    a2 = a2 - 256 if a2 > 127 else a2
                p += 2
            m00, m01, m10, m11 = 1.0, 0.0, 0.0, 1.0     # x' = m00·x + m10·y ; y' = m01·x + m11·y
            if flags & _HAVE_SCALE:
                if p + 2 > b:
                    raise DecodeError("font: component scale past the glyph")
                m00 = m11 = _f2dot14(d, p)
                p += 2
            elif flags & _HAVE_XY_SCALE:
                if p + 4 > b:
                    raise DecodeError("font: component scale past the glyph")
                m00, m11 = _f2dot14(d, p), _f2dot14(d, p + 2)
                p += 4
            elif flags & _HAVE_2X2:
                if p + 8 > b:
                    raise DecodeError("font: component matrix past the glyph")
                m00, m01 = _f2dot14(d, p), _f2dot14(d, p + 2)
                m10, m11 = _f2dot14(d, p + 4), _f2dot14(d, p + 6)
                p += 8
            with h.descend():                           # §15: общая глубина — до раскрытия ребёнка
                child = self._outline(gi, h, acc)
            cn = 0
            for c in child:                             # §15 усл. 3: страх размера вернувшегося
                cn += len(c)
            h.stress_amount(1 + (cn >> _POINT_SHIFT))
            h.charge(cn * _PT_BYTES)
            if (m00, m01, m10, m11) != (1.0, 0.0, 0.0, 1.0):
                child = [[(m00 * x + m10 * y, m01 * x + m11 * y, on) for (x, y, on) in c] for c in child]
            if flags & _ARGS_XY:
                dx, dy = a1, a2
                if (flags & _SCALED_OFFSET) and not (flags & _UNSCALED_OFFSET):
                    dx, dy = m00 * a1 + m10 * a2, m01 * a1 + m11 * a2
            else:                                       # точка a1 родителя ↔ точка a2 ребёнка
                parent = [pt for c in out for pt in c]
                kid = [pt for c in child for pt in c]
                if not (0 <= a1 < len(parent) and 0 <= a2 < len(kid)):
                    raise DecodeError("font: component anchor point out of range")
                dx = parent[a1][0] - kid[a2][0]
                dy = parent[a1][1] - kid[a2][1]
            if dx or dy:
                child = [[(x + dx, y + dy, on) for (x, y, on) in c] for c in child]
            out.extend(child)
            if not flags & _MORE:
                break
        return out

    @font_backstop
    def glyph_path(self, gid, h=None):
        """Путь глифа (единицы шрифта, Y вверх). Квадратичный отрезок → точная кубическая:
        C1 = P0 + 2/3 (Q − P0), C2 = P2 + 2/3 (Q − P2). Кортизол — на вызывающем (его scope)."""
        h = _builder_h(h)
        h.stress()
        contours = self._outline(gid, h, [0, 0])
        if contours:
            # фантомные точки спецификации: xMin контура — на левом отступе hmtx (почти всегда так)
            a, _ = self._range(gid)
            dx = self.sfnt.lsb(gid) - _i16(self.sfnt.data, a + 2)
            if dx:
                contours = [[(x + dx, y, on) for (x, y, on) in c] for c in contours]
        n = 0
        for c in contours:
            n += len(c)
        h.stress_amount(1 + (n >> _POINT_SHIFT))
        h.charge((n + 2 * len(contours)) * _SEG_BYTES)  # §16: путь — до него
        path = []
        for c in contours:
            _contour_to_path(c, path)
        return path

    def blue_zones(self, gid):
        return self._zones


def _contour_to_path(pts, path):
    n = len(pts)
    if n == 0:
        return
    if pts[0][2]:
        start = (pts[0][0], pts[0][1])
        seq = pts[1:]
    elif pts[-1][2]:
        start = (pts[-1][0], pts[-1][1])
        seq = pts[:-1]
    else:                                               # оба конца вне кривой: подразумеваемая
        start = ((pts[-1][0] + pts[0][0]) / 2.0, (pts[-1][1] + pts[0][1]) / 2.0)   # точка между ними
        seq = pts
    path.append(("M", start[0], start[1]))
    cur = start
    ctrl = None
    for (x, y, on) in seq:
        if on:
            if ctrl is None:
                path.append(("L", x, y))
            else:
                path.append(_quad(cur, ctrl, (x, y)))
                ctrl = None
            cur = (x, y)
        else:
            if ctrl is not None:                        # две вне кривой — подразумеваемая между ними
                mid = ((ctrl[0] + x) / 2.0, (ctrl[1] + y) / 2.0)
                path.append(_quad(cur, ctrl, mid))
                cur = mid
            ctrl = (x, y)
    if ctrl is not None:
        path.append(_quad(cur, ctrl, start))
    path.append(("Z",))


def _quad(p0, q, p2):
    return ("C",
            p0[0] + 2.0 / 3.0 * (q[0] - p0[0]), p0[1] + 2.0 / 3.0 * (q[1] - p0[1]),
            p2[0] + 2.0 / 3.0 * (q[0] - p2[0]), p2[1] + 2.0 / 3.0 * (q[1] - p2[1]),
            p2[0], p2[1])
