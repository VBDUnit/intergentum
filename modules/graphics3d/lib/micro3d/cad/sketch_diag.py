# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""cad.sketch_diag — ОБРАТНАЯ СВЯЗЬ ПРИ РИСОВАНИИ ЭСКИЗА (S6, Fable; ТЗ §11-эскиз).

Агент не таскает мышкой — ему нужны две вещи: СТРУКТУРА («что я нарисовал») и КАРТИНКА («так ли
это выглядит»). Оба — чисто 2D, от сцены не зависят.

  sketch_report(sketch) → dict:
    entities   — по индексу: тип, концы, для дуг центр/радиус/направление (CCW/CW), длина
    joints     — стыки соседних сущностей: угол между касательными (0° = касательно, 90° = угол)
    gaps       — незамкнутые концы: точка, ближайший другой конец, зазор (это то, что мешает
                 замкнуть контур: «здесь 0.3 не хватает»)
    contours   — замкнутые контуры: список индексов, площадь, ориентация, bbox, дырка ли
    intersections — самопересечения между сущностями (точка, пара индексов)
    bbox       — габарит всего
  Проверки — список плагинов CHECKS: каждая (name, fn(report, sketch) → [Diag-словарь]),
  расширяемо без правки ядра.

  sketch_svg(sketch, path=None) → строка SVG: сущности с номерами, замкнутые контуры залиты,
  зазоры красным кружком с подписью, стрелка направления на каждой дуге (частая ошибка агента:
  «дугу в другую сторону провёл — грань вогнутая»), сетка и габарит.
