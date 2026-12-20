# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Monotone subdivision with certified coverage of all oriented boundary loops.

The face chart uses a common dyadic grid. The sweep orders exact ordinates
lexicographically (descending y, ascending x). Only the connectivity is
computed on the grid. The result uses the original boundary point objects.
"""
from ..core.errors import MalformedError
from ..core.limits import armed
from ..mesh.triangulate import _check_cover, _touch


def _grid(rings, h):
    """Binary64 has a bounded exponent range. Clear denominators once."""
    if any(len(r) < 3 for r in rings):
        raise MalformedError("face triangulation: ring has fewer than three vertices")
    coords = {}
    power = 0
    for ring in rings:
        for p in ring:
            try:
                x, y = (float(t).as_integer_ratio() for t in p)
            except (ValueError, OverflowError) as exc:
                raise MalformedError("face triangulation: nonfinite chart coordinate") from exc
            coords[p] = x, y
            power = max(power, x[1].bit_length(), y[1].bit_length())
    grid = {p: tuple(a << (power-b.bit_length()) for a,b in pair) for p,pair in coords.items()}
    original = {q:p for p,q in grid.items()}
    if len(original)!=len(coords):
        raise MalformedError("face triangulation: distinct coordinates collapse in this chart")
    size = max(abs(c).bit_length() for p in original for c in p)
    h.stress_amount(1+len(grid)*(1+(size//256)**2)//8)
    return [[grid[p] for p in ring] for ring in rings], original


def _simple_boundary(vertices, h):
    """Allow common vertices only with disjoint oriented material sectors."""
    edges = []
    fans = {}
    for v in vertices:
        fans.setdefault(v.p, []).append(v)
        a, b, c = v.prev.p, v.p, v.next.p
        if not _крест(a,b,c) and (b[0]-a[0])*(c[0]-b[0]) + (b[1]-a[1])*(c[1]-b[1]) <= 0:
            raise MalformedError("face triangulation: boundary doubles back")
        edges.append((min(a[0],b[0]),max(a[0],b[0]),v))
    for point, visits in fans.items():
        if len(visits)<2:
            continue
        h.stress_amount(1+len(visits)**2)
        # A hole can touch the outline. Its two material sectors have
        # different successors even though they share a chart coordinate.
        rays = [w for v in visits for w in (v.prev,v.next)]
        for i,u in enumerate(rays):
            a,b = u.p[0]-point[0],u.p[1]-point[1]
            for w in rays[:i]:
                if not _крест(point,u.p,w.p) and a*(w.p[0]-point[0])+b*(w.p[1]-point[1])>0:
                    raise MalformedError("face triangulation: overlapping rays at a common vertex")
        for v in visits:
            if _next(v.prev,v,rays) is not v.next:
                raise MalformedError("face triangulation: crossing material sectors")
    active = []
    for start, end, v in sorted(edges, key=lambda row:row[0]):
        h.stress_amount(1+len(active)/16)
        active = [(right,w) for right,w in active if right>=start]
        for _,w in active:
            if w.p in (v.p,v.prev.p) or w.prev.p in (v.p,v.prev.p):
                continue
            if _touch(w.prev.p,w.p,v.prev.p,v.p):
                raise MalformedError("face triangulation: crossing or touching boundary edges")
        active.append((end,v))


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
        s = 0
        for i in range(len(ring)):
            x1, y1 = ring[i]
            x2, y2 = ring[(i + 1) % len(ring)]
            s += x1 * y2 - x2 * y1
        # внешнее кольцо (k=0) — против часовой, дырки — по часовой
        if not s:
            raise MalformedError("face triangulation: ring has zero area")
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


def _разбить_на_монотонные(вершины, budget):
    # The integer shear preserves orientation and is exactly equivalent
    # to the event tie break. No edge is horizontal in this ordering.
    xs = [v.p[0] for v in вершины]
    step = max(xs)-min(xs)+1
    height = [v.p[1]*step-v.p[0] for v in вершины]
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
        budget.stress_amount(1+len(статус)/16)
        y = height[v.i]
        best = None
        for e in статус:
            a, b = height[e.i], height[e.next.i]
            den = a-b
            num = (y-b)*e.p[0]+(a-y)*e.next.p[0]
            if num < v.p[0]*den and (best is None or num*best_d > best_n*den):
                best, best_n, best_d = e, num, den
        if best is None:
            raise MalformedError("face triangulation: no containing sweep interval")
        return best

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
    return диагонали


def _next(a, b, outgoing):
    """Clockwise predecessor of b→a. atan2 can equate distinct near-parallel rays."""
    best = None
    for c in outgoing:
        if c is a:
            continue
        side = _крест(b.p,a.p,c.p)
        half = (side < 0)-(side > 0)
        if best is None or half > group or (half == group and _крест(b.p,best.p,c.p)>0):
            best, group = c, half
    if best is None:
        raise MalformedError("face triangulation: open boundary walk")
    return best


def _куски(вершины, диагонали, h):
    # Every boundary half-edge and both sides of each diagonal belong to
    # exactly one positive cycle. Never accept a partially visited walk.
    out = {v:[v.next] for v in вершины}
    for a,b in диагонали:
        out[a].append(b)
        out[b].append(a)
    unused = {(a,b) for a,row in out.items() for b in row}
    if len(unused) != len(вершины)+2*len(диагонали):
        raise MalformedError("face triangulation: duplicate subdivision edge")
    for v in вершины:
        for w in out[v]:
            if (v,w) not in unused:
                continue
            piece = []
            a,b = v,w
            while True:
                if (a,b) not in unused:
                    raise MalformedError("face triangulation: inconsistent subdivision cycle")
                unused.remove((a,b))
                piece.append(a)
                h.stress_amount(1+len(out[b])/16)
                a,b = b,_next(a,b,out[b])
                if a is v and b is w:
                    break
            if len(piece)<3 or len(set(piece))!=len(piece):
                raise MalformedError("face triangulation: nonsimple subdivision cycle")
            yield piece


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


def _improve(points, triangles, h):
    """Swap internal diagonals of slivers only within a strictly convex pair.

    Require a strict improvement of the smaller doubled area. No point
    moves and no constrained edge is replaced. A tie keeps the old split.
    """
    while True:
        bad = []
        h.stress_amount(1+len(triangles))
        for i,(a,b,c) in enumerate(triangles):
            p,q,r = points[a],points[b],points[c]
            area = _крест(p,q,r)
            span = max(abs(u[k]-v[k]) for u,v in ((p,q),(q,r),(r,p)) for k in (0,1))
            if area << 23 <= span*span:
                bad.append(i)
        if not bad:
            return
        edges = {(a,b):(i,c) for i,t in enumerate(triangles)
                 for a,b,c in (t,t[1:]+t[:1],t[2:]+t[:2])}
        done = set()
        for i in bad:
            if i in done:
                continue
            t = triangles[i]
            for a,b,c in (t,t[1:]+t[:1],t[2:]+t[:2]):
                if (b,a) not in edges:
                    continue
                j,d = edges[b,a]
                if j in done:
                    continue
                p,q,r,s = (points[k] for k in (a,b,c,d))
                if min(_крест(r,s,q),_крест(s,r,p)) > min(_крест(p,q,r),_крест(q,p,s)):
                    triangles[i], triangles[j] = (c,d,b),(d,c,a)
                    done.update((i,j))
                    break
        if not done:
            return


@armed(size_of=lambda rings, *a, **k: sum(len(r) for r in rings), bytes_per=96, pass_h=True)
def triangulate_with_holes(rings, *, h):
    """Return original chart triples, preserving every outer and inner segment."""
    if not rings:
        return []
    with h.scope():
        n = sum(map(len,rings))
        h.stress_amount(1+n*n/128)
        h.charge(4096+4096*n)
        grid, original = _grid(rings,h)
        vertices, loops = _собрать(grid)
        _simple_boundary(vertices,h)
        diagonals = _разбить_на_монотонные(vertices,h)
        points = [v.p for v in vertices]
        indices = []
        for piece in _куски(vertices,diagonals,h):
            for a,b,c in _триангулировать_монотонный(piece):
                if _крест(a.p,b.p,c.p)<0:
                    b,c = c,b
                indices.append((a.i,b.i,c.i))
        _improve(points,indices,h)
        rings = [[v.i for v in loop] for loop in loops]
        _check_cover(h,points,[i for t in indices for i in t],rings=rings)
        return [tuple(original[points[i]] for i in tri) for tri in indices]
