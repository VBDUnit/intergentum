# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.cad_object — CAD-тело как объект сцены (ТЗ v2.1 §2).

`CADBody` — это `ModifiedObject` с базой, отдающей пустое CAD-тело. Второго класса стека не
заводим: цикл вычисления, конвертеры, диагностика и кэш уже есть в `ModifiedObject` (Fable #8).

Стрелка зависимостей: `scene` знает `cad`, не наоборот (ARCHITECTURE.md §1).
"""
import math
import warnings
from contextlib import contextmanager

from ..brep.section_measure import default_measures
from ..brep.analytic import boundary_measures
from ..brep.validate import require_brep
from ..core.limits import _builder_h
from ..mesh.topology import require_solid
from ..core.constants import KIND_BODY, Payload
from ..core.errors import CODE_EMPTY_BODY, Diag, StackError, StackWarning, UnsupportedError
from ..mesh.geometry import Mesh
from .entity import SceneObject
from .modifiers import ModifiedObject, _Residency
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
    persist = ("eps_overlap",)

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

    __slots__ = ("_residency",)
    type_name = "cad"

    def __init__(self, eps_overlap=0.01, stack=None):
        super().__init__(_EmptyBodyBase(eps_overlap), stack)
        object.__setattr__(self, "_residency", _Residency())

    def _mesh_in(self, h):
        h = _builder_h(h)
        if self._evaluating:
            return super()._mesh_in(h)
        return self._residency.rebuild(h, self, self, self._mesh_for_key,
                                       ("_key", "_mesh", "_cad_body", "_diags"))

    def add(self, feature):
        """Положить построение или операцию НАВЕРХ стека."""
        return super().add(feature)

    def features(self):
        return list(self.stack)

    def _accepted_mesh(self, h):
        mesh = self._mesh_in(h)
        for diag in self._diags:
            if diag.status in ("skipped", "failed"):
                raise StackError("CAD construction incomplete: %s" % diag, code=diag.code, hint=diag.hint)
        return mesh

    def body(self, *, h=None):
        """Read a completed construction. stack_report and render_mesh remain diagnostic views."""
        self._accepted_mesh(h)
        return self._cad_body

    def to_mesh(self, h=None):
        """Never pass a partially evaluated construction on as a finished mesh."""
        h = _builder_h(h)
        return self._accepted_mesh(h).to_mesh(h)

    def _check_output(self, body, mesh, diags, h):
        if body.is_empty():
            return mesh  # Empty construction, datums and sketches are legitimate.
        item = diags[-1].item if diags else None
        operation = str(getattr(item, "name", None) or type(item).__name__)
        try:
            require_brep(body.brep, h, operation)
            require_solid(mesh, h, operation + " tessellation",
                          indexed_shells=sum(len(s.shells) for s in body.brep.solids))
        except UnsupportedError as exc:
            # Keep the history editable on load. The invalid candidate must not
            # reach renderers, measurements or downstream construction.
            if self.strict:
                raise
            failure = Diag(item, "failed", exc.code, str(exc), exc.hint)
            warnings.warn(str(failure), StackWarning, stacklevel=3)
            if diags and diags[-1].status == "ok":
                diags[-1] = failure
            else:
                diags.append(failure)
            return self.base.mesh
        return mesh

    @contextmanager
    def _transaction(self, h):
        """Cache, diagnostics and the history suffix are a single commit."""
        h.stress()
        start = len(self.stack)
        fields = ("_key", "_mesh", "_cad_body", "_diags")
        previous = tuple(getattr(self, name) for name in fields)

        def restore():
            del self.stack[start:]
            for field, value in zip(fields, previous):
                object.__setattr__(self, field, value)

        h._on_rollback(restore)
        try:
            yield
            position = 0
            for diag in self.stack_report(h=h):
                if diag.status == "converted":
                    continue  # automatic conversion precedes the item's own record
                # A recorded parametric operation may become an identity on rebuild.
                # A new command must leave its operands available for correction.
                if position >= start and diag.code == "NO_EFFECT":
                    raise UnsupportedError("NO_EFFECT: " + diag.message,
                                           code=diag.code, hint=diag.hint)
                position += 1
                if diag.status in ("skipped", "failed"):
                    raise UnsupportedError(str(diag), code=diag.code, hint=diag.hint)
            h.stress()
        except UnsupportedError as exc:
            last = getattr(self.stack[start - 1], "name", None) if start else None
            raise UnsupportedError("%s. Change rejected, previous stack length %d%s" %
                                   (exc, start, " (last: %s)" % last if last else ""),
                                   code=exc.code, hint=exc.hint) from exc

    def apply_feature(self, feature, *, h=None):
        """Append one feature atomically."""
        return self.apply_features((feature,), h=h)

    def apply_features(self, features, *, h=None):
        """Commit a group only after checking the entire resulting history."""
        h = _builder_h(h)
        with h.transaction(), self._transaction(h):
            start = len(self.stack)
            for feature in features:
                h.stress()
                h.charge(32)
                if not getattr(feature, "enabled", True):
                    raise UnsupportedError("cannot apply a disabled feature", code="DISABLED")
                self.add(feature)
            if len(self.stack) == start:
                raise UnsupportedError("no features supplied", code="EMPTY_GROUP")
            h.release(32 * (len(self.stack) - start))
        return self

    def edit_feature(self, feature, changes, *, h=None):
        """Edit declared parameters and reject changes breaking downstream features."""
        h = _builder_h(h)
        h.stress()
        h.stress_amount(len(self.stack) / 16)
        if feature not in self.stack:
            raise UnsupportedError("the feature does not belong to this body", code="MISSING_FEATURE")
        reserved = h.charge(len(changes) * 128)
        try:
            h.stress_amount(len(changes) / 16)
            allowed = (*getattr(feature, "persist", ()), "enabled")
            if any(name not in allowed for name in changes):
                raise UnsupportedError("unknown feature parameter", code="FEATURE_PARAMETER",
                                       hint="available: " + ", ".join(allowed))
            original = {key: getattr(feature, key) for key in changes}
            revision = feature._rev

            def restore():
                for key, value in original.items():
                    object.__setattr__(feature, key, value)
                object.__setattr__(feature, "_rev", revision)

            with h.transaction(), self._transaction(h):
                h._on_rollback(restore)
                for key, value in changes.items():
                    setattr(feature, key, value)
                self.invalidate()
        finally:
            h.release(reserved)
        return self

    def surface_error(self, ang_step=0.2, *, h=None):
        """Прогиб хорды тесселяции — насколько сетка тела может отойти от аналитической поверхности
        (АРХ_МЕРЫ_И_СМЫСЛ §9 п.1): r·(1 − cos(шаг/2)) по самой крупной кривой грани; плоские — 0.
        Шаг — `face.tess_ang_step` или общий шаг тесселяции (0.2 рад)."""
        h = _builder_h(h)
        self._mesh_in(h)
        return self._render_error(h, ang_step)

    def _diagnostic_mesh(self, h):
        """Keep the index topology certified by _check_output for spatial queries.

        Rendering may split corners for normals. A collapsed stack or a stack
        that failed validation does not carry a certificate for any CAD shell.
        """
        mesh = self._mesh_in(h)
        body = self._cad_body
        if body is None or body.is_empty() or not mesh.triangle_count:
            return mesh.render_mesh(h), 0
        h.stress_amount(1 + len(body.brep.solids) / 16)
        return mesh, sum(len(s.shells) for s in body.brep.solids)

    def _render_error(self, h, ang_step=0.2):
        """Deviation of the mesh just rendered, even in a diagnostic preview."""
        h.stress()
        cb = self._cad_body
        if cb is None or cb.is_empty():
            return 0.0
        if cb.brep.regions is not None:
            rows = self._mesh.faces
            h.stress_amount(1+len(rows))
            if "cad_chord_estimate" in rows:
                return max(rows.column("cad_chord_estimate")[1], default=0.)
            return 0.
        worst = 0.0
        for f in cb.brep.faces():
            h.stress()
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

    def integrated_measures(self, h):
        """Numerical surface and flux integrals only for a complete CAD stack."""
        cb = self.body(h=h)
        if cb is None or cb.is_empty():
            return None
        if cb.brep.regions is None:
            return boundary_measures(cb.brep,h)
        result = default_measures(cb.brep,h)
        result["method"] = "integration"
        return result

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