"""
from ..core import host as _host
from ..core.limits import _builder_h
import math

from .sketch2d import Seg2, Arc2, Circle2
from .contours import build_contours
from .planar import bounds,contact
from ..core.errors import UnsupportedError


# ── геометрия сущностей ─────────────────────────────────────────────────────────────────────

def _arc_pts(e, n=32):
    a0, a1 = e.a0, e.a1
    return [(e.c[0] + e.r * math.cos(a0 + (a1 - a0) * i / n),
             e.c[1] + e.r * math.sin(a0 + (a1 - a0) * i / n)) for i in range(n + 1)]


def _pts(e, n=32):
    if isinstance(e, Seg2):
        a, b = e.ends()
        return [a, b]
    if isinstance(e, Arc2):
        return _arc_pts(e, n)
    if isinstance(e, Circle2):
        return [(e.c[0] + e.r * math.cos(2 * math.pi * i / n),
                 e.c[1] + e.r * math.sin(2 * math.pi * i / n)) for i in range(n + 1)]
    return []


def _tangent_at_end(e, which):
    """Единичная касательная в конце сущности (which=0 — начало, 1 — конец), направленная
    ВДОЛЬ обхода от начала к концу."""
    if isinstance(e, Seg2):
        a, b = e.ends()
        d = (b[0] - a[0], b[1] - a[1])
    elif isinstance(e, Arc2):
        ang = e.a0 if which == 0 else e.a1
        s = 1.0 if e.a1 >= e.a0 else -1.0
        d = (-math.sin(ang) * s, math.cos(ang) * s)
    else:
        return None
    L = math.hypot(*d)
    return (d[0] / L, d[1] / L) if L > 1e-15 else None


def _length(e):
    if isinstance(e, Seg2):
        a, b = e.ends()
        return math.hypot(b[0] - a[0], b[1] - a[1])
    if isinstance(e, Arc2):
        return abs(e.a1 - e.a0) * e.r
    if isinstance(e, Circle2):
        return 2 * math.pi * e.r
    return 0.0


def _entity_info(i, e):
    d = {"index": i, "type": type(e).__name__, "length": _length(e),
         "construction": bool(getattr(e, "construction", False))}
    if isinstance(e, (Seg2, Arc2)):
        a, b = e.ends()
        d["start"] = (float(a[0]), float(a[1])); d["end"] = (float(b[0]), float(b[1]))
    if isinstance(e, (Arc2, Circle2)):
        d["center"] = (float(e.c[0]), float(e.c[1])); d["radius"] = float(e.r)
    if isinstance(e, Arc2):
        d["direction"] = "CCW" if e.a1 > e.a0 else "CW"
        d["angle_deg"] = math.degrees(abs(e.a1 - e.a0))
        mid = e.a0 + 0.5 * (e.a1 - e.a0)
        d["bulge_point"] = (e.c[0] + e.r * math.cos(mid), e.c[1] + e.r * math.sin(mid))
    return d


# ── отчёт ───────────────────────────────────────────────────────────────────────────────────

def _endpoints(sketch):
    out = []
    for i, e in enumerate(sketch.entities):
        if isinstance(e, (Seg2, Arc2)) and not getattr(e, "construction", False):
            a, b = e.ends()
            out.append((i, 0, (float(a[0]), float(a[1]))))
            out.append((i, 1, (float(b[0]), float(b[1]))))
    return out


def _gaps(sketch, tol=1e-6):
    """Конец сущности, у которого нет ПАРЫ (другого конца в tol) — зазор. К нему — ближайший
    чужой конец и расстояние: агенту видно, где и на сколько не сошлось."""
    eps = _endpoints(sketch)
    free = []
    for k, (i, w, p) in enumerate(eps):
        matched = any(j != k and i2 != i and math.hypot(p[0] - q[0], p[1] - q[1]) <= tol
                      for j, (i2, w2, q) in enumerate(eps))
        if not matched:
            free.append((i, w, p))
    gaps = []
    for (i, w, p) in free:
        # ближайший — среди ДРУГИХ свободных концов (именно с ним надо сомкнуться)
        best = None
        for (i2, w2, q) in free:
            if i2 == i:
                continue
            d = math.hypot(p[0] - q[0], p[1] - q[1])
            if best is None or d < best[0]:
                best = (d, i2, w2, q)
        gaps.append({"entity": i, "end": "start" if w == 0 else "end", "point": p,
                     "nearest_entity": best[1] if best else None,
                     "nearest_point": best[3] if best else None,
                     "gap": best[0] if best else None})
    return gaps


def _joints(sketch, tol, h):
    """Стыки: пары концов в одной точке — угол между касательными (0 = гладко)."""
    eps = _endpoints(sketch)
    out = []
    for k, (i, w, p) in enumerate(eps):
        for j, (i2, w2, q) in enumerate(eps):
            if j <= k or i2 == i:
                continue
            if math.hypot(p[0] - q[0], p[1] - q[1]) > tol:
                continue
            h.charge(512)
            t1 = _tangent_at_end(sketch.entities[i], w)
            t2 = _tangent_at_end(sketch.entities[i2], w2)
            if t1 is None or t2 is None:
                continue
            # приводим обе касательные к направлению «в стык → из стыка»
            if w == 0:
                t1 = (-t1[0], -t1[1])
            if w2 == 1:
                t2 = (-t2[0], -t2[1])
            dot = max(-1.0, min(1.0, t1[0] * t2[0] + t1[1] * t2[1]))
            ang = math.degrees(math.acos(dot))
            out.append({"entities": (i, i2), "point": p, "turn_deg": ang,
                        "tangent": ang < 0.5 or abs(ang - 180.0) < 0.5})
    return out


def _intersections(sketch, h):
    out = []
    tol = sketch.tol_sketch
    ents = [(i,e) for i,e in enumerate(sketch.entities) if not e.construction]
    for k,(i,e) in enumerate(ents):
        h.stress()
        for j in range(k+1,len(ents)):
            index,other = ents[j]
            shared = []
            if not isinstance(e,Circle2) and not isinstance(other,Circle2):
                shared = [a for a in e.ends() for b in other.ends() if math.dist(a,b)<=tol]
            p = contact(e,other,tol,shared)
            if p is not None:
                h.charge(896)
                out.append({"entities":(i,index),"point":p})
    return out


def _bounds(entities):
    boxes = [bounds(e) for e in entities]
    return (min(b[0] for b in boxes),min(b[1] for b in boxes),
            max(b[2] for b in boxes),max(b[3] for b in boxes))


def _contours(sketch,h):
    try:
        cs = build_contours(sketch,h)
    except UnsupportedError as ex:
        return [], {"code":getattr(ex,"code",None),"message":str(ex)}
    out = []
    indices = {id(e):i for i,e in enumerate(sketch.entities)}
    for region,c in enumerate(cs):
        for ring in (c,*c.holes):
            area = ring.area()
            out.append({"index":len(out),"region":region,"depth":ring.depth,
                        "entities":[indices[id(e)] for e in ring.entities],
                        "area":abs(area),"orientation":"CCW" if area>0 else "CW",
                        "is_hole":ring.is_hole,"holes":len(ring.holes),
                        "material_area":abs(area)-sum(abs(x.area()) for x in ring.holes)
                                        if not ring.is_hole else 0.,
                        "bbox":_bounds(ring.entities)})
    return out,None


CHECKS = []


def check(name):
    def deco(fn):
        CHECKS.append((name, fn)); return fn
    return deco


@check("closure")
def _chk_closure(rep, sketch):
    return [{"level": "error", "code": "SKETCH_OPEN",
             "message": "end of entity #%d (%s) at %s meets nothing; the nearest is #%s at %.3g"
                        % (g["entity"], g["end"], tuple(round(v, 3) for v in g["point"]),
                           g["nearest_entity"], g["gap"] if g["gap"] is not None else float("nan")),
             "hint": "move the end by %.3g to #%s or add a segment" % (g["gap"] or 0, g["nearest_entity"])}
            for g in rep["gaps"]]


@check("self_intersection")
def _chk_xs(rep, sketch):
    return [{"level": "error", "code": "SKETCH_SELF_INTERSECT",
             "message": "entities #%d and #%d intersect at %s" % (x["entities"][0], x["entities"][1],
                                                                    tuple(round(v, 3) for v in x["point"])),
             "hint": "separate nonadjacent curves and leave only their intended joints"}
            for x in rep["intersections"]]


@check("tiny")
def _chk_tiny(rep, sketch):
    return [{"level": "warning", "code": "SKETCH_TINY_ENTITY",
             "message": "entity #%d of length %.3g — probably garbage" % (e["index"], e["length"]),
             "hint": "delete it or merge it with a neighbor"}
            for e in rep["entities"] if 0 < e["length"] < 1e-3]


def sketch_report(sketch, run_checks=True, *, h=None):
    h = _builder_h(h)
    h.stress()
    n = len(sketch.entities)
    h.bits_cost(n,30)
    h.stress_amount(n+n*n/8.)
    h.charge(n*2432)
    ents = [_entity_info(i, e) for i, e in enumerate(sketch.entities)]
    contours, err = _contours(sketch,h)
    pl = getattr(sketch, "plane", None)
    frame = None
    if pl is not None and hasattr(pl, "origin"):
        try:
            yd = pl.ydir()
            frame = {"origin": (pl.origin.x, pl.origin.y, pl.origin.z),
                     "xdir": (pl.xdir.x, pl.xdir.y, pl.xdir.z),
                     "ydir": (yd.x, yd.y, yd.z),
                     "normal": (pl.normal.x, pl.normal.y, pl.normal.z),
                     "hint": "sketch local (u,v) → world: origin + u·xdir + v·ydir; on a body face ydir may point DOWN — check "
                             "before placing points"}
        except Exception:
            frame = None
    rep = {"plane": getattr(pl, "name", None), "frame": frame,
           "entities": ents, "joints": _joints(sketch,sketch.tol_sketch,h), "gaps": _gaps(sketch,sketch.tol_sketch),
           "contours": contours, "contours_error": err,
           "intersections": _intersections(sketch,h)}
    rep["bbox"] = _bounds(sketch.entities) if sketch.entities else None
    rep["diagnostics"] = []
    if run_checks:
        for name, fn in CHECKS:
            for d in fn(rep, sketch) or ():
                d["check"] = name
                rep["diagnostics"].append(d)
        if err and not any(d["code"]==err["code"] for d in rep["diagnostics"]):
            rep["diagnostics"].append(dict(err,level="error",check="contours"))
    rep["ok"] = err is None and not any(d["level"] == "error" for d in rep["diagnostics"])
    return rep


# ── SVG ─────────────────────────────────────────────────────────────────────────────────────

def sketch_svg(sketch, path=None, size=600, margin=40, report=None, *, h=None):
    meter = _builder_h(h)
    meter.stress()
    meter.stress_amount(len(sketch.entities))
    meter.charge(6144*len(sketch.entities))
    rep = report or sketch_report(sketch,h=meter)
    bb = rep["bbox"] or (0, 0, 1, 1)
    w = max(bb[2] - bb[0], 1e-9); h = max(bb[3] - bb[1], 1e-9)
    sc = (size - 2 * margin) / max(w, h)
    W = int(w * sc + 2 * margin); H = int(h * sc + 2 * margin)

    def X(p):
        return (margin + (p[0] - bb[0]) * sc, H - margin - (p[1] - bb[1]) * sc)

    def poly(pts, **kw):
        d = " ".join("%.2f,%.2f" % X(p) for p in pts)
        attrs = " ".join('%s="%s"' % (k.replace("_", "-"), v) for k, v in kw.items())
        return '<polyline points="%s" %s/>' % (d, attrs)

    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">' % (W, H, W, H),
           '<rect width="100%" height="100%" fill="#fbfbf8"/>']
    # сетка по осям через 0
    o = X((0.0, 0.0))
    out.append('<line x1="0" y1="%.1f" x2="%d" y2="%.1f" stroke="#ddd"/>' % (o[1], W, o[1]))
    out.append('<line x1="%.1f" y1="0" x2="%.1f" y2="%d" stroke="#ddd"/>' % (o[0], o[0], H))
    # замкнутые контуры — заливка
    try:
        cs = build_contours(sketch,h=meter)
    except UnsupportedError:
        cs = []
    for c in sorted((r for region in cs for r in (region,*region.holes)),key=lambda c:c.depth):
        pts = c.points()
        fill = "#ffffff" if c.is_hole else "#cfe3f5"
        out.append('<polygon points="%s" fill="%s" stroke="none" fill-opacity="0.8"/>'
                   % (" ".join("%.2f,%.2f" % X(p) for p in pts), fill))
    # сущности
    for e in rep["entities"]:
        ent = sketch.entities[e["index"]]
        pts = _pts(ent, 48)
        dash = ' stroke-dasharray="6,4"' if e["construction"] else ""
        out.append('<polyline points="%s" fill="none" stroke="#1f3b73" stroke-width="2"%s/>'
                   % (" ".join("%.2f,%.2f" % X(p) for p in pts), dash))
        # номер — у середины
        mid = pts[len(pts) // 2]
        m = X(mid)
        out.append('<circle cx="%.1f" cy="%.1f" r="9" fill="#1f3b73"/>' % m)
        out.append('<text x="%.1f" y="%.1f" font-size="11" fill="#fff" text-anchor="middle" '
                   'dominant-baseline="central" font-family="monospace">%d</text>' % (m[0], m[1], e["index"]))
        # стрелка направления на дуге (в середине, вдоль обхода)
        if e["type"] == "Arc2":
            a = ent.a0 + 0.5 * (ent.a1 - ent.a0); s = 1.0 if ent.a1 > ent.a0 else -1.0
            p = (ent.c[0] + ent.r * math.cos(a), ent.c[1] + ent.r * math.sin(a))
            t = (-math.sin(a) * s, math.cos(a) * s)
            q = X(p); tip = (q[0] + t[0] * 14, q[1] - t[1] * 14)
            nrm = (-t[1], t[0])
            l = (q[0] + nrm[0] * 5, q[1] - nrm[1] * 5); r_ = (q[0] - nrm[0] * 5, q[1] + nrm[1] * 5)
            out.append('<polygon points="%.1f,%.1f %.1f,%.1f %.1f,%.1f" fill="#d9481c"/>'
                       % (tip[0], tip[1], l[0], l[1], r_[0], r_[1]))
    # зазоры
    for g in rep["gaps"]:
        q = X(g["point"])
        out.append('<circle cx="%.1f" cy="%.1f" r="7" fill="none" stroke="#d00" stroke-width="2"/>' % q)
        if g["nearest_point"] is not None:
            n = X(g["nearest_point"])
            out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#d00" stroke-dasharray="3,3"/>'
                       % (q[0], q[1], n[0], n[1]))
            out.append('<text x="%.1f" y="%.1f" font-size="11" fill="#d00" font-family="monospace">gap %.3g</text>'
                       % (q[0] + 9, q[1] - 9, g["gap"]))
    # самопересечения
    for x in rep["intersections"]:
        q = X(x["point"])
        out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#d00" stroke-width="2"/>' % (q[0]-6, q[1]-6, q[0]+6, q[1]+6))
        out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#d00" stroke-width="2"/>' % (q[0]-6, q[1]+6, q[0]+6, q[1]-6))
    out.append('<text x="%d" y="%d" font-size="11" fill="#555" font-family="monospace">bbox %.3g×%.3g  contours %d  '
               'gaps %d  intersections %d</text>'
               % (margin, H - 12, w, h, len(rep["contours"]), len(rep["gaps"]), len(rep["intersections"])))
    out.append('</svg>')
    svg = "\n".join(out)
    if path:
        _host.write_file(path, svg.encode("utf-8"))   # через дверь хоста (письмо канона К12)
    return svg
