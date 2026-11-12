# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""brep.monotone — триангуляция полигона с дырками БЕЗ добавления вершин (де Берг, гл. 3).

Зачем (Fable #17): контракт заливки — «залей произвольный полигон с дырками, не добавив НИ ОДНОЙ
вершины на границу». Методы «клип полуплоскостью + ear clip» его не выполняют в принципе: кусок
полосы у грани с несколькими петлями перестаёт быть простым полигоном (клип дырки, задевающей
линию полосы, даёт вершины-«защипы» и нулевые каналы), и ear clip на таком ломается. Три захода
подряд упирались в это.

Монотонное разбиение выполняет контракт ПО ПОСТРОЕНИЮ: добавляются только ДИАГОНАЛИ между
существующими вершинами. Дырки входят как часть планарного подразбиения — без мостов.

Работаем в координатах (x, y), где сравнение идёт по y (у вызывающего это v), при равных y — по x.
"""
from ..core.limits import armed
import math

# типы вершин классификации (де Берг 3.2)
_START, _END, _SPLIT, _MERGE, _REGULAR = 0, 1, 2, 3, 4


def _выше(a, b):
    """a строго выше b: по y, при равенстве — левее по x."""
    return (a[1] > b[1]) or (a[1] == b[1] and a[0] < b[0])


def _крест(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


class _Вершина:
    __slots__ = ("p", "i", "next", "prev", "vtype")

    def __init__(self, p, i):
        self.p = p
        self.i = i
        self.next = None
        self.prev = None
        self.vtype = _REGULAR


def _собрать(rings):
    """Кольца → двусвязный список вершин. Внешнее CCW, дырки CW (ориентация нормализуется)."""
    вершины = []
    контуры = []
    idx = 0
    for k, ring in enumerate(rings):
        if len(ring) < 3:
            continue
        s = 0.0
        for i in range(len(ring)):
            x1, y1 = ring[i]
            x2, y2 = ring[(i + 1) % len(ring)]
            s += x1 * y2 - x2 * y1
        # внешнее кольцо (k=0) — против часовой, дырки — по часовой
        нужно_ccw = (k == 0)
        точки = list(ring) if ((s > 0) == нужно_ccw) else list(reversed(ring))
        цепь = []
        for p in точки:
            v = _Вершина(p, idx)
            idx += 1
            вершины.append(v)
            цепь.append(v)
        n = len(цепь)
        for i in range(n):
            цепь[i].next = цепь[(i + 1) % n]
            цепь[i].prev = цепь[(i - 1) % n]
        контуры.append(цепь)
    return вершины, контуры


def _классифицировать(вершины):
    for v in вершины:
        пред, след = v.prev, v.next
        cr = _крест(пред.p, v.p, след.p)
        оба_ниже = _выше(v.p, пред.p) and _выше(v.p, след.p)
        оба_выше = _выше(пред.p, v.p) and _выше(след.p, v.p)
        if оба_ниже:
            v.vtype = _START if cr > 0 else _SPLIT
        elif оба_выше:
            v.vtype = _END if cr > 0 else _MERGE
        else:
            v.vtype = _REGULAR


def _x_ребра(v, y):
    """x-координата ребра (v → v.next) на высоте y."""
    x1, y1 = v.p
    x2, y2 = v.next.p
    if abs(y2 - y1) < 1e-30:
        return min(x1, x2)
    return x1 + (x2 - x1) * (y - y1) / (y2 - y1)


def _разбить_на_монотонные(rings):
    """Диагонали, делающие полигон y-монотонным. Возвращает список пар индексов вершин."""
    вершины, контуры = _собрать(rings)
    if not вершины:
        return [], []
    _классифицировать(вершины)
    порядок = sorted(вершины, key=lambda v: (-v.p[1], v.p[0]))
    статус = []          # список рёбер (вершина-начало), отсортирован по x на текущей высоте
    helper = {}
    диагонали = []

    def вставить(v):
        статус.append(v)

    def удалить(v):
        if v in статус:
            статус.remove(v)

    def левее(v):
        """Ребро статуса, ближайшее слева от вершины v."""
        y = v.p[1]
        лучш = None
        лучш_x = None
        for e in статус:
            x = _x_ребра(e, y)
            if x <= v.p[0] + 1e-12 and (лучш_x is None or x > лучш_x):
                лучш, лучш_x = e, x
        return лучш

    for v in порядок:
        t = v.vtype
        if t == _START:
            вставить(v)
            helper[id(v)] = v
        elif t == _END:
            h = helper.get(id(v.prev))
            if h is not None and h.vtype == _MERGE:
                диагонали.append((v, h))
            удалить(v.prev)
        elif t == _SPLIT:
            e = левее(v)
            if e is not None:
                h = helper.get(id(e))
                if h is not None:
                    диагонали.append((v, h))
                helper[id(e)] = v
            вставить(v)
            helper[id(v)] = v
        elif t == _MERGE:
            h = helper.get(id(v.prev))
            if h is not None and h.vtype == _MERGE:
                диагонали.append((v, h))
            удалить(v.prev)
            e = левее(v)
            if e is not None:
                h2 = helper.get(id(e))
                if h2 is not None and h2.vtype == _MERGE:
                    диагонали.append((v, h2))
                helper[id(e)] = v
        else:
            # regular: внутренность справа, если предыдущая вершина выше
            if _выше(v.prev.p, v.p):
                h = helper.get(id(v.prev))
                if h is not None and h.vtype == _MERGE:
                    диагонали.append((v, h))
                удалить(v.prev)
                вставить(v)
                helper[id(v)] = v
            else:
                e = левее(v)
                if e is not None:
                    h = helper.get(id(e))
                    if h is not None and h.vtype == _MERGE:
                        диагонали.append((v, h))
                    helper[id(e)] = v
    return вершины, диагонали


def _куски(вершины, диагонали):
    """Разрезать подразбиение диагоналями на монотонные куски (обход по граням)."""
    # смежность: для каждой вершины список исходящих (по контуру + диагонали в обе стороны)
    исходящие = {}
    for v in вершины:
        исходящие.setdefault(id(v), []).append(v.next)
    for (a, b) in диагонали:
        исходящие.setdefault(id(a), []).append(b)
        исходящие.setdefault(id(b), []).append(a)
    по_ид = {id(v): v for v in вершины}

    # обход: из каждой вершины по каждому исходящему ребру, всегда выбирая самый правый поворот
    посещено = set()
    куски = []
    for v in вершины:
        for w in исходящие.get(id(v), ()):
            if (id(v), id(w)) in посещено:
                continue
            кусок = []
            a, b = v, w
            страховка = 0
            while страховка < 100000:
                страховка += 1
                посещено.add((id(a), id(b)))
                кусок.append(a)
                варианты = [x for x in исходящие.get(id(b), ()) if id(x) != id(a)]
                if not варианты:
                    кусок = []
                    break
                вх = (a.p[0] - b.p[0], a.p[1] - b.p[1])

                def угол(c):
                    d = (c.p[0] - b.p[0], c.p[1] - b.p[1])
                    ang = math.atan2(d[1], d[0]) - math.atan2(вх[1], вх[0])
                    while ang <= 0:
                        ang += 2 * math.pi
                    while ang > 2 * math.pi:
                        ang -= 2 * math.pi
                    return ang

                # САМЫЙ ЛЕВЫЙ поворот: внутренние грани подразбиения обходятся ПРОТИВ
                # часовой, поэтому из входящего направления берём максимальный угол.
                # При min (самый правый) обход даёт внешнюю грань и грани-дырки — площадь
                # триангуляции выходила 48 вместо 12 на квадрате с дыркой.
                c = max(варианты, key=угол)
                a, b = b, c
                if id(a) == id(v) and id(b) == id(w):
                    break
            if len(кусок) >= 3:
                # ВНУТРЕННИЕ куски обходятся ПРОТИВ часовой (площадь > 0). Обход по граням
                # планарного подразбиения даёт также ВНЕШНЮЮ грань и грани-дырки — они идут
                # по часовой и должны быть отброшены, иначе площадь триангуляции суммируется
                # с ними (замер: квадрат с дыркой давал 59 вместо 12).
                s2 = 0.0
                for i in range(len(кусок)):
                    x1, y1 = кусок[i].p
                    x2, y2 = кусок[(i + 1) % len(кусок)].p
                    s2 += x1 * y2 - x2 * y1
                if s2 > 1e-12:
                    куски.append(кусок)
    return куски


def _триангулировать_монотонный(кусок):
    """Триангуляция y-монотонного куска стеком (де Берг 3.3). Вершины — объекты _Вершина."""
    if len(кусок) < 3:
        return []
    сорт = sorted(кусок, key=lambda v: (-v.p[1], v.p[0]))
    верх, низ = сорт[0], сорт[-1]
    n = len(кусок)
    i0 = кусок.index(верх)
    левая = set()
    i = i0
    while кусок[i] is not низ:
        левая.add(id(кусок[i]))
        i = (i + 1) % n
    левая.add(id(низ))
    стек = [сорт[0], сорт[1]]
    tri = []
    for k in range(2, len(сорт) - 1):
        v = сорт[k]
        та_же = (id(v) in левая) == (id(стек[-1]) in левая)
        if not та_же:
            while len(стек) > 1:
                u = стек.pop()
                tri.append((стек[-1], u, v))
            стек = [сорт[k - 1], v]
        else:
            while len(стек) > 1:
                a, b = стек[-1], стек[-2]
                cr = _крест(b.p, a.p, v.p)
                внутрь = cr > 0 if (id(v) in левая) else cr < 0
                if not внутрь:
                    break
                стек.pop()
                tri.append((b, a, v))
            стек.append(v)
    последняя = сорт[-1]
    while len(стек) > 1:
        u = стек.pop()
        tri.append((стек[-1], u, последняя))
    return tri


@armed(size_of=lambda rings, *a, **k: sum(len(r) for r in rings))
def triangulate_with_holes(rings):
    """Полигон с дырками → треугольники [(p, p, p), ...] БЕЗ новых вершин.

    `rings[0]` — внешний контур, остальные — дырки. Точки — кортежи (x, y), сравнение по y.
    Возвращает список троек ТОЧЕК (не индексов).
    """
    вершины, диагонали = _разбить_на_монотонные(rings)
    if not вершины:
        return []
    out = []
    for кусок in _куски(вершины, диагонали):
        for (a, b, c) in _триангулировать_монотонный(кусок):
            cr = _крест(a.p, b.p, c.p)
            if abs(cr) < 1e-18:
                continue
            # ЕДИНАЯ ОРИЕНТАЦИЯ (CCW): стек триангуляции монотонного куска отдаёт тройки в
            # порядке обхода, и для левой/правой цепочек он разный. Потребитель считает объём
            # суммой A·(B×C)/6 — разнобой гасит вклад (замер: цилиндр 2.08 вместо 6.28 при
            # ПРАВИЛЬНЫХ площадях всех граней). Нормализуем здесь, у источника.
            out.append((a.p, b.p, c.p) if cr > 0 else (a.p, c.p, b.p))
    return out
