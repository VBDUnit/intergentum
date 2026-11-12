# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""io.dxf — DXF 2D (АРХ_IO §6): импорт LINE, ARC, CIRCLE, LWPOLYLINE и POLYLINE (с bulge),
ELLIPSE — точно кубическими Безье (дуга ≤ 90° — одна кривая), SPLINE — ломаной из точек кривой
(де Бур, рациональные веса) с гладкими вершинами; экспорт сплайнов и форм — POLYLINE (R12: читают
все). Текстовый DXF (пары «код группы / значение»); двоичный — отказ.

Плоскость: чертёж DXF лежит в XY; у нас контуры форм — в XZ (Y вверх, вид сверху): (x, y) →
(x, 0, −y). Единицы — `$INSUNITS` → `Scene.unit` новой сцены. Блоки и вставки (INSERT), штриховки,
размеры, текст — пропуск с отчётом."""
import math

from ..core.errors import MalformedError, UnsupportedError
from .common import Format, ImportResult, Report, as_bytes, file_frame, register, unchecked_groups
from ..scene.entity import Empty, _proc_fn
from ..scene.scene import Scene
from ..scene.spline import Shape, Spline, SplineVertex

_UNITS = {1: 0.0254, 2: 0.3048, 4: 0.001, 5: 0.01, 6: 1.0, 7: 1000.0, 13: 1e-6, 14: 0.1}
_P_PAIRS = 50_000_000          # пар в файле: тяжело 5·10⁶ → ×10
_P_SPLINE = 100_000            # контрольных точек сплайна: тяжело 10⁴ → ×10
_SPLINE_STEPS = 16             # точек ломаной на пролёт сплайна


def _pairs(text, h):
    lines = text.splitlines()
    if len(lines) % 2:
        lines = lines[:-1]
    n = len(lines) // 2
    h.strangeness(n, _P_PAIRS)
    h.stress_amount(n / 512.0)
    out = []
    for i in range(n):
        c = lines[2 * i].strip()
        try:
            code = int(c)
        except ValueError:
            raise MalformedError("DXF: group code %r at line %d" % (c[:20], 2 * i + 1)) from None
        out.append((code, lines[2 * i + 1].strip()))
    return out


def _f(v, what):
    try:
        x = float(v)
    except ValueError:
        raise MalformedError("DXF: %s — not a number (%r)" % (what, v[:30])) from None
    if not math.isfinite(x):
        raise MalformedError("DXF: %s — not finite" % what)
    return x


def _i(v, what):
    try:
        return int(v or 0)
    except ValueError:
        raise MalformedError("DXF: %s — not an integer (%r)" % (what, v[:30])) from None


def _p3(x, y):
    return (x, 0.0, -y)


def _arc_verts(cx, cy, r, a0, a1, ccw=True):
    """Дуга окружности → вершины Безье (дуга ≤ 90° — одна кривая): [(точка, вход, выход)]."""
    if not ccw:
        a0, a1 = a1, a0
    sweep = a1 - a0
    n = max(1, int(math.ceil(abs(sweep) / (math.pi / 2) - 1e-9)))
    d = sweep / n
    k = 4.0 / 3.0 * math.tan(d / 4.0) * r
    pts = []
    for i in range(n + 1):
        a = a0 + d * i
        p = (cx + r * math.cos(a), cy + r * math.sin(a))
        t = (-math.sin(a) * k, math.cos(a) * k)              # касательная × длина ручки
        pts.append((p, (-t[0], -t[1]), t))
    if not ccw:
        pts = [(p, o, i) for (p, i, o) in reversed(pts)]
    return pts


def _verts(seq, closed):
    """[(точка2D, вход, выход)] → SplineVertex (Y чертежа → −Z)."""
    out = []
    for p, ih, oh in seq:
        out.append(SplineVertex(_p3(*p), "bezier_corner" if (ih or oh) else "corner",
                                _p3(*ih) if ih else None, _p3(*oh) if oh else None))
    return out


def _merge(seq):
    """Склеить совпадающие соседние точки (ручки: вход — от первой, выход — от второй)."""
    out = []
    for p, ih, oh in seq:
        if out and abs(out[-1][0][0] - p[0]) < 1e-12 and abs(out[-1][0][1] - p[1]) < 1e-12:
            out[-1] = (out[-1][0], out[-1][1], oh)
        else:
            out.append((p, ih, oh))
    return out


def _bulge_seq(pts, bulges, closed):
    """Ломаная с bulge → [(точка, вход, выход)]: дуга между i и i+1 при bulge ≠ 0 (tan(θ/4))."""
    n = len(pts)
    seq = []
    segs = n if closed else n - 1
    for i in range(segs):
        p0, p1 = pts[i], pts[(i + 1) % n]
        b = bulges[i]
        if abs(b) < 1e-12:
            seq.append((p0, None, None))
            seq.append((p1, None, None))
            continue
        th = 4.0 * math.atan(b)
        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        c = math.hypot(dx, dy)
        if c < 1e-15:
            continue
        r = c / (2.0 * math.sin(abs(th) / 2.0))
        mx, my = (p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2
        hgt = r * math.cos(th / 2.0)                          # от хорды к центру
        nx, ny = -dy / c, dx / c
        sgn = 1.0 if th > 0 else -1.0
        cx, cy = mx + nx * hgt * sgn, my + ny * hgt * sgn
        a0 = math.atan2(p0[1] - cy, p0[0] - cx)
        seq += _arc_verts(cx, cy, r, a0, a0 + th, True)
    if not closed and n == 1:
        seq.append((pts[0], None, None))
    seq = _merge(seq)
    if closed and len(seq) > 1 and abs(seq[0][0][0] - seq[-1][0][0]) < 1e-12 and abs(seq[0][0][1] - seq[-1][0][1]) < 1e-12:
        seq[0] = (seq[0][0], seq[-1][1], seq[0][2])
        seq.pop()
    return seq


def _deboor(k, knots, ctrl, w, t):
    n = len(ctrl) - 1
    s = k
    while s < n and t >= knots[s + 1]:
        s += 1
    d = [(ctrl[j][0] * w[j], ctrl[j][1] * w[j], w[j]) for j in range(s - k, s + 1)]
    for r in range(1, k + 1):
        for j in range(k, r - 1, -1):
            i = j + s - k
            den = knots[i + k + 1 - r] - knots[i]
            a = 0.0 if den == 0 else (t - knots[i]) / den
            d[j] = tuple((1 - a) * d[j - 1][c] + a * d[j][c] for c in range(3))
    x, y, ww = d[k]
    if ww == 0:
        raise MalformedError("DXF SPLINE: zero weight")
    return x / ww, y / ww


def _entity(kind, g, h, rep):
    """Сущность DXF (список пар) → (последовательность вершин, замкнута) или None."""
    get = {}
    for c, v in g:
        get.setdefault(c, v)
    if kind == "LINE":
        p0 = (_f(get.get(10, "0"), "LINE x"), _f(get.get(20, "0"), "LINE y"))
        p1 = (_f(get.get(11, "0"), "LINE x2"), _f(get.get(21, "0"), "LINE y2"))
        return [(p0, None, None), (p1, None, None)], False
    if kind in ("CIRCLE", "ARC"):
        cx, cy, r = _f(get.get(10, "0"), "center x"), _f(get.get(20, "0"), "center y"), _f(get.get(40, "0"), "radius")
        if not r > 0:
            raise MalformedError("DXF %s: radius ≤ 0" % kind)
        if kind == "CIRCLE":
            seq = _arc_verts(cx, cy, r, 0.0, 2 * math.pi)
            seq[0] = (seq[0][0], seq[-1][1], seq[0][2])
            return seq[:-1], True
        a0 = math.radians(_f(get.get(50, "0"), "angle"))
        a1 = math.radians(_f(get.get(51, "360"), "angle"))
        while a1 <= a0:
            a1 += 2 * math.pi
        return _arc_verts(cx, cy, r, a0, a1), False
    if kind == "ELLIPSE":
        cx, cy = _f(get.get(10, "0"), "center x"), _f(get.get(20, "0"), "center y")
        mx, my = _f(get.get(11, "1"), "x axis"), _f(get.get(21, "0"), "y axis")
        ratio = _f(get.get(40, "1"), "axis ratio")
        t0, t1 = _f(get.get(41, "0"), "start"), _f(get.get(42, repr(2 * math.pi)), "end")
        while t1 <= t0:
            t1 += 2 * math.pi
        a = math.hypot(mx, my)
        if not a > 0 or not ratio > 0:
            raise MalformedError("DXF ELLIPSE: axes")
        ux, uy = mx / a, my / a
        unit = _arc_verts(0.0, 0.0, 1.0, t0, t1)
        full = abs(t1 - t0 - 2 * math.pi) < 1e-9

        def tr(p):
            return (cx + ux * a * p[0] - uy * a * ratio * p[1], cy + uy * a * p[0] + ux * a * ratio * p[1])

        def tv(v):
            return (ux * a * v[0] - uy * a * ratio * v[1], uy * a * v[0] + ux * a * ratio * v[1])
        seq = [(tr(p), tv(i), tv(o)) for p, i, o in unit]
        if full:
            seq[0] = (seq[0][0], seq[-1][1], seq[0][2])
            return seq[:-1], True
        return seq, False
    if kind == "LWPOLYLINE":
        pts, bul = [], []
        for c, v in g:
            if c == 10:
                pts.append([_f(v, "x"), 0.0])
                bul.append(0.0)
            elif c == 20 and pts:
                pts[-1][1] = _f(v, "y")
            elif c == 42 and pts:
                bul[-1] = _f(v, "bulge")
        closed = bool(_i(get.get(70, "0"), "flags") & 1)
        if len(pts) < 2:
            raise MalformedError("DXF LWPOLYLINE: fewer than 2 points")
        return _bulge_seq([tuple(p) for p in pts], bul, closed), closed
    if kind == "SPLINE":
        k = _i(get.get(71, "3"), "degree")
        knots = [_f(v, "knot") for c, v in g if c == 40]
        ws = [_f(v, "weight") for c, v in g if c == 41]
        xs = [_f(v, "x") for c, v in g if c == 10]
        ys = [_f(v, "y") for c, v in g if c == 20]
        h.strangeness(len(xs), _P_SPLINE)
        closed = bool(_i(get.get(70, "0"), "flags") & 1)
        if len(xs) != len(ys) or len(xs) < k + 1 or len(knots) != len(xs) + k + 1 or not 1 <= k <= 10:
            fx = [_f(v, "x") for c, v in g if c == 11]
            fy = [_f(v, "y") for c, v in g if c == 21]
            if len(fx) >= 2 and len(fx) == len(fy):
                rep.note("SPLINE by fit points (without knots)")
                return [((x, y), None, None) for x, y in zip(fx, fy)], closed
            raise MalformedError("DXF SPLINE: degree/knots/points do not agree")
        if any(knots[i + 1] < knots[i] for i in range(len(knots) - 1)):
            raise MalformedError("DXF SPLINE: knots decrease")
        w = ws if len(ws) == len(xs) else [1.0] * len(xs)
        ctrl = list(zip(xs, ys))
        t0, t1 = knots[k], knots[len(ctrl)]
        spans = max(1, len(ctrl) - k)
        n = spans * _SPLINE_STEPS
        h.stress_amount(n * k / 64.0)
        pts = [_deboor(k, knots, ctrl, w, t0 + (t1 - t0) * i / n) for i in range(n + 1)]
        if closed and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-9:
            pts = pts[:-1]
        rep.note("SPLINE → smooth polyline (%d points)" % len(pts))
        return [(p, None, None) for p in pts], closed
    return None


def decode_dxf(data, scene=None, name="dxf", limits=None, parent=None, as_shape=False):
    """DXF (байты, текстовый) → `ImportResult`: сущность — узел-сплайн под общим корнем;
    `as_shape=True` — замкнутые контуры одной формой (первый — внешний, прочие — дырки)."""
    data = as_bytes(data, "decode_dxf")
    if data.startswith(b"AutoCAD Binary DXF"):
        raise UnsupportedError("DXF: binary is not supported (save as text)")
    fresh = scene is None
    if fresh:
        scene = Scene(limits)
    with scene._process():
        h = scene.h
        rep = Report()
        file_frame(rep, 'DXF', None, scene.axes)               # осей формат не несёт (АРХ_ОСИ §5)
        h.stress()
        h.stress_amount(len(data) / 4096.0)
        text = data.decode("utf-8", "replace")
        pairs = _pairs(text, h)
        section = None
        ents = []
        cur = None
        hdr_var = None
        poly = None
        for c, v in pairs:
            h.stress()
            if c == 0:
                if cur is not None:
                    ents.append(cur)
                    cur = None
                if v == "SECTION":
                    section = "?"
                    continue
                if v == "ENDSEC":
                    section = None
                    continue
                if v == "EOF":
                    break
                if section == "ENTITIES" or section == "BLOCKS":
                    if section == "BLOCKS":
                        continue
                    if v == "VERTEX" and poly is not None:
                        poly[1].append([])
                        cur = None
                        continue
                    if v == "SEQEND" and poly is not None:
                        ents.append(("POLYLINE", poly))
                        poly = None
                        continue
                    if v == "POLYLINE":
                        poly = ([], [])
                        cur = None
                        continue
                    cur = (v, [])
                continue
            if section == "?" and c == 2:
                section = v
                continue
            if section == "HEADER":
                if c == 9:
                    hdr_var = v
                elif hdr_var == "$INSUNITS" and c == 70:
                    try:
                        u = _UNITS.get(int(v))
                    except ValueError:
                        u = None
                    if u is not None and fresh:
                        scene.unit = u
                    rep.note("units $INSUNITS=%s" % v)
                continue
            if poly is not None:
                (poly[1][-1] if poly[1] else poly[0]).append((c, v))
            elif cur is not None:
                cur[1].append((c, v))
        if cur is not None:
            ents.append(cur)
        top = scene.add(Empty(name), parent, name)
        splines = []
        skipped = {}
        for kind, g in ents:
            if kind == "POLYLINE":
                head, vs = g
                hd = dict((c, v) for c, v in head)
                closed = bool(_i(hd.get(70, "0"), "flags") & 1)
                pts, bul = [], []
                for vg in vs:
                    vd = {}
                    for c, v in vg:
                        vd.setdefault(c, v)
                    pts.append((_f(vd.get(10, "0"), "x"), _f(vd.get(20, "0"), "y")))
                    bul.append(_f(vd.get(42, "0"), "bulge"))
                if len(pts) < 2:
                    raise MalformedError("DXF POLYLINE: fewer than 2 vertices")
                res = (_bulge_seq(pts, bul, closed), closed)
            else:
                res = _entity(kind, g, h, rep)
            if res is None:
                skipped[kind] = skipped.get(kind, 0) + 1
                continue
            seq, closed = res
            if len(seq) < 2:
                rep.skip(kind, "degenerate (fewer than 2 points)")
                continue
            vs = _verts(seq, closed)
            if kind == "SPLINE":                       # точки кривой — гладкие вершины (авторучки)
                vs = [SplineVertex(v.p, "smooth") for v in vs]
            splines.append((kind, Spline(vs, closed=closed)))
        for kind, n in sorted(skipped.items()):
            rep.skip("%s ×%d" % (kind, n), "not part of the 2D DXF import")
        if as_shape:
            cl = [sp for _k, sp in splines if sp.closed]
            if cl:
                _add(scene, Shape(cl), top, name + "_shape")
            for k, sp in splines:
                if not sp.closed:
                    _add(scene, sp, top, k)
        else:
            for i, (k, sp) in enumerate(splines):
                _add(scene, sp, top, "%s_%d" % (k, i))
        rep.note("curves", len(splines))
        unchecked_groups(scene, top)        # группы файла — без FLOATING (детали врозь — замысел)
        return ImportResult(scene, top, rep)


def _add(scene, obj, parent, name):
    return scene.add(obj, parent, name)


@_proc_fn
def encode_dxf(scene, node=None):
    """Сплайны и формы поддерева → DXF R12 (POLYLINE на каждый контур, мировые XZ → XY)."""
    h = scene.h
    code = min(_UNITS, key=lambda c: abs(math.log(_UNITS[c] / scene.unit)))
    out = ["0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1009", "9", "$INSUNITS", "70", str(code),
           "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
    n = 0
    for nd in scene.iter_nodes(node):
        p = nd.payload
        if isinstance(p, Spline):
            sps = [p]
        elif isinstance(p, Shape):
            sps = list(p.splines)
        else:
            continue
        W = nd.world_matrix()
        for sp in sps:
            h.stress()
            pts, _fl = sp.flatten(h)
            out += ["0", "POLYLINE", "8", "0", "66", "1", "70", "1" if sp.closed else "0"]
            for (x, y, z) in pts:
                wx, wy, wz = W.transform_point(x, y, z)
                out += ["0", "VERTEX", "8", "0", "10", repr(wx), "20", repr(-wz), "30", "0.0"]
            out += ["0", "SEQEND"]
            n += 1
    out += ["0", "ENDSEC", "0", "EOF"]
    if n == 0:
        raise UnsupportedError("encode_dxf: the subtree has no splines or shapes")
    return ("\n".join(out) + "\n").encode("ascii")


register(Format("dxf", (".dxf",), decode_dxf, encode_dxf))
