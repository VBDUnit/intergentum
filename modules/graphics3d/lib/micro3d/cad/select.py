# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""cad.select — селекторы граней и рёбер как СОХРАНЁННЫЕ ЗАПРОСЫ (ТЗ v2.1 §6).

После любой операции объекты граней/рёбер пересоздаются. Поэтому построения и операции хранят
не ссылку, а ПРАВИЛО, которое выполняется при каждом `apply`. Именно это делает стек
перестраиваемым: изменил диаметр отверстия — фаска выше нашла новую кромку.

Селектор, вернувший не ровно одну грань там, где нужна одна, — отказ `SELECTOR_AMBIGUOUS` с
перечнем кандидатов. Никаких «взял первую».
"""
import math

from ..core.errors import (MalformedError, UnsupportedError, CODE_SELECTOR_EMPTY,
                                 CODE_SELECTOR_AMBIGUOUS)
from ..core.linalg import Vec3
from ..brep.query import _point_in_trimmed_face


def _v(p):
    return p if isinstance(p, Vec3) else Vec3(*p)


def _face_center(face):
    """Центр грани: у круглой (одно замкнутое ребро) — центр окружности, иначе среднее вершин."""
    lp = face.outer_loop()
    if lp is not None and len(lp.coedges) == 1:
        e = lp.coedges[0].edge
        c = getattr(getattr(e, "curve", None), "center", None)
        if c is not None:
            return _v(c)
    vs = [ce.start_vertex().point for l in face.loops for ce in l.coedges]
    if not vs:
        return Vec3(0, 0, 0)
    n = float(len(vs))
    return Vec3(sum(v.x for v in vs) / n, sum(v.y for v in vs) / n, sum(v.z for v in vs) / n)


def _face_normal(face):
    """Ориентированная нормаль плоской грани: хранимая нормаль поверхности × face.orientation.
    (S3, Fable: ориентация граней ставится флагом по определению, а не переворотом хранимой
    нормали — селектор обязан читать НАРУЖНУЮ нормаль, иначе «верх» не находится.)"""
    s = face.surface
    n = getattr(s, "normal", None)
    if n is None:
        return None
    v = _v(n)
    L = v.length()
    if L < 1e-15:
        return None
    v = v * (1.0 / L)
    return v if getattr(face, "orientation", True) else v * -1.0
def _surface_kind(face):
    t = type(face.surface).__name__
    return {"PlaneSurface": "plane", "CylinderSurface": "cylinder",
            "ConeSurface": "cone", "SphereSurface": "sphere"}.get(t, t.lower())


def _describe_face(body, face, idx):
    """Короткая опись грани для hint: агент по ней сузит запрос без второго обращения."""
    c = _face_center(face)
    kind = _surface_kind(face)
    extra = ""
    n = _face_normal(face)
    if n is not None:
        extra = " n=(%.2g,%.2g,%.2g)" % (n.x, n.y, n.z)
    r = getattr(face.surface, "radius", None)
    if r:
        extra += " r=%.4g" % r
    tags = sorted(body.tags.get(id(face), ()))
    if tags:
        extra += " теги=%s" % ",".join(tags)
    return "#%d %s c=(%.4g,%.4g,%.4g)%s" % (idx, kind, c.x, c.y, c.z, extra)


def _describe_edge(body, edge, idx):
    c = getattr(getattr(edge, "curve", None), "center", None)
    kind = type(getattr(edge, "curve", None)).__name__
    extra = ""
    r = getattr(getattr(edge, "curve", None), "radius", None)
    if r:
        extra = " r=%.4g" % r
    if c is not None:
        cv = _v(c)
        extra += " c=(%.4g,%.4g,%.4g)" % (cv.x, cv.y, cv.z)
    return "#%d %s%s" % (idx, kind, extra)


class _Query:
    """База селектора: хранит критерии, выполняется на теле при apply."""
    def persist_args(self):
        """m3d: критерии и цепочка `&`/`|` (собирается теми же операторами)."""
        return {"crit": dict(self.crit), "ops": [(k, o) for k, o in self._ops]}

    @classmethod
    def persist_build(cls, args, h, report):
        crit, ops = args.get("crit") or {}, args.get("ops") or []
        if not isinstance(crit, dict) or not all(isinstance(k, str) for k in crit) or not isinstance(ops, list):
            raise MalformedError("%s: crit — словарь, ops — список" % cls.__name__)
        q = cls(**crit)
        for op in ops:
            if not isinstance(op, tuple) or len(op) != 2 or op[0] not in ("and", "or") or not isinstance(op[1], _Query):
                raise MalformedError("%s: звено цепочки — (and|or, запрос)" % cls.__name__)
            q = (q & op[1]) if op[0] == "and" else (q | op[1])
        return q

    __slots__ = ("crit", "_ops")

    def __init__(self, **crit):
        self.crit = {k: v for k, v in crit.items() if v is not None}
        self._ops = []

    def __and__(self, other):
        q = type(self)(**self.crit)
        q._ops = list(self._ops) + [("and", other)]
        return q

    def __or__(self, other):
        q = type(self)(**self.crit)
        q._ops = list(self._ops) + [("or", other)]
        return q

    def _combine(self, body, base):
        out = list(base)
        for kind, other in self._ops:
            got = other._pick(body)
            if kind == "and":
                ids = set(id(x) for x in got)
                out = [x for x in out if id(x) in ids]
            else:
                ids = set(id(x) for x in out)
                out = out + [x for x in got if id(x) not in ids]
        return out

    def __repr__(self):
        return "%s(%s)" % (type(self).__name__,
                           ", ".join("%s=%r" % kv for kv in sorted(self.crit.items())))


class faces(_Query):
    """Запрос граней CAD-тела (селектор фич и `Scene.modify` по CAD): `normal=(x,y,z)` ·
    `at_max="z"` / `at_min="z"` · `surface="plane"|"cylinder"|"cone"|"sphere"` · `radius=r` ·
    `contains=(x,y,z)` · `name="тег"` (имя фичи с частью: «плита.end», «расточка.wall»).

    `normal=(x,y,z)` · `at_max="z"` / `at_min="z"` · `surface="plane"|"cylinder"|"cone"|"sphere"`
    · `radius=r` · `contains=(x,y,z)` · `name="тег"`.
    """

    def _pick(self, body):
        fs = [f for f in body.brep.faces() if f.surface is not None]
        c = self.crit
        out = []
        for f in fs:
            if "surface" in c and _surface_kind(f) != c["surface"]:
                continue
            if "radius" in c:
                r = getattr(f.surface, "radius", None)
                if r is None or abs(r - c["radius"]) > 1e-6 * max(1.0, abs(c["radius"])):
                    continue
            if "normal" in c:
                n = _face_normal(f)
                if n is None:
                    continue
                w = _v(c["normal"])
                nl, wl = n.length(), w.length()
                if nl < 1e-12 or wl < 1e-12 or n.dot(w) / (nl * wl) < 0.999:
                    continue
            if "name" in c and c["name"] not in body.tags.get(id(f), ()):
                continue
            if "contains" in c:
                if not _point_in_trimmed_face(_v(c["contains"]), f, 1e-5):
                    continue
            out.append(f)
        for key, pick in (("at_max", max), ("at_min", min)):
            if key in c:
                ax = {"x": 0, "y": 1, "z": 2}[c[key]]
                if not out:
                    continue
                vals = [(_face_center(f).x, _face_center(f).y, _face_center(f).z)[ax]
                        for f in out]
                best = pick(vals)
                out = [f for f, v in zip(out, vals) if abs(v - best) < 1e-6]
        return self._combine(body, out)

    def all(self, body):
        return self._pick(body)

    def one(self, body):
        """Ровно одна грань, иначе честный отказ с перечнем кандидатов (§6)."""
        got = self._pick(body)
        if len(got) == 1:
            return got[0]
        allf = [f for f in body.brep.faces() if f.surface is not None]
        if not got:
            raise UnsupportedError(
                "селектор %r не нашёл ни одной грани" % (self,),
                code=CODE_SELECTOR_EMPTY,
                hint="имеющиеся грани: %s" % "; ".join(
                    _describe_face(body, f, i) for i, f in enumerate(allf[:12])))
        idx = {id(f): i for i, f in enumerate(allf)}
        raise UnsupportedError(
            "селектор %r нашёл %d граней, нужна одна" % (self, len(got)),
            code=CODE_SELECTOR_AMBIGUOUS,
            hint="кандидаты: %s | сузьте запрос: & normal=… , & at_max=\"z\" , & name=\"тег\""
                 % "; ".join(_describe_face(body, f, idx.get(id(f), -1)) for f in got[:12]))


class edges(_Query):
    """Запрос рёбер CAD-тела (фаска `Chamfer`, `Scene.modify`): `circle=True` · `line=True` ·
    `radius=r` · `on_face=faces(…)` · `parallel=(x,y,z)` · `contains=(x,y,z)` · `at_max`/`at_min` по оси.

    `circle=True` · `line=True` · `radius=r` · `on_face=<faces-селектор>` ·
    `parallel=(x,y,z)` · `contains=(x,y,z)` · `at_max`/`at_min` по оси.
    """

    def _pick(self, body):
        es = list(body.brep.all_edges())
        c = self.crit
        out = []
        on_ids = None
        if "on_face" in c:
            on_ids = set()
            for f in c["on_face"]._pick(body):
                for l in f.loops:
                    for ce in l.coedges:
                        if ce.edge is not None:
                            on_ids.add(id(ce.edge))
        for e in es:
            cur = getattr(e, "curve", None)
            tn = type(cur).__name__
            if c.get("circle") and tn not in ("Circle", "Ellipse"):
                continue
            if c.get("line") and tn != "Line":
                continue
            if "radius" in c:
                r = getattr(cur, "radius", None)
                if r is None or abs(r - c["radius"]) > 1e-6 * max(1.0, abs(c["radius"])):
                    continue
            if on_ids is not None and id(e) not in on_ids:
                continue
            if "contains" in c:
                # точка ЛЕЖИТ НА РЕБРЕ (с допуском): самый прямой способ указать конкретное
                # ребро, когда `&` не годится — он пересекает НЕЗАВИСИМЫЕ запросы, и
                # `edges(at_max="z") & edges(at_max="x")` даёт не то (ловушка из CAD-20).
                P = _v(c["contains"])
                cu = e.curve
                if cu is not None and hasattr(cu, "param_of_point") and e.t0 is not None and type(cu).__name__ != "Line":
                    # КРИВОЕ ребро (дуга, эллипс): точка на кривой в окне ребра (S6+, Fable —
                    # прежде проверялась только хорда между концами, и дуга не находилась)
                    try:
                        tp = float(cu.param_of_point(P))
                        per = 2.0 * math.pi if type(cu).__name__ in ("Circle", "Ellipse") else None
                        t0, t1 = float(e.t0), float(e.t1)
                        if per:
                            tp = t0 + ((tp - t0) % per)
                        if not (t0 - 1e-9 <= tp <= t1 + 1e-9) and not (per and abs(tp - per - t0) < 1e-9):
                            continue
                        if (cu.point(tp) - P).length() > 1e-5 * max(1.0, P.length()):
                            continue
                    except Exception:
                        continue
                else:
                    A = _v(e.v_start.point)
                    B = _v(e.v_end.point)
                    d = B - A
                    L2 = d.dot(d)
                    if L2 < 1e-24:
                        continue
                    t = max(0.0, min(1.0, (P - A).dot(d) / L2))
                    if (P - (A + d * t)).length() > 1e-5 * max(1.0, math.sqrt(L2)):
                        continue
            if "parallel" in c and tn == "Line":
                d = _v(e.v_end.point) - _v(e.v_start.point)
                w = _v(c["parallel"])
                if d.length() < 1e-12 or abs(d.dot(w)) / (d.length() * w.length()) < 0.999:
                    continue
            out.append(e)
        for key, pick in (("at_max", max), ("at_min", min)):
            if key in c and out:
                ax = {"x": 0, "y": 1, "z": 2}[c[key]]
                def _val(e):
                    cc = getattr(getattr(e, "curve", None), "center", None)
                    p = _v(cc) if cc is not None else _v(e.v_start.point)
                    return (p.x, p.y, p.z)[ax]
                vals = [_val(e) for e in out]
                best = pick(vals)
                out = [e for e, v in zip(out, vals) if abs(v - best) < 1e-6]
        return self._combine(body, out)

    def all(self, body):
        return self._pick(body)

    def one(self, body):
        got = self._pick(body)
        if len(got) == 1:
            return got[0]
        alle = list(body.brep.all_edges())
        if not got:
            raise UnsupportedError(
                "селектор %r не нашёл ни одного ребра" % (self,),
                code=CODE_SELECTOR_EMPTY,
                hint="имеющиеся рёбра: %s" % "; ".join(
                    _describe_edge(body, e, i) for i, e in enumerate(alle[:12])))
        idx = {id(e): i for i, e in enumerate(alle)}
        raise UnsupportedError(
            "селектор %r нашёл %d рёбер, нужно одно" % (self, len(got)),
            code=CODE_SELECTOR_AMBIGUOUS,
            hint="кандидаты: %s | сузьте: & radius=… , & on_face=faces(...) , & at_max=\"z\""
                 % "; ".join(_describe_edge(body, e, idx.get(id(e), -1)) for e in got[:12]))
