# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.cad_object — CAD-тело как объект сцены (ТЗ v2.1 §2).

`CADBody` — это `ModifiedObject` с базой, отдающей пустое CAD-тело. Второго класса стека не
заводим: цикл вычисления, конвертеры, диагностика и кэш уже есть в `ModifiedObject` (Fable #8).

Стрелка зависимостей: `scene` знает `cad`, не наоборот (ARCHITECTURE.md §1).
"""
import math

from ..core.constants import KIND_BODY, Payload
from ..core.errors import CODE_EMPTY_BODY, Diag, UnsupportedError
from ..mesh.geometry import Mesh
from .entity import SceneObject
from .modifiers import ModifiedObject
from ..cad.body import CadBody
from ..cad.contours import build_contours
from ..cad.features import (MODE_NEW, AxisFeature, Extrude, Feature, PlaneFeature, PointFeature,
                            SketchFeature)
from ..cad.sketch2d import Arc2, Circle2, Seg2
import array as _arr


class _EmptyBodyBase(SceneObject):
    """База стека: пустое CAD-тело с родными плоскостями XY/XZ/YZ."""

    __slots__ = ("eps_overlap", "_rev")
    type_name = "cad_base"

    def __init__(self, eps_overlap=0.01):
        super().__init__()
        object.__setattr__(self, "eps_overlap", float(eps_overlap))
        object.__setattr__(self, "_rev", 0)

    def payload(self, h=None):
        return Payload(KIND_BODY, CadBody(eps_overlap=self.eps_overlap))

    def provides(self):
        return ("triangles",)

    def provide(self, kinds, h=None):
        return {"triangles": [], "positions": []}

    @property
    def mesh(self):
        return Mesh(_arr.array("f"), 0, _arr.array("I"), 0)

    def to_mesh(self, h=None):
        return self.mesh


class CADBody(ModifiedObject):
    """§2 — CAD-тело в сцене: стек построений и операций поверх пустого тела.

    Пустое тело (без операций) рендерится в ничто и оставляет `EMPTY_BODY` в `stack_report()`:
    молчаливая пустота запрещена правилом нуля молчания (§1.4).
    """
    persist_set = ("strict",)

    def persist_args(self):
        """m3d: допуск базы и стек фич — параметрически (тело пересчитается)."""
        return {"eps_overlap": self.base.eps_overlap, "stack": list(self.stack)}

    __slots__ = ()
    type_name = "cad"

    def __init__(self, eps_overlap=0.01, stack=None):
        super().__init__(_EmptyBodyBase(eps_overlap), stack)

    def add(self, feature):
        """Положить построение или операцию НАВЕРХ стека."""
        return super().add(feature)

    def features(self):
        return list(self.stack)

    def apply_feature(self, feature, *, h=None):
        """Evaluate an appended feature and keep it only if the stack accepted it."""
        start = len(self.stack)
        committed = False
        previous = (self._mesh, self._cad_body, self._diags)
        try:
            self.add(feature)
            for diag in reversed(self.stack_report(h=h)):
                if diag.item is feature:
                    if diag.status not in ("ok", "converted"):
                        raise UnsupportedError(diag.message, code=diag.code, hint=diag.hint)
                    break
            committed = True
        finally:
            if not committed:
                del self.stack[start:]
                for field, value in zip(("_mesh", "_cad_body", "_diags"), previous):
                    object.__setattr__(self, field, value)
                self.invalidate()
        return self

    def surface_error(self, ang_step=0.2):
        """Прогиб хорды тесселяции — насколько сетка тела может отойти от аналитической поверхности
        (АРХ_МЕРЫ_И_СМЫСЛ §9 п.1): r·(1 − cos(шаг/2)) по самой крупной кривой грани; плоские — 0.
        Шаг — `face.tess_ang_step` или общий шаг тесселяции (0.2 рад)."""
        cb = self.body()
        if cb is None or cb.is_empty():
            return 0.0
        worst = 0.0
        for f in cb.brep.faces():
            srf = f.surface
            if srf is None:
                continue
            r = max(abs(getattr(srf, a, 0.0) or 0.0) for a in ("radius", "radius1", "radius2", "major_radius",
                                                                "minor_radius"))
            if r <= 0.0:
                continue
            st = getattr(f, "tess_ang_step", None) or ang_step
            worst = max(worst, r * (1.0 - math.cos(min(float(st), math.pi) / 2.0)))
        return worst

    def exact_measures(self, h):
        """Точные меры там, где тело знает их без разбора B-rep (АРХ_МЕРЫ_И_СМЫСЛ §9 п.2, ТЗ С7): стек
        «эскиз + одно `Extrude` NEW на глубину» — призма: объём = площадь × глубина, площадь поверхности =
        2·площадь + периметр × глубина; площадь и периметр контура — точно по отрезкам, дугам и
        окружностям. → {"volume", "area"} в координатах тела или None (меры — по сетке).
        Самоконтроль — у вызывающего (`scene.measure`: точное против сеточного в пределах хорды)."""
        h.stress()
        datum = (SketchFeature, PlaneFeature, PointFeature, AxisFeature)
        ext = [f for f in self.stack if not isinstance(f, datum)]
        sks = [f for f in self.stack if isinstance(f, SketchFeature)]
        if len(ext) != 1 or len(sks) != 1 or type(ext[0]) is not Extrude:
            return None
        e = ext[0]
        if e.mode != MODE_NEW or e.through or e.depth is None or not float(e.depth):
            return None
        cb = self.body(h=h)
        if cb is None or cb.is_empty():
            return None
        sk = cb.sketches.get(e.sketch if e.sketch is not None else sks[0].name)
        if sk is None:
            return None
        cs = e.contours.pick(build_contours(sk, h))
        area = perim = 0.0
        for c in cs:
            if getattr(c, "holes", None) is None:
                return None
            for lp, sign in [(c, 1.0)] + [(x, -1.0) for x in c.holes]:
                a, p = _contour_exact(lp)
                if a is None:
                    return None
                area += sign * abs(a)
                perim += p
        d = abs(float(e.depth))
        return {"volume": area * d, "area": 2.0 * area + perim * d}

    def stack_report(self, *, h=None):
        rep = super().stack_report(h=h)
        cb = getattr(self, "_cad_body", None)
        if cb is not None and cb.is_empty():
            rep = list(rep) + [Diag(self, "ok", CODE_EMPTY_BODY,
                                    "the body is empty: no operation built any geometry",
                                    "add SketchFeature + Extrude/Revolve")]
        return rep


def _contour_exact(c):
    """Знаковая площадь (формула Грина) и периметр контура эскиза — точно по отрезкам, дугам и
    окружностям. → (площадь, периметр) или (None, None) — неизвестная сущность."""
    A = 0.0
    P = 0.0
    for e, rev in zip(c.entities, c.reversed_flags):
        sg = -1.0 if rev else 1.0
        if isinstance(e, Seg2):
            (x0, y0), (x1, y1) = e.ends()
            A += sg * 0.5 * (x0 * y1 - x1 * y0)
            P += math.hypot(x1 - x0, y1 - y0)
        elif isinstance(e, Circle2):
            A += math.pi * e.r * e.r
            P += 2.0 * math.pi * e.r
        elif isinstance(e, Arc2):
            cx, cy = e.c
            r = e.r
            t0, t1 = e.a0, e.a1
            A += sg * 0.5 * (r * cx * (math.sin(t1) - math.sin(t0)) - r * cy * (math.cos(t1) - math.cos(t0))
                             + r * r * (t1 - t0))
            P += r * abs(t1 - t0)
        else:
            return None, None
    return A, P
