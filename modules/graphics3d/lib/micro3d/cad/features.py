# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""cad.features — построения как элементы стека (ТЗ v2.1 §3).

Построения ничего не режут: они кладут в тело именованную ссылку. Каждое хранит ПРАВИЛО
(параметры и селекторы), а не ссылку на объекты ядра, — поэтому стек перестраивается (§6).

Слой: только core/geom/brep/ops. `scene` и `render` недоступны.
"""
from copy import copy

from ..brep.align import brep_normalize, align_edge_curve, _reversed_curve
from ..core.constants import KIND_BODY, KIND_POLY, KIND_MESH, Payload, StackItem
from ..core.limits import _builder_h
from ..core.errors import (MalformedError, UnsupportedError, LimitExceededError, GeometryCoreError,
                                  CODE_SKETCH_ON_MESH,
                                 CODE_SKETCH_PLANE_NOT_PLANAR,
                                 CODE_BOOLEAN_TARGET_EMPTY, CODE_TOBODY_NOT_PLANAR)
from ..core.linalg import Vec3
from ..geom.surface import PlaneSurface
from .datums import WorkPoint, WorkAxis, WorkPlane
from .sketch2d import Sketch
from .contours import build_contours
from .face_builder import imprint_contour_ring, build_face
from .sweep import extrude_face
from .chamfer import chamfer_closed_edge, chamfer_open_edge
from ..ops.crossings import _cross_line_conic
from ..geom.conic import _plane_quadric_conic, _plane_cylinder_conic
from ..geom.curve import _conic_to_curve
from ..geom.curve import Circle, Line
from ..ops.imprint import _imprint_closed_curve_as_ring, merge_arcs_to_circle
from .revolve import profile_points, revolve_360, revolve_sector
from ..brep.euler import mvfs, lmev, lmef, lkef, lkev, brep_split_edge, sweep_face
from ..brep.topology import BRep, brep_clone
from ..geom.surface import PlaneSurface
from ..brep.primitives import make_cylinder_brep, make_cone_brep
from ..brep.convert import polymesh_to_brep
from ..brep.tess import brep_tessellate
from ..mesh.faceid import tags_of_name
from ..mesh.geometry import Mesh, mesh_to_poly
from .body import CadBody
import array as _arr
from ..brep.topology import brep_translate, brep_rotate
from ..ops.boolean import brep_boolean, brep_relation
from ..core.linalg import _seg_seg_closest
from ..brep.query import _point_in_brep_solid, _face_normal_at, _point_in_trimmed_face
from ..core.constants import _PMC_IN
from ..geom.curve import Circle as _CircleCurve
import math


def _copy_v(v):
    """Копия вектора: поверхности НЕ должны делить один объект (иначе правка одной грани
    уводит геометрию другой)."""
    return Vec3(v.x, v.y, v.z) if hasattr(v, "x") else Vec3(*v)


class Feature(StackItem):
    """База CAD-элемента стека: принимает только BODY.

    На POLY/MESH конвертера «вверх» нет → цикл стека пропустит с KIND_MISMATCH (§1.4).
    """
    persist_set = ("enabled",)              # m3d: выключенная фича — выключена и после загрузки

    accepts = frozenset((KIND_BODY,))
    produces = None
    _normalizes_before_commit = False

    def __init__(self, name=None):
        self.name = name
        self.enabled = True
        self._rev = 0

    def __setattr__(self, k, v):
        object.__setattr__(self, k, v)
        if not k.startswith("_"):
            object.__setattr__(self, "_rev", getattr(self, "_rev", 0) + 1)

    def _body(self, payload):
        """CAD-начинка payload: объект с полями points/axes/planes/sketches."""
        return payload.data

    def _normalize_brep(self, body, h):
        br = getattr(body, "brep", None)
        if br is not None:
            try:
                brep_normalize(br, h=h)
            except ValueError as ex:
                raise MalformedError("%s: %s" % (type(self).__name__, ex)) from ex

    def __init_subclass__(cls, **kw):
        # S1 (Fable): ЕДИНСТВЕННАЯ точка нормализации геометрии на выходе любой CAD-операции —
        # после apply кривые рёбер выравниваются под I8 (v_start→v_end по росту параметра).
        # Оборачивается apply каждого подкласса; операции ничего не знают об этом.
        #
        # ВЕГЕТАТИВКА (канон §20 + Яма 3): тем же механизмом каждая фича получает существо и
        # пол-в-единицу САМА. Новая фича не может забыть списать — обёртку ей навешивает язык.
        # Это ровно то, что канон называет «структурной гарантией вместо дисциплины».
        super().__init_subclass__(**kw)
        ap = cls.__dict__.get("apply")
        if ap is None or getattr(ap, "_s1_wrapped", False):
            return

        def apply(self, h, payload, __ap=ap):
            # §8/§20: вызов без существа (apply(None, …) из тестов/скриптов) — сам себе ПРОЦЕСС,
            # рождает своё; в стеке существо приходит сверху и тянется сквозь все фичи.
            h = _builder_h(h)
            # §1 пол-в-единицу + §2 упорство — ДО операции (§5 «пугайся заранее»). Для CAD это
            # не просто хорошая практика: паника ПОСЛЕ первых Эйлеровых операторов оставила бы
            # тело полуразобранным. Fable держит все вычисления до мутаций — заряд туда же.
            try:
                h.stress()        # внутри try: паника на самом полу тоже обязана назвать операцию
                out = __ap(self, h, payload)
                if not self._normalizes_before_commit:
                    self._normalize_brep(payload.data, h)
            except LimitExceededError as ex:
                # §28 различимая паника: называем ОПЕРАЦИЮ, ТИП гормона сохраняем
                # (EffortExhausted = выгорел серотонин, MemoryExceeded = пробит кортизол).
                # Имя фичи — пользовательское, не внутренний опознаватель (Яма 4: id() не светим).
                кто = type(self).__name__ + ("«%s»" % self.name if getattr(self, "name", None) else "")
                raise type(ex)("%s: %s" % (кто, ex)) from ex
            return out
        apply._s1_wrapped = True
        apply.__doc__ = ap.__doc__
        cls.apply = apply


class PointFeature(Feature):
    """§3.1 — именованная точка. Способы: coords / vertex / on_axis."""
    persist = ("name", "coords", "vertex", "on_axis", "t")  # m3d: аргументы конструктора (АРХ_IO §2)

    def __init__(self, name, coords=None, vertex=None, on_axis=None, t=0.0):
        Feature.__init__(self, name)
        self.coords = coords
        self.vertex = vertex
        self.on_axis = on_axis
        self.t = t

    def apply(self, h, payload):
        body = self._body(payload)
        if self.coords is not None:
            p = WorkPoint(self.name, self.coords)
        elif self.on_axis is not None:
            ax = body.axes.get(self.on_axis) if isinstance(self.on_axis, str) else self.on_axis
            if ax is None:
                raise UnsupportedError(
                    'point "%s": axis %r not found' % (self.name, self.on_axis),
                    code="SELECTOR_EMPTY",
                    hint="available axes: %s" % (", ".join(sorted(body.axes)) or "none"))
            p = WorkPoint(self.name, ax.point_at(self.t))
        elif self.vertex is not None:
            p = WorkPoint(self.name, self.vertex)
        else:
            raise UnsupportedError(
                'point "%s": no construction method given' % self.name,
                code="DATUM_NO_RULE",
                hint='give coords=(x,y,z), vertex=… or on_axis="name"')
        body.points[self.name] = p
        return payload


class AxisFeature(Feature):
    """§3.2 — именованная ось. Способы: two_points / of_face / of_plane / direction."""
    persist = ("name", "two_points", "of_face", "of_plane", "direction", "origin", "which")  # m3d: аргументы конструктора (АРХ_IO §2)

    def __init__(self, name, two_points=None, of_face=None, of_plane=None,
                 direction=None, origin=(0, 0, 0), which="n"):
        Feature.__init__(self, name)
        self.two_points = two_points
        self.of_face = of_face
        self.of_plane = of_plane
        self.direction = direction
        self.origin = origin
        self.which = which

    def apply(self, h, payload):
        body = self._body(payload)
        if self.two_points is not None:
            a = AxisFeature._resolve_pt(body, self.two_points[0])
            b = AxisFeature._resolve_pt(body, self.two_points[1])
            ax = WorkAxis.two_points(self.name, a, b)
        elif self.of_face is not None:
            face = body.resolve_face(self.of_face)
            ax = WorkAxis.of_face(self.name, face)
        elif self.of_plane is not None:
            pl = body.planes.get(self.of_plane) if isinstance(self.of_plane, str) else self.of_plane
            if pl is None:
                raise UnsupportedError(
                    'axis "%s": plane %r not found' % (self.name, self.of_plane),
                    code="SELECTOR_EMPTY",
                    hint="available planes: %s" % ", ".join(sorted(body.planes)))
            ax = WorkAxis.of_plane(self.name, pl, self.which)
        elif self.direction is not None:
            ax = WorkAxis(self.name, self.origin, self.direction)
        else:
            raise UnsupportedError(
                'axis "%s": no construction method given' % self.name,
                code="DATUM_NO_RULE",
                hint="two_points=…, of_face=…, of_plane=… or direction=…")
        body.axes[self.name] = ax
        return payload

    @staticmethod
    def _resolve_pt(body, p):
        if isinstance(p, str):
            wp = body.points.get(p)
            if wp is None:
                raise UnsupportedError("point %r not found" % p, code="SELECTOR_EMPTY",
                                       hint="available points: %s"
                                            % (", ".join(sorted(body.points)) or "none"))
            return wp.p
        return p


class PlaneFeature(Feature):
    """§3.3 — именованная плоскость. Способы: offset / from_face / three_points /
    axis_point / axis_angle."""
    persist = ("name", "offset", "d", "from_face", "three_points", "axis_point", "axis_angle", "base", "deg", "xdir")  # m3d: аргументы конструктора (АРХ_IO §2)

    def __init__(self, name, offset=None, d=0.0, from_face=None, three_points=None,
                 axis_point=None, axis_angle=None, base=None, deg=0.0, xdir=None):
        Feature.__init__(self, name)
        self.offset = offset
        self.d = d
        self.from_face = from_face
        self.three_points = three_points
        self.axis_point = axis_point
        self.axis_angle = axis_angle
        self.base = base
        self.deg = deg
        self.xdir = xdir

    def apply(self, h, payload):
        body = self._body(payload)
        if self.offset is not None:
            base = body.resolve_plane(self.offset)
            pl = WorkPlane.offset(self.name, base, self.d)
        elif self.from_face is not None:
            pl = WorkPlane.from_face(self.name, body.resolve_face(self.from_face), self.xdir)
        elif self.three_points is not None:
            a, b, c = (AxisFeature._resolve_pt(body, p) for p in self.three_points)
            pl = WorkPlane.three_points(self.name, a, b, c)
        elif self.axis_point is not None:
            ax = body.resolve_axis(self.axis_point[0])
            pt = AxisFeature._resolve_pt(body, self.axis_point[1])
            pl = WorkPlane.axis_point(self.name, ax, pt)
        elif self.axis_angle is not None:
            ax = body.resolve_axis(self.axis_angle)
            base = body.resolve_plane(self.base) if self.base else body.planes["XY"]
            pl = WorkPlane.axis_angle(self.name, ax, base, self.deg)
        else:
            raise UnsupportedError(
                'plane "%s": no construction method given' % self.name,
                code="DATUM_NO_RULE",
                hint='offset="name"+d=…, from_face=…, three_points=…, axis_point=(axis, point) or axis_angle="axis"+deg=…')
        body.planes[self.name] = pl
        return payload


class SketchFeature(Feature):
    """§3.4 — эскиз на плоскости или плоской грани.

    На POLY/MESH — не запрет навсегда, а `SKETCH_ON_MESH`: концептуально это не CAD-операция,
    а ShapeMerge + мешевый булеан; в v2 расширится до {BODY, POLY}.
    """
    persist = ("name", "plane", "entities", "face", "tol_sketch")  # m3d: аргументы конструктора (АРХ_IO §2)

    def __init__(self, name, plane=None, entities=None, face=None, tol_sketch=None):
        Feature.__init__(self, name)
        self.plane = plane
        self.face = face
        self.entities = list(entities or ())
        self.tol_sketch = tol_sketch

    def apply(self, h, payload):
        body = self._body(payload)
        if self.face is not None:
            f = body.resolve_face(self.face)
            surf = getattr(f, "surface", None)
            if getattr(surf, "normal", None) is None:
                raise UnsupportedError(
                    'sketch "%s": the face is not planar (%s)' % (self.name, type(surf).__name__),
                    code=CODE_SKETCH_PLANE_NOT_PLANAR,
                    hint='pick a planar face (faces(surface="plane")) or define a PlaneFeature')
            pl = WorkPlane.from_face("%s.plane" % self.name, f)
        else:
            pl = body.resolve_plane(self.plane if self.plane is not None else "XY")
        sk = Sketch(self.name, pl, self.entities,
                    tol_sketch=self.tol_sketch if self.tol_sketch else 1e-4)
        body.sketches[self.name] = sk
        body.current_sketch = self.name
        return payload

    def contours(self, body):
        """Контуры эскиза (собираются лениво, кэшируются в самом эскизе)."""
        return build_contours(body.sketches[self.name])   # h вне области — слой родит своё (§20)


# ─────────────────────────────────────────────────────────────────────────────
# §4.1 Extrude — BODY-ветка. Определение ADD/CUT одно (АРХ_ВЫДАВЛИВАНИЕ_НА_ТЕЛЕ §1): P — контуры эскиза,
# выдавленные на d; ADD = тело ∪ P, CUT = тело − P. Исполнений два:
#   NEW                                    → грань из контуров → sweep → новое тело
#   ADD/CUT, условия (а)–(г) АРХ §2         → imprint + sweep под-грани   [БЕЗ БУЛЕАНА]
#     (а) грань-хозяин в плоскости эскиза, (б) контур строго внутри неё, (в) d от материала
#     (ADD — в воздух, CUT — в материал), (г) простор: призма не встречает тело кроме хозяина
#   остальное                              → тело ± призма               [булеан]
# Ветка imprint+sweep принципиальна: бобышка на грани через булеан упёрлась бы в наш же
# честный отказ на совпадающих гранях (Заход 3), а тут совпадения не возникает вовсе.
# ─────────────────────────────────────────────────────────────────────────────

MODE_NEW = "NEW"
MODE_ADD = "ADD"
MODE_CUT = "CUT"
MODE_INTERSECT = "INTERSECT"


class ALL:
    """Селектор контуров: все (§4.1)."""
    persist = ()  # m3d: аргументы конструктора (АРХ_IO §2)

    def pick(self, contours):
        return list(contours)


class ONLY:
    """Только указанные: по индексам или по точке внутри (`ONLY(inside=(x, y))`)."""
    persist = ("idx", "inside")                # m3d: *idx — позиционные, сборка persist_build

    @classmethod
    def persist_build(cls, args, h, report):
        idx = args.get("idx") or ()
        if not isinstance(idx, tuple) or not all(type(i) is int for i in idx):
            raise MalformedError("%s: idx — a tuple of integers" % cls.__name__)
        return cls(*idx, inside=args.get("inside"))

    def __init__(self, *idx, **kw):
        self.idx = idx
        self.inside = kw.get("inside")

    def pick(self, contours):
        if self.inside is not None:
            return [c for c in contours if c.contains_point(self.inside)]
        return [contours[i] for i in self.idx if 0 <= i < len(contours)]


class EXCEPT:
    """Все, кроме указанных."""
    persist = ("idx", "inside")                # m3d: *idx — позиционные, сборка persist_build

    @classmethod
    def persist_build(cls, args, h, report):
        idx = args.get("idx") or ()
        if not isinstance(idx, tuple) or not all(type(i) is int for i in idx):
            raise MalformedError("%s: idx — a tuple of integers" % cls.__name__)
        return cls(*idx, inside=args.get("inside"))

    def __init__(self, *idx, **kw):
        self.idx = idx
        self.inside = kw.get("inside")

    def pick(self, contours):
        if self.inside is not None:
            return [c for c in contours if not c.contains_point(self.inside)]
        return [c for i, c in enumerate(contours) if i not in self.idx]


class Extrude(Feature):
    """§4.1 — выдавливание контуров эскиза.

    `sketch=None` → текущий эскиз тела. `direction=+1|-1` — только по ±нормали плоскости
    эскиза (наклон дал бы эллиптический цилиндр, которого нет в ядре).
    """
    persist = ("depth", "mode", "sketch", "contours", "direction", "name", "through")  # m3d: аргументы конструктора (АРХ_IO §2)

    def __init__(self, depth=None, mode=MODE_NEW, sketch=None, contours=None,
                 direction=1, name=None, through=False):
        Feature.__init__(self, name)
        self.depth = depth
        self.mode = mode
        self.sketch = sketch
        self.contours = contours if contours is not None else ALL()
        self.direction = 1 if direction >= 0 else -1
        self.through = through

    def apply(self, h, payload):
        body = self._body(payload)
        name = self.sketch if self.sketch is not None else body.current_sketch
        if name is None:
            raise UnsupportedError(
                "Extrude: the body has no sketch",
                code="NO_SKETCH",
                hint='add a SketchFeature before the operation or give sketch="name"')
        sk = body.sketches.get(name)
        if sk is None:
            raise UnsupportedError(
                "Extrude: sketch %r not found" % name, code="SKETCH_NOT_FOUND",
                hint="body sketches: %s" % (", ".join(sorted(body.sketches)) or "none"))
        cs = self.contours.pick(build_contours(sk, h))
        if not cs:
            raise UnsupportedError(
                "Extrude: the contour selector selected nothing",
                code="CONTOURS_EMPTY",
                hint="the sketch has %d contours; indices 0..%d or ONLY(inside=(x,y))"
                     % (len(build_contours(sk, h)), len(build_contours(sk, h)) - 1))
        if self.through and self.mode == MODE_CUT:
            # СКВОЗНОЙ РЕЗ (S3, Fable) — по определению булеан: тело − призма контура.
            # Призма: контур с плоскости эскиза, поднятый на ε над гранью, выдавленный вдоль
            # −нормали на габарит тела + 2ε (ни одна грань призмы не совпадает с гранями тела).
            return self._through_cut(body, sk, cs, payload, h)
        if self.depth is None or float(self.depth) == 0.0:
            raise UnsupportedError(
                "Extrude: no depth given", code="EXTRUDE_ZERO_DEPTH",
                hint="depth=... (a number) or through=True")
        d = sk.plane.normal * (float(self.depth) * self.direction)
        if self.mode == MODE_CUT:
            d = d * -1.0          # карман идёт ВНУТРЬ тела, от плоскости эскиза

        if self.mode == MODE_NEW:
            first = None
            for c in cs:
                nb, face = build_face(c, sk.plane, h=h)
                extrude_face(nb, face, d, tag_prefix=self.name or "extrude",
                             tags=body.tags, h=h)   # start/end/side_i (§6)
                if first is None:
                    body.brep = nb
                    first = nb
                else:
                    body.brep.solids[0].shells.extend(nb.solids[0].shells)
            # ДЫРКИ КОНТУРА (S6, Fable): вложенный контур = сквозной вырез по определению —
            # призма дырки вдоль d, на ε длиннее с обеих сторон, `тело − призма`
            n = _copy_v(sk.plane.normal); n = n * (1.0 / n.length())
            L = d.length()
            sgn = 1.0 if d.dot(n) > 0 else -1.0
            eps = body.eps_overlap
            for c in cs:
                for h_ in getattr(c, "holes", []) or []:
                    pl_h = WorkPlane("hole_tool", sk.plane.origin - n * (sgn * eps), n, sk.plane.xdir)
                    brep_t, face_t = build_face(h_, pl_h, h=h)
                    extrude_face(brep_t, face_t, n * (sgn * (L + 2.0 * eps)), h=h)
                    body.brep = brep_boolean(body.brep, brep_t, op="difference", h=h)
            return payload

        if self.mode in (MODE_ADD, MODE_CUT):
            host = self._fast_host(body, sk, cs, d, h)
            if host is not None:
                return self._imprint_sweep(body, sk, cs, d, payload, host)
            return self._boolean_sweep(body, sk, cs, d, payload, h)

        raise UnsupportedError(
            "Extrude: mode %r is not supported yet" % self.mode,
            code="EXTRUDE_MODE_UNSUPPORTED",
            hint="NEW, ADD, CUT are available; INTERSECT will come with the boolean branch")

    def _through_cut(self, body, sk, cs, payload, h):
        """Тело − призма контура(ов) насквозь вдоль −нормали эскиза."""
        pl = sk.plane
        n = _copy_v(pl.normal); n = n * (1.0 / n.length())
        eps = body.eps_overlap
        # габарит тела вдоль −n от плоскости эскиза
        depth_max = 0.0
        for v in body.brep.all_vertices():
            depth_max = max(depth_max, (pl.origin - v.point).dot(n))
        L = depth_max + 2.0 * eps
        if L <= 2.0 * eps + 1e-9:
            raise UnsupportedError("Extrude through: there is no body under the sketch", code="EXTRUDE_NOT_ON_FACE",
                                   hint="the sketch must lie on a face with material behind it")
        tool = None
        for c in cs:
            pl_up = WorkPlane("through_tool", pl.origin + n * eps, n, pl.xdir)
            brep_t, face_t = build_face(c, pl_up, h=h)
            extrude_face(brep_t, face_t, n * (-L), h=h)
            tool = brep_t if tool is None else brep_boolean(tool, brep_t, op="union", h=h)
        body.brep = brep_boolean(body.brep, tool, op="difference", h=h)
        return payload

    def _fast_host(self, body, sk, cs, d, h):
        """Грань-хозяин быстрого пути, если все условия (а)–(г) АРХ_ВЫДАВЛИВАНИЕ_НА_ТЕЛЕ §2 выполнены;
        иначе None — общий путь (булеан). Условия проверяются, а не предполагаются: без них
        imprint + sweep молча строил вывернутые и слипшиеся тела (записка фасада 12.11)."""
        sign = 1.0 if self.mode == MODE_ADD else -1.0
        tol = _extrude_tol(body.brep, d)
        for host in self._host_faces(body, sk):
            n_out = _face_normal_at(host, _copy_v(host.surface.origin))
            if d.dot(n_out) * sign <= 0.0:                                     # (в) сторона материала
                continue
            if not all(_contour_inside_face(c, host, sk.plane, tol) for c in cs):  # (б) строго внутри
                continue
            if all(self._clear(body, sk, c, d, tol, h) for c in cs):            # (г) простор
                return host
        return None

    def _clear(self, body, sk, contour, d, tol, h):
        """(г) Простор: призма без слоя у грани-хозяина (P′) против тела. ADD — границы не
        пересекаются, P′ снаружи и не заключает в себе оболочек тела; CUT — P′ целиком в материале.
        Вырождение (совпадающие грани) — не простор."""
        L = d.length()
        eps = max(1e-3 * L, 10.0 * tol)
        if L <= 2.0 * eps:
            return False
        u = d * (1.0 / L)
        pl = WorkPlane("clear_tool", sk.plane.origin + u * eps, sk.plane.normal, sk.plane.xdir)
        with h.scope():
            tool, face = build_face(contour, pl, h=h)
            extrude_face(tool, face, u * (L - eps), h=h)
            try:
                rel = brep_relation(body.brep, tool, h=h)
            except UnsupportedError:
                return False
        if rel["crossing"]:
            return False
        if self.mode == MODE_ADD:
            return rel["shells_b_in_a"] == 0 and rel["shells_a_in_b"] == 0
        return rel["b_in_a"]

    def _boolean_sweep(self, body, sk, cs, d, payload, h):
        """Общий путь ADD/CUT: тело ∪/− призма контура, по контуру за раз. У CUT, когда в плоскости
        эскиза есть грань тела, а d уходит от неё в материал, инструмент начинается на ε со стороны
        воздуха (как у сквозного выреза): совпадения с гранью нет, лишнее режет воздух. У ADD сдвига
        нет — там, где контур свисает с грани, утопленная призма дала бы ступеньку толщиной ε."""
        n = _copy_v(sk.plane.normal); n = n * (1.0 / n.length())
        L = d.length()
        u = d * (1.0 / L)
        eps = 0.0
        if self.mode == MODE_CUT:
            for host in self._host_faces(body, sk):
                if d.dot(_face_normal_at(host, _copy_v(host.surface.origin))) < 0.0:
                    eps = body.eps_overlap
                    break
        op = "union" if self.mode == MODE_ADD else "difference"
        tag = "%s.%s" % (self.name or "extrude", "boss" if self.mode == MODE_ADD else "pocket")
        for c in cs:
            pl = WorkPlane("extrude_tool", sk.plane.origin - u * eps, n, sk.plane.xdir)
            tool, face = build_face(c, pl, h=h)
            extrude_face(tool, face, u * (L + eps), tag_prefix=self.name or "extrude", tags=body.tags, h=h)
            before = set(id(x) for x in body.brep.faces())
            try:
                body.brep = brep_boolean(body.brep, tool, op=op, h=h)
            except UnsupportedError as ex:                     # CoreGapError — наследник
                raise UnsupportedError(
                    "Extrude %s: the boolean refused: %s" % (self.mode, ex),
                    code="EXTRUDE_BOOLEAN_REFUSED", hint=self._refusal_hint(body, sk, d)) from ex
            except GeometryCoreError as ex:
                raise UnsupportedError(
                    "Extrude %s: %s" % (self.mode, ex), code="EXTRUDE_BOOLEAN_REFUSED",
                    hint=self._refusal_hint(body, sk, d)) from ex
            _tag_new_faces(body, before, tag)
        return payload

    def _refusal_hint(self, body, sk, d):
        """Подсказка отказа: контур на грани, а призма ушла от неё не в ту сторону — поменять
        `direction`; иначе — ограничение булеана v0 (совпадающие грани, полости)."""
        tol = _extrude_tol(body.brep, d)
        cs = self.contours.pick(build_contours(sk))
        for host in self._host_faces(body, sk):
            s_ = d.dot(_face_normal_at(host, _copy_v(host.surface.origin)))
            wrong = (self.mode == MODE_ADD and s_ < 0.0) or (self.mode == MODE_CUT and s_ > 0.0)
            if wrong and all(_contour_inside_face(c, host, sk.plane, tol) for c in cs):
                return ("the prism goes %s from the face in the sketch plane — flip direction= (now %+d)"
                        % ("into the material" if self.mode == MODE_ADD else "out into the air", self.direction))
        return ("boolean v0 does not handle coincident faces (a contour touching or sharing a face plane "
                "with the body) or cavities — README §15, CAD v2")

    def _imprint_sweep(self, body, sk, cs, d, payload, host):
        """ADD/CUT на грани тела: imprint контура + sweep под-грани. БЕЗ булеана. Только при
        условиях (а)–(г) — их проверяет `_fast_host`."""
        made = []
        for c in cs:
            sub = self._imprint_one(body, host, c, sk)
            if sub is None:
                raise UnsupportedError(
                    "Extrude %s: the contour was not sewn into the face" % self.mode,
                    code="IMPRINT_FAILED",
                    hint="the contour must lie entirely inside the face; one going beyond the face needs the boolean branch")
            made.append(sub)
        for sub in made:
            before = set(id(x) for x in body.brep.faces())
            extrude_face(body.brep, sub, d, tag_prefix=self.name or "extrude",
                         tags=body.tags)
            # добираем теги на грани, которые sweep не пометил (§6 provenance)
            _tag_new_faces(body, before, "%s.%s" % (self.name or "extrude",
                                                    "boss" if self.mode == MODE_ADD else "pocket"))
        return payload

    def _imprint_one(self, body, host, contour, sk):
        """Вшить один замкнутый контур в грань, вернуть порождённую под-грань."""
        ents = contour.entities
        if not (len(ents) == 1 and hasattr(ents[0], "is_closed")):
            # S3 (Fable): ЛЮБОЙ замкнутый контур из ≥2 сегментов (прямые/дуги) — одной
            # конструкцией; окружность — частный случай ниже
            return imprint_contour_ring(body.brep, host, contour, sk.plane)
        import math as _math
        cir = ents[0]
        pl = sk.plane
        ctr = pl.to_world(cir.c[0], cir.c[1])
        curve = Circle(ctr, cir.r, pl.normal, pl.xdir, pl.ydir())
        nf, arcs = _imprint_closed_curve_as_ring(
            body.brep, host, curve, split_params=(0.0, _math.pi))
        if not arcs:
            return None
        merge_arcs_to_circle(body.brep, arcs)         # канонически: одно замкнутое ребро (S4)
        # ВАЖНО: выдавливать надо именно `nf` — по контракту lmef (фикс Fable #4) новая грань
        # это ДИСК петли, а host остаётся МЯСОМ со своим кольцом-дыркой.
        # И диску нужна СВОЯ КОПИЯ поверхности: sweep_face переносит поверхность выдавливаемой
        # грани на новую высоту, а если она общая с host — вместе с ней уезжает и origin
        # хозяина (верх плиты «оказывался» на z=5, rep-точки врали, CSG сыпался).
        hs = host.surface
        nf.surface = PlaneSurface(origin=_copy_v(hs.origin), normal=_copy_v(hs.normal))
        return nf

    def _host_faces(self, body, sk):
        """Плоские грани тела, лежащие в плоскости эскиза (кандидаты в хозяева)."""
        pl = sk.plane
        out = []
        for f in body.brep.faces():
            s = f.surface
            n = getattr(s, "normal", None)
            if n is None:
                continue
            nv = n if hasattr(n, "x") else None
            if nv is None:
                continue
            if abs(abs(nv.dot(pl.normal)) - 1.0) > 1e-6:
                continue
            o = s.origin
            ov = o if hasattr(o, "x") else None
            if ov is None:
                continue
            if abs((ov - pl.origin).dot(pl.normal)) > 1e-6:
                continue
            out.append(f)
        return out


class Revolve(Feature):
    """§4.2 — вращение контуров эскиза вокруг оси.

    Ось задаётся: именем `AxisFeature`, строкой `"x"`/`"y"` (оси плоскости эскиза),
    парой 2D-точек в координатах эскиза, или конструктивной линией эскиза (`construction=True`).
    Любая — с проверкой компланарности: ось обязана лежать В ПЛОСКОСТИ эскиза, иначе вращения
    просто не существует (§4.2).
    """
    persist = ("axis", "angle", "mode", "sketch", "contours", "name", "arcs", "arc_tol")  # m3d: аргументы конструктора (АРХ_IO §2)

    def __init__(self, axis="y", angle=360.0, mode=MODE_NEW, sketch=None, contours=None,
                 name=None, arcs="refuse", arc_tol=0.05):
        Feature.__init__(self, name)
        self.axis = axis
        self.angle = float(angle)
        self.mode = mode
        self.sketch = sketch
        self.contours = contours if contours is not None else ALL()
        self.arcs = arcs
        self.arc_tol = arc_tol

    def apply(self, h, payload):
        body = self._body(payload)
        name = self.sketch if self.sketch is not None else body.current_sketch
        if name is None:
            raise UnsupportedError(
                "Revolve: the body has no sketch", code="NO_SKETCH",
                hint='add a SketchFeature before the operation or give sketch="name"')
        sk = body.sketches.get(name)
        if sk is None:
            raise UnsupportedError(
                "Revolve: sketch %r not found" % name, code="SKETCH_NOT_FOUND",
                hint="body sketches: %s" % (", ".join(sorted(body.sketches)) or "none"))
        if self.angle <= 0.0 or self.angle > 360.0 + 1e-9:
            raise UnsupportedError(
                "Revolve: angle %g out of range" % self.angle,
                code="ANGLE_OUT_OF_RANGE",
                hint="allowed 0 < angle <= 360; a full turn is ONE call with angle=360, not two sectors (that would give "
                     "coincident faces)")
        сектор = abs(self.angle - 360.0) > 1e-9
        o2, d2 = self._axis_2d(body, sk)
        cs = self.contours.pick(build_contours(sk))
        if not cs:
            raise UnsupportedError(
                "Revolve: the contour selector selected nothing", code="CONTOURS_EMPTY",
                hint="the sketch has %d contours" % len(build_contours(sk)))
        if self.mode != MODE_NEW:
            raise UnsupportedError(
                "Revolve: mode %r is not supported yet" % self.mode,
                code="REVOLVE_MODE_UNSUPPORTED",
                hint="NEW is available; ADD/CUT/INTERSECT will go through a boolean with ε-overlap")
        first = None
        for c in cs:
            chain = profile_points(c, sk.plane, o2, d2,
                                   arcs=self.arcs, arc_seg=getattr(self, "arc_seg", None))
            if сектор:
                nb = revolve_sector(chain, sk.plane, o2, d2,
                                    math.radians(self.angle))
            else:
                nb = revolve_360(chain, sk.plane, o2, d2)
            nm = self.name or "revolve"
            for i, f in enumerate(nb.faces()):
                body.tags.setdefault(id(f), set()).add("%s.seg_%d" % (nm, i))
            if first is None:
                body.brep = nb
                first = nb
            else:
                body.brep.solids[0].shells.extend(nb.solids[0].shells)
        return payload

    def _axis_2d(self, body, sk):
        """Ось → (точка, направление) в 2D-координатах плоскости эскиза, с проверкой
        компланарности (`AXIS_NOT_COPLANAR`)."""
        pl = sk.plane
        a = self.axis
        if isinstance(a, str) and a in ("x", "y"):
            return (0.0, 0.0), ((1.0, 0.0) if a == "x" else (0.0, 1.0))
        if isinstance(a, (tuple, list)) and len(a) == 2 and \
                all(isinstance(p, (tuple, list)) and len(p) == 2 for p in a):
            (x1, y1), (x2, y2) = a
            return (x1, y1), (x2 - x1, y2 - y1)
        if isinstance(a, str) and a.startswith("construction:"):
            idx = int(a.split(":", 1)[1])
            lines = sk.construction_lines()
            if idx >= len(lines):
                raise UnsupportedError(
                    "Revolve: there is no construction line #%d (there are %d)" % (idx, len(lines)),
                    code="SELECTOR_EMPTY", hint="add Seg2(..., construction=True)")
            ln = lines[idx]
            return ln.a, (ln.b[0] - ln.a[0], ln.b[1] - ln.a[1])
        ax = body.resolve_axis(a) if isinstance(a, str) else a
        # компланарность: оба конца оси обязаны лежать в плоскости эскиза
        p0 = ax.origin
        p1 = ax.origin + ax.dir
        d0 = abs(pl.distance(p0))
        d1 = abs(pl.distance(p1))
        if max(d0, d1) > 1e-6:
            raise UnsupportedError(
                "Revolve: the axis does not lie in the sketch plane (end deviations %.4g and %.4g)"
                % (d0, d1),
                code="AXIS_NOT_COPLANAR",
                hint='rotation about a non-coplanar axis does not exist; build the axis in the sketch plane or use "x"/"y"')
        u0, v0 = pl.to_local(p0)
        u1, v1 = pl.to_local(p1)
        return (u0, v0), (u1 - u0, v1 - v0)


EPS_OVERLAP = 0.01          # §5: ε-перекрытие, ТОЛЬКО в булеановых ветках


def _tool_cylinder(center, axis, radius, length, *, h=None):
    """Цилиндр-инструмент: основание в `center`, ось вдоль `axis`, длина `length`."""
    c = make_cylinder_brep(radius, length, h=h)     # ось Z, основание z=0
    _orient_tool(c, axis)
    brep_translate(c, center)
    return c


def _prism_from_triangle(P0, P1, P2, dv, origin):
    """Треугольная призма: треугольник (P0,P1,P2), выдавленный на вектор `dv`.

    Строится теми же Эйлеровыми операторами, что `Extrude NEW`, — грань из трёх вершин и
    `sweep_face`. Никаких булеанов при ПОСТРОЕНИИ инструмента: он должен быть заведомо
    корректным телом, иначе разбираться придётся уже в результате вычитания.
    """
    solid, v0, face = mvfs((P0.x, P0.y, P0.z))
    brep = BRep([solid])
    he = face.loops[0].coedges[0]
    _e1, v1 = lmev(he, he, (P1.x, P1.y, P1.z))
    he2 = None
    for ce in face.loops[0].coedges:
        if ce.start_vertex() is v1:
            he2 = ce
            break
    _e2, v2 = lmev(he2, he2, (P2.x, P2.y, P2.z))
    he_a = None
    he_b = None
    for ce in face.loops[0].coedges:
        if ce.start_vertex() is v0 and he_a is None:
            he_a = ce
        if ce.start_vertex() is v2 and he_b is None:
            he_b = ce
    низ, _ = lmef(he_b, he_a)
    n = (P1 - P0).cross(P2 - P0)
    if n.length() > 1e-12:
        n = n * (1.0 / n.length())
        низ.surface = PlaneSurface(origin=P0, normal=n * -1.0)
        face.surface = PlaneSurface(origin=P0, normal=n)
    for sf in sweep_face(низ, dv):
        if sf.surface is None:
            pts = [ce.start_vertex().point for lp in sf.loops for ce in lp.coedges]
            if len(pts) >= 3:
                nn = (pts[1] - pts[0]).cross(pts[2] - pts[0])
                if nn.length() > 1e-12:
                    c = pts[0]
                    for q in pts[1:]:
                        c = c + q
                    sf.surface = PlaneSurface(origin=c * (1.0 / len(pts)),
                                     normal=nn * (1.0 / nn.length()))
    низ.surface = PlaneSurface(origin=P0 + dv, normal=n) if n.length() > 1e-12 else низ.surface
    return brep


def _tool_ring(center, axis, profile_rh):
    """Кольцо вращения: профиль [(радиус, высота), ...] вокруг оси `axis` из точки `center`.

    Строится тем же `revolve_360`, что и модели (§4.2) — инструмент и деталь делаются одним
    кодом. Профиль замыкается автоматически.
    """
    d = axis if hasattr(axis, "x") else Vec3(*axis)
    d = d * (1.0 / d.length())
    u = Vec3(1, 0, 0) if abs(d.x) < 0.9 else Vec3(0, 1, 0)
    u = u - d * u.dot(d)
    u = u * (1.0 / u.length())
    pl = WorkPlane("tool", center, d.cross(u), u)      # нормаль ⊥ оси: ось лежит в плоскости
    chain = [(rh[0], rh[1]) for rh in profile_rh]
    return revolve_360(chain, pl, (0.0, 0.0), (0.0, 1.0))


def _tool_cone(center, axis, radius1, radius2, height):
    """Конус-инструмент (потай): основание в `center`, расширение вдоль `axis`.

    Усечённого конуса среди примитивов ядра нет — строим ВРАЩЕНИЕМ трапеции (`revolve_360`),
    той самой машинерией §4.2. Приятный побочный эффект: инструмент и модель делаются одним
    кодом, а не двумя разными.
    """
    pl = WorkPlane("tool", Vec3(0, 0, 0), Vec3(0, -1, 0), Vec3(1, 0, 0))
    chain = [(radius1, 0.0), (radius2, float(height))]
    c = revolve_360(chain, pl, (0.0, 0.0), (0.0, 1.0))
    _orient_tool(c, axis)
    brep_translate(c, center)
    return c


def _orient_tool(brep, axis):
    """Повернуть инструмент с оси Z на заданную ось."""
    z = Vec3(0, 0, 1)
    d = axis if hasattr(axis, "x") else Vec3(*axis)
    d = d * (1.0 / d.length())
    dot = z.dot(d)
    if dot > 0.999999:
        return
    if dot < -0.999999:
        brep_rotate(brep, Vec3(1, 0, 0), math.pi)
        return
    brep_rotate(brep, z.cross(d), math.acos(max(-1.0, min(1.0, dot))))


class Hole(Feature):
    """§4.3 — отверстия на грани: удобство поверх `Extrude(CUT)` + конус/цилиндр.

    «Фланец с потаями» одной строкой. Потай (`countersink`) — конус с ε-перекрытием над гранью,
    цековка (`counterbore`) — цилиндр. Идёт БУЛЕАНОМ с ε (§5): контуры выходят за грань и
    пробивают тело насквозь, imprint+sweep здесь неприменим.
    """
    persist = ("face", "points", "d", "depth", "through", "countersink", "counterbore", "name")  # m3d: аргументы конструктора (АРХ_IO §2)
    _normalizes_before_commit = True

    def __init__(self, face, points, d, depth=None, through=True,
                 countersink=None, counterbore=None, name=None):
        Feature.__init__(self, name)
        self.face = face
        self.points = list(points)
        self.d = float(d)
        self.depth = depth
        self.through = through
        self.countersink = countersink          # (D, угол_град)
        self.counterbore = counterbore          # (D, глубина)

    def apply(self, h, payload):
        body = self._body(payload)
        if self.countersink:
            _, angle = self.countersink
            if not math.isclose(float(angle), 90.0, abs_tol=1e-6, rel_tol=0):
                raise UnsupportedError(
                    "Hole: countersink angle %g° — only 90° for now (equal chamfer)" % float(angle),
                    code="CHAMFER_EDGE_UNSUPPORTED",
                    hint="unequal chamfer (d1≠d2) — the next cell of the Chamfer matrix")
        f = body.resolve_face(self.face)
        s = f.surface
        n = getattr(s, "normal", None)
        if n is None:
            raise UnsupportedError(
                "Hole: the face is not planar (%s)" % type(s).__name__,
                code="SKETCH_PLANE_NOT_PLANAR",
                hint='drilling goes along the normal of a PLANAR face; pick faces(surface="plane")')
        nv = n if hasattr(n, "x") else Vec3(*n)
        nv = nv * (1.0 / nv.length())
        if not getattr(f, "orientation", True):
            nv = nv * -1.0                       # НАРУЖНАЯ нормаль: хранимая × ориентация (S3)
        # origin ПОВЕРХНОСТИ — произвольная точка её плоскости (у верхней грани диска это
        # точка на ободе, (60,0,8)). Точки отверстий задаются от ЦЕНТРА грани, иначе сверло
        # уезжает на край: отсюда была «точка входа/выхода (56.67,−19.72,0) не на границе».
        pl = WorkPlane("%s.plane" % (self.name or "hole"), _face_center(f), nv)
        eps = body.eps_overlap
        # длина сверла: сквозное — габарит тела с запасом, глухое — заданная глубина
        if self.through or self.depth is None:
            span = _body_span(body.brep, nv)
            length = span + 4.0 * eps
        else:
            length = float(self.depth) + eps
        r = self.d / 2.0
        nm = self.name or "hole"
        # точки ВНЕ выбранной грани — честный отказ ДО сверления (ТЗ_MVP М0; S2: болты на верхней
        # грани ступицы роняли сырой ValueError в глубине сшивки булеана)
        h.stress_amount(len(self.points))
        h.stress_amount(len(self.points) * sum(len(loop.coedges) for loop in f.loops))
        outside = [(u, v) for (u, v) in self.points if not _point_in_trimmed_face(pl.to_world(u, v), f)]
        if outside:
            c = _face_center(f)
            raise UnsupportedError(
                "Hole: points outside the selected face (%s; face center (%.4g, %.4g, %.4g)): %s"
                % (type(s).__name__, c.x, c.y, c.z,
                   ", ".join("(%.4g, %.4g)" % (float(u), float(v)) for u, v in outside)),
                code="HOLE_POINT_OUTSIDE",
                hint="points are in face coordinates from its center; pick the face they lie on (faces(name=…) / "
                     "faces(normal=…, contains=…)), or move the points")
        if not self.points:
            self._normalize_brep(body, h)
            return payload
        with h.scope():
            h.charge(512)
            face_map = {}
            draft = copy(body)
            draft._brep = brep_clone(body.brep, h, face_map=face_map)
            draft.tags = {}
            for old_id, tags in body.tags.items():
                if old_id in face_map:
                    h.charge(256 + len(tags) * 64)
                    draft.tags[id(face_map[old_id])] = set(tags)
            self._drill(draft, pl, nv, length, r, eps, nm, h)
            self._normalize_brep(draft, h)
            body._brep = draft.brep
            body.tags = draft.tags
        return payload

    def _drill(self, body, pl, nv, length, r, eps, nm, h):
        for (u, v) in self.points:
            h.stress()
            top = pl.to_world(u, v)
            start = top + nv * eps                       # ε над гранью
            tool = _tool_cylinder(start, nv * -1.0, r, length, h=h)
            before = set(id(x) for x in body.brep.faces())
            body.brep = brep_boolean(body.brep, tool, op="difference", h=h)
            _tag_new_faces(body, before, "%s.wall" % nm)
            if self.counterbore:
                D, hh = self.counterbore
                cb = _tool_cylinder(top + nv * eps, nv * -1.0, D / 2.0, float(hh) + eps, h=h)
                before = set(id(x) for x in body.brep.faces())
                body.brep = brep_boolean(body.brep, cb, op="difference", h=h)
                _tag_new_faces(body, before, "%s.cbore" % nm)
            if self.countersink:
                # ПОТАЙ = ФАСКА КРОМКИ ОТВЕРСТИЯ (S4, Fable; методология II.3): одна операция,
                # один механизм — без своего конуса с ε. Глубина фаски по грани: (D/2 − r).
                # Угол ≠ 90° — неравная фаска (d_P = D/2−r по плоскости, d_C = d_P/tan(α/2)
                # по стенке): пока поддержан только равнобедренный случай α=90°.
                D, _ = self.countersink
                d_cs = D / 2.0 - r
                rim = None
                for e_ in body.brep.all_edges():
                    c_ = e_.curve
                    if e_.v_start is e_.v_end and isinstance(c_, _CircleCurve) and abs(c_.radius - r) < 1e-9 \
                            and abs((_copy_v(c_.center) - top).length()) < 1e-6:
                        rim = e_
                        break
                if rim is None:
                    raise MalformedError("Hole: hole edge on the face not found for the countersink")
                before = set(id(x) for x in body.brep.faces())
                chamfer_closed_edge(body.brep, rim, d_cs, h=h)
                _tag_new_faces(body, before, "%s.csk" % nm)


def _extrude_tol(brep, d):
    """Допуск зазоров Extrude: доля габарита тела и вектора выдавливания."""
    vs = [v.point for v in brep.all_vertices()]
    span = max([abs(c) for p in vs for c in (p.x, p.y, p.z)] + [d.length(), 1e-9])
    return 1e-7 * span


def _chord_sag(point, t0, t1, n):
    """Полилиния кривой на [t0, t1] из n отрезков и её наибольший прогиб (расстояние середины дуги
    отрезка от середины хорды): зазор полилиний честен только с этим запасом."""
    pts = [point(t0 + (t1 - t0) * k / float(n)) for k in range(n + 1)]
    sag = 0.0
    for k in range(n):
        mid = point(t0 + (t1 - t0) * (k + 0.5) / float(n))
        a, b = pts[k], pts[k + 1]
        sag = max(sag, (mid - (a + b) * 0.5).length())
    return pts, sag


def _face_loop_segments(face, n=64):
    """Отрезки всех петель грани (дуги — полилинией) и наибольший прогиб."""
    segs = []
    sag = 0.0
    for lp in face.loops:
        for ce in lp.coedges:
            e = ce.edge
            if e is None or e.v_start is None:
                continue
            if isinstance(e.curve, Line) or e.curve is None:
                segs.append((_copy_v(e.v_start.point), _copy_v(e.v_end.point)))
                continue
            pts, s_ = _chord_sag(e.curve.point, e.t0, e.t1, n)
            sag = max(sag, s_)
            segs += [(pts[k], pts[k + 1]) for k in range(len(pts) - 1)]
    return segs, sag


def _contour_segments(contour, plane, n=64):
    """Отрезки контура эскиза в мире (дуги — полилинией) и наибольший прогиб."""
    segs = []
    sag = 0.0
    for e, rev in zip(contour.entities, contour.reversed_flags):
        def pt(t, e=e):
            u, v = e.point(t)
            return plane.to_world(u, v)
        if hasattr(e, "r"):
            pts, s_ = _chord_sag(pt, 0.0, 1.0, n)
            sag = max(sag, s_)
        else:
            pts = [pt(0.0), pt(1.0)]
        segs += [(pts[k], pts[k + 1]) for k in range(len(pts) - 1)]
    return segs, sag


def _contour_inside_face(contour, face, plane, tol):
    """(б) Контур СТРОГО внутри плоской грани: полилиния контура отстоит от всех петель грани
    больше чем на зазор (допуск + прогибы дуг обеих полилиний — касание и пересечение не
    проскочат между точками дуги), и точка контура — внутри грани (`_point_in_trimmed_face`).
    Касание края и выход за грань — не быстрый путь (I7, раздутая грань)."""
    cseg, csag = _contour_segments(contour, plane)
    fseg, fsag = _face_loop_segments(face)
    gap = tol + csag + fsag
    for a, b in cseg:
        ta, tb = (a.x, a.y, a.z), (b.x, b.y, b.z)
        for p, q in fseg:
            x, y = _seg_seg_closest(ta, tb, (p.x, p.y, p.z), (q.x, q.y, q.z))
            if (x[0] - y[0]) ** 2 + (x[1] - y[1]) ** 2 + (x[2] - y[2]) ** 2 <= gap * gap:
                return False
    return bool(cseg) and _point_in_trimmed_face(cseg[0][0], face, tol)


def _tag_new_faces(body, before_ids, tag):
    """Пометить грани, появившиеся после операции. Теги живут ОДИН проход (§6) и лежат
    в `CadBody.tags`, не в `BFace` — по контракту provenance."""
    for f in body.brep.faces():
        if id(f) not in before_ids:
            body.tags.setdefault(id(f), set()).add(tag)


def _retag_chamfer(body, face, snap, tag):
    """Теги после фаски (ТЗ_ДИАГНОСТИКА Д3): эйлеровы шаги переиспользуют объект грани кромки под
    полоску фаски и рождают НОВЫЕ объекты под остатки — без перетэгивания тег боковины уезжал на
    конус, а остатки теряли имя (замер Д1: К1+К2). Остаток грани кромки — грань с ТОЙ ЖЕ
    поверхностью (шаги фаски раздают её новым кускам тем же объектом); грань фаски — только `tag`."""
    body.tags[id(face)] = {tag}
    for surf, tags in snap:
        if not tags:
            continue
        for f in body.brep.faces():
            if f is not face and f.surface is surf:
                body.tags.setdefault(id(f), set()).update(tags)


def _face_center(face):
    """Центр грани — среднее её вершин. Опора для координат эскиза/точек на грани."""
    # У КРУГЛОЙ грани вершина ОДНА (замкнутое ребро-окружность, v_start is v_end) и лежит на
    # ободе — среднее по вершинам дало бы точку края, и сверло уезжало бы туда.
    # Для таких граней центр берём из самой окружности.
    lp = face.outer_loop()
    if lp is not None and len(lp.coedges) == 1:
        e = lp.coedges[0].edge
        c = getattr(e, "curve", None)
        ctr = getattr(c, "center", None)
        if ctr is not None:
            return _copy_v(ctr)
    vs = [ce.start_vertex().point for lp2 in face.loops for ce in lp2.coedges]
    if not vs:
        return Vec3(0, 0, 0)
    n = float(len(vs))
    return Vec3(sum(v.x for v in vs) / n, sum(v.y for v in vs) / n,
                sum(v.z for v in vs) / n)


def _body_span(brep, direction):
    """Габарит тела вдоль направления (для сквозного сверла)."""
    hs = [(_copy_v(v.point)).dot(direction) for v in brep.all_vertices()]
    return (max(hs) - min(hs)) if hs else 1.0


class Chamfer(Feature):
    """§4.4 — равносторонняя фаска.

    Круглое ребро (кромка цилиндра/отверстия) → конус с ε-перекрытием, `difference`.
    Прямое ребро → клин (бокс по биссектрисе двугранного угла), `difference`.
    Fillet — никогда: касание = вырождение (записка по Заходу 3). Эстетика — Bevel на
    поли-этаже после `ToPoly`.
    """
    persist = ("edge", "d", "name")  # m3d: аргументы конструктора (АРХ_IO §2)

    def __init__(self, edge, d, name=None):
        Feature.__init__(self, name)
        self.edge = edge
        self.d = float(d)

    def apply(self, h, payload):
        body = self._body(payload)
        e = self._resolve_edge(body)
        c = getattr(e, "curve", None)
        # закон когерентности (АРХ_ДИАГНОСТИКА §1, ТЗ Д3): остатки граней кромки сохраняют теги
        # (а с ними имя и id), грань фаски — только свой тег. Снимок — ДО эйлеровых шагов
        snap = [(ce.loop.face.surface, set(body.tags.get(id(ce.loop.face), ()))) for ce in e.coedges]
        if isinstance(c, _CircleCurve) and e.v_start is e.v_end:
            # S4 (Fable): замкнутая кромка — ЕДИНЫЙ механизм (смещённые окружности + мост +
            # lkef + lkev), без булеана и без «стороны материала»
            face = chamfer_closed_edge(body.brep, e, float(self.d))
            _retag_chamfer(body, face, snap, "%s.face" % (self.name or "chamfer"))
            return payload
        if isinstance(c, _CircleCurve) or type(c).__name__ == "Line":
            # ОТКРЫТОЕ ребро — прямая или дуга — ОДНИМ механизмом (S6+, Fable)
            face = chamfer_open_edge(body.brep, e, float(self.d))
            _retag_chamfer(body, face, snap, "%s.face" % (self.name or "chamfer"))
            return payload
        raise UnsupportedError(
            "Chamfer: edge of type %s is not supported yet" % type(c).__name__,
            code="CHAMFER_EDGE_UNSUPPORTED",
            hint="a chamfer on a ROUND edge (cylinder, hole) is available now; straight edges — the next step")

    def _resolve_edge(self, body):
        return body.resolve_edge(self.edge)

    def _line_edge(self, body, e, payload):
        """Прямое ребро → фаска ПЯТЬЮ ЭЙЛЕРОВЫМИ ШАГАМИ (схема Fable #19), без булеана.

        Ребро e=(A,B) между гранями f1,f2. Соседние рёбра в f1: e13 (от A), e14 (от B); в f2:
        e23, e24. Итог: грань-фаска (A1,B1,B2,A2), A1 на e13, B1 на e14, A2 на e23, B2 на e24.
          1. split ×4 соседних рёбер в точках Ai/Bi;
          2. lmef в f1 между A1 и B1 → полоска strip1=(A1,A,B,B1);
          3. lmef в f2 между A2 и B2 → полоска strip2=(A2,A,B,B2);
          4. lkef(e) → strip1+strip2 сливаются в шестиугольник (A1,A,A2,B2,B,B1);
          5. lkev ×2 → A вливается в A1, B в B1 → четырёхугольник фаски (A1,A2,B2,B1).
        Бухгалтерия V+2,E+3,F+1 — χ инвариантен (проверка замкнутости схемы).
        """
        d = self.d
        A = _copy_v(e.v_start.point)
        B = _copy_v(e.v_end.point)
        L = (B - A).length()
        if L < 1e-12:
            raise UnsupportedError("Chamfer: the edge is degenerate", code="CHAMFER_EDGE_DEGENERATE",
                                   hint="the edge length is close to zero")
        if len(e.coedges) != 2:
            raise UnsupportedError(
                "Chamfer: the edge has %d coedges instead of two" % len(e.coedges),
                code="CHAMFER_EDGE_UNSUPPORTED",
                hint="a chamfer is built from the dihedral angle; the edge must be manifold")
        ce1, ce2 = e.coedges
        f1, f2 = ce1.loop.face, ce2.loop.face

        def напр(f):
            n = _face_normal_at(f, _face_center(f))
            n = n * (1.0 / n.length())
            ось = (B - A) * (1.0 / L)
            u = n.cross(ось)
            if u.length() < 1e-12:
                return None
            u = u * (1.0 / u.length())
            if (_face_center(f) - A).dot(u) < 0:
                u = u * -1.0
            return u
        u1, u2 = напр(f1), напр(f2)
        if u1 is None or u2 is None:
            raise UnsupportedError("Chamfer: the face is parallel to the edge",
                                   code="CHAMFER_EDGE_UNSUPPORTED", hint="degenerate angle")

        def соседнее(v, f, кроме):
            """Ребро грани f, инцидентное вершине v, кроме `кроме`."""
            for lp in f.loops:
                for ce in lp.coedges:
                    ed = ce.edge
                    if ed is None or ed is кроме:
                        continue
                    if ed.v_start is v or ed.v_end is v:
                        return ed
            return None
        e13 = соседнее(e.v_start, f1, e)
        e14 = соседнее(e.v_end, f1, e)
        e23 = соседнее(e.v_start, f2, e)
        e24 = соседнее(e.v_end, f2, e)
        if None in (e13, e14, e23, e24):
            raise UnsupportedError("Chamfer: not all neighbor edges found",
                                   code="CHAMFER_EDGE_UNSUPPORTED",
                                   hint="the edge must have two neighbors in each face")

        def на_ребре(ed, откуда, u):
            """Точка расщепления соседнего ребра — ПО ОПРЕДЕЛЕНИЮ: пересечение линии фаски на грани
            (параллельна e, на глубине d вглубь грани: {откуда + d·u + t·dir(e)}) с КРИВОЙ соседа.
            Прямой сосед — проекция (как раньше); ДУГА (скруглённый угол) — крест линии с
            коникой в её плоскости (S6, Fable: прежде бралась точка «вдоль u», которой на дуге нет)."""
            цель = _copy_v(откуда.point) + u * d
            c = ed.curve
            # Сосед, касательный ребру (скругление): линия фаски пересекает его дальше от
            # вершины, и плоская фаска съедает кусок скругления — это корректный результат
            # (распространение фаски ПО касательной цепочке — отдельная операция, не отказ).
            if isinstance(c, _CircleCurve):
                de = _copy_v(e.curve.direction) if hasattr(e.curve, "direction") else \
                    (_copy_v(e.v_end.point) - _copy_v(e.v_start.point))
                hits = _cross_line_conic(цель, de, c, 1e-7)
                best = None
                for (t_line, tc, p) in hits:
                    # в окне дуги и ближайшая к вершине `откуда`
                    per = 2.0 * math.pi
                    t0e, t1e = float(ed.t0), float(ed.t1)
                    tt = t0e + ((tc - t0e) % per)        # подъём в [t0, t0+2π)
                    if tt - 1e-9 <= t1e or abs(tt - per - t0e) < 1e-9:
                        dist = (p - _copy_v(откуда.point)).length()
                        if best is None or dist < best[0]:
                            best = (dist, p)
                if best is not None:
                    return best[1]
                raise UnsupportedError(
                    "Chamfer: the chamfer line does not cross the neighbor arc at vertex %s — a concave face corner (the "
                    "chamfer would need to extend past the vertex)" % (tuple(round(x, 2) for x in
                    (откуда.point.x, откуда.point.y, откуда.point.z)),),
                    code="CHAMFER_REFLEX_CORNER",
                    hint="a chamfer at a concave corner is not supported; make d smaller or pick another edge")
            # ПРЯМОЙ СОСЕД — пересечение линии фаски с ЛИНИЕЙ соседа (не проекция: для косого
            # соседа проекция даёт точку вне линии фаски, и грань фаски выходит непланарной)
            a, b = _copy_v(ed.v_start.point), _copy_v(ed.v_end.point)
            seg = b - a
            L2 = seg.dot(seg)
            if L2 < 1e-18:
                return цель
            de = _copy_v(e.curve.direction) if hasattr(e.curve, "direction") else \
                (_copy_v(e.v_end.point) - _copy_v(e.v_start.point))
            # ближайшие точки двух прямых: цель + s·de и a + t·seg
            w0 = цель - a
            aa = de.dot(de); bb = de.dot(seg); cc = seg.dot(seg); dd = de.dot(w0); ee = seg.dot(w0)
            den = aa * cc - bb * bb
            if abs(den) < 1e-12 * max(1.0, aa * cc):
                t = max(1e-4, min(1.0 - 1e-4, (цель - a).dot(seg) / L2))   # параллельны — проекция
                return a + seg * t
            t = (aa * ee - bb * dd) / den
            if not (-1e-6 <= t <= 1.0 + 1e-6):
                raise UnsupportedError(
                    "Chamfer: the chamfer line does not cross the neighbor edge at vertex %s — a concave corner or d "
                    "larger than the neighbor edge" % (tuple(round(x, 2) for x in
                    (откуда.point.x, откуда.point.y, откуда.point.z)),),
                    code="CHAMFER_REFLEX_CORNER", hint="make d smaller or pick another edge")
            t = max(1e-6, min(1.0 - 1e-6, t))
            return a + seg * t

        # ВСЕ точки — ДО первой мутации: отказ (вогнутый угол, касательная цепочка) не должен
        # оставлять тело с расщеплёнными рёбрами (S6, Fable)
        pA1 = на_ребре(e13, e.v_start, u1); pB1 = на_ребре(e14, e.v_end, u1)
        pA2 = на_ребре(e23, e.v_start, u2); pB2 = на_ребре(e24, e.v_end, u2)
        vA1 = brep_split_edge(e13, pA1)
        vB1 = brep_split_edge(e14, pB1)
        vA2 = brep_split_edge(e23, pA2)
        vB2 = brep_split_edge(e24, pB2)
        # рёбра-куски (A→A1) и (B→B1) — их убьёт lkev в шаге 5; сохраняем ССЫЛКИ сразу,
        # а не ищем по концам потом (Fable #20: после цепочки фасок концы неоднозначны)
        def ребро_между(v1, v2):
            for ed in body.brep.all_edges():
                п = {ed.v_start, ed.v_end}
                if v1 in п and v2 in п:
                    return ed
            return None
        e_AA1 = ребро_между(e.v_start, vA1)
        e_BB1 = ребро_между(e.v_end, vB1)

        def коэдж(f, v):
            for lp in f.loops:
                for ce in lp.coedges:
                    if ce.start_vertex() is v:
                        return ce
            return None
        def полоска_без_колец(f_old, f_new):
            """После lmef: полоска — та из двух, чья петля держит коэдж e; кольца (дырки грани)
            остаются у ОСТАТКА. lmef отдаёт «новую грань» по порядку аргументов — у произвольного
            контура полоской может оказаться старая грань со всеми её кольцами (круглый вырез),
            и после lkef кольцо попало бы в грань фаски."""
            strip = None
            for f_ in (f_old, f_new):
                if any(ce.edge is e for lp in f_.loops for ce in lp.coedges):
                    strip = f_
                    break
            other = f_new if strip is f_old else f_old
            for lp in list(strip.loops):
                if not lp.is_outer:
                    strip.loops.remove(lp); lp.face = other; other.loops.append(lp)
                    for ce in lp.coedges:
                        ce.loop = lp
            return strip
        # шаг 2: lmef в f1 между A1 и B1
        nf1, _e1 = lmef(коэдж(f1, vA1), коэдж(f1, vB1))
        полоска_без_колец(f1, nf1)
        # шаг 3: lmef в f2 между A2 и B2
        nf2, _e2 = lmef(коэдж(f2, vA2), коэдж(f2, vB2))
        полоска_без_колец(f2, nf2)
        # шаг 4: убить e — его коэджи теперь в разных полосках
        e_ce = e.coedges[0] if e.coedges else None
        if e_ce is None:
            raise UnsupportedError("Chamfer: the edge lost its coedges after lmef",
                                   code="CHAMFER_EDGE_UNSUPPORTED", hint="topology is broken")
        фаска = lkef(e_ce, body.brep)
        # шаг 5: влить A в A1 и B в B1 по СОХРАНЁННЫМ рёбрам
        for ed, vдохлая in ((e_AA1, e.v_start), (e_BB1, e.v_end)):
            if ed is None or not ed.coedges:
                continue
            ce_kill = ed.coedges[0]
            if ce_kill.start_vertex() is not vдохлая:
                ce_kill = ce_kill.mate if ce_kill.mate is not None else ce_kill
            lkev(ce_kill, body.brep)
        # ПЕРЕНАЗНАЧИТЬ ГЕОМЕТРИЮ (Fable #20): Эйлеровы операторы кривые/поверхности НЕ трогают.
        # После lkev рёбра (A1→A2) и (B1→B2) унаследовали старые Line, не проходящие через
        # сдвинутые вершины; грань-фаска унаследовала плоскость полоски. И то, и другое чиним.
        n = (u1 + u2)
        if n.length() > 1e-12:
            фаска.surface = PlaneSurface(origin=_copy_v(vA1.point),
                                         normal=n * (-1.0 / n.length()))
        # ТОРЦЕВОЕ РЕБРО ФАСКИ = ПЛОСКОСТЬ ФАСКИ ∩ ПОВЕРХНОСТЬ ТРЕТЬЕЙ ГРАНИ (S6, Fable): у бокса
        # третья грань плоская → прямая; у скруглённого угла — ЦИЛИНДР → эллипс (прямая на цилиндре
        # не лежит, граница грани уходила с поверхности → CSG 13/300)
        for лп in фаска.loops:
            for ce in лп.coedges:
                ed = ce.edge
                if ed is None:
                    continue
                a = _copy_v(ed.v_start.point)
                b = _copy_v(ed.v_end.point)
                third = None
                for c2 in ed.coedges:
                    if c2.loop is not None and c2.loop.face is not фаска:
                        third = c2.loop.face
                s3 = third.surface if third is not None else None
                if type(s3).__name__ in ("CylinderSurface", "ConeSurface", "SphereSurface") and фаска.surface is not None:
                    conic = None
                    try:
                        tn3 = type(s3).__name__
                        con = _plane_cylinder_conic(фаска.surface, s3) if tn3 == "CylinderSurface" \
                            else _plane_quadric_conic(фаска.surface, s3)
                        conic = _conic_to_curve(con) if con is not None else None
                    except Exception:
                        conic = None
                    if conic is not None and hasattr(conic, "param_of_point") and type(conic).__name__ != "Line":
                        ok_ = (conic.point(conic.param_of_point(a)) - a).length() < 1e-6 * max(1.0, a.length()) and \
                              (conic.point(conic.param_of_point(b)) - b).length() < 1e-6 * max(1.0, b.length())
                        if ok_:
                            ed.curve = conic
                            ed.t0 = ed.t1 = None
                            align_edge_curve(ed)
                            if float(ed.t1) - float(ed.t0) > math.pi:   # нужна КОРОТКАЯ дуга
                                rc = _reversed_curve(ed.curve)
                                if rc is not None:
                                    ed.curve = rc
                                    ed.t0 = ed.t1 = None
                                    align_edge_curve(ed)
                            continue
                ed.curve = Line(a, b - a)
                ed.t0, ed.t1 = 0.0, (b - a).length()
        # ПОЛОСКИ-ОСТАТКИ f1'/f2' после lmef остаются без поверхности (lmef её не назначает).
        # Каждая лежит в плоскости своей исходной грани — назначаем плоскость по вершинам.
        for f in body.brep.faces():
            if f.surface is not None:
                continue
            vs = [ce.start_vertex().point for lp in f.loops for ce in lp.coedges]
            if len(vs) < 3:
                continue
            nn = (vs[1] - vs[0]).cross(vs[2] - vs[0])
            for k in range(2, len(vs)):
                nn = (vs[1] - vs[0]).cross(vs[k] - vs[0])
                if nn.length() > 1e-9:
                    break
            if nn.length() > 1e-12:
                c = vs[0]
                for q in vs[1:]:
                    c = c + q
                # знак нормали наружу: от центра тела
                центр_тела = Vec3(0, 0, 0)
                cc = c * (1.0 / len(vs))
                nrm = nn * (1.0 / nn.length())
                if (cc - центр_тела).dot(nrm) < 0:
                    nrm = nrm * -1.0
                f.surface = PlaneSurface(origin=cc, normal=nrm)
        _tag_new_faces(body, set(), "%s.face" % (self.name or "chamfer"))
        return payload

class Boolean(Feature):
    """§4.5 — union/difference/intersection с другим телом.

    Другое тело вычисляется своим стеком на момент apply (передаётся готовым `CadBody`,
    `BRep` или callable без аргументов).
    """
    persist = ("other", "op", "name")  # m3d: аргументы конструктора (АРХ_IO §2)

    def __init__(self, other, op="union", name=None):
        Feature.__init__(self, name)
        self.other = other
        self.op = op

    def apply(self, h, payload):
        body = self._body(payload)
        o = self.other() if callable(self.other) else self.other
        scene_body = False
        if getattr(o, "brep", None) is None and callable(getattr(o, "body", None)) \
                and callable(getattr(o, "invalidate", None)):
            # The boolean consumes the second topology. Keep the scene body's cache intact.
            scene_body = True
            o = o._body_in(h) if callable(getattr(o, "_body_in", None)) else o.body()
        br = getattr(o, "brep", o)
        if br is None or not callable(getattr(br, "faces", None)) or not any(True for _ in br.faces()):
            raise UnsupportedError(
                "Boolean: the second body is empty or not given",
                code=CODE_BOOLEAN_TARGET_EMPTY,
                hint="pass a CadBody/BRep with built geometry or a function returning it")
        if scene_body:
            with h.scope():
                body.brep = brep_boolean(body.brep, brep_clone(br, h), op=self.op, h=h)
        else:
            body.brep = brep_boolean(body.brep, br, op=self.op, h=h)
        return payload

    def sense_tool(self, h):
        """Инструмент фичи для смысла действия (ТЗ_МЕРЫ_И_СМЫСЛ С7): у вычитания телом сцены — его меш в
        координатах тела (рендер-меш второго тела); иначе None (точнее не знаем — только `NO_EFFECT`)."""
        if self.op != "difference":
            return None
        o = self.other
        rm = getattr(o, "render_mesh", None)
        if rm is None or not callable(getattr(o, "invalidate", None)):
            return None
        o.invalidate()
        try:
            return rm(h)
        finally:
            o.invalidate()


class ToPoly(StackItem):
    """§4.6 — ЯВНОЕ понижение BODY → ниже (то же, что автоконвертер, но по воле пользователя,
    чтобы дальше гнуть меш-модификаторами)."""
    persist_set = ("enabled",)
    persist = ("name",)  # m3d: аргументы конструктора (АРХ_IO §2)

    accepts = frozenset((KIND_BODY, KIND_POLY, KIND_MESH))
    produces = None
    #: в стеке сцены понижение делает конвертер стека BODY→POLY (тот же, что автоконвертер: имена
    #: граней из тегов переходят в меш, ТЗ_ДИАГНОСТИКА Д3); `apply` ниже — для прямого вызова без
    #: сцены (`cad` не знает `scene`), он идентичность не несёт
    converts_to = KIND_POLY

    def __init__(self, name=None):
        self.name = name
        self.enabled = True
        self._rev = 0

    def apply(self, h, payload):
        if payload.kind != KIND_BODY:
            return payload                      # уже ниже — no-op, но статус ok (§10.2)
        # тесселяция делается ЗДЕСЬ, а не через CONVERTERS из scene.modifiers:
        # `cad` не имеет права знать `scene` (главный инвариант, ARCHITECTURE.md §1)
        br = payload.data
        br = getattr(br, "brep", br)
        tris = brep_tessellate(br)
        pos = _arr.array("f")
        idx = _arr.array("I")
        n = 0
        for t in tris:
            for v in t:
                pos.extend((v.x, v.y, v.z))
                idx.append(n)
                n += 1
        return Payload(KIND_MESH, Mesh(pos, n, idx, len(tris)))


class ToBody(StackItem):
    """§4.6 — ЯВНОЕ повышение POLY/MESH → BODY через `polymesh_to_brep`.

    Только плоскогранные: у сферы из 500 треугольников получилось бы тело с 500 гранями
    (ТЗ §3.4). Автоматически «вверх» стек не конвертирует НИКОГДА — только этим элементом.
    """
    persist_set = ("enabled",)
    persist = ("name",)  # m3d: аргументы конструктора (АРХ_IO §2)

    accepts = frozenset((KIND_POLY, KIND_MESH))
    produces = KIND_BODY

    def __init__(self, name=None):
        self.name = name
        self.enabled = True
        self._rev = 0

    def apply(self, h, payload):
        src = payload.data
        if isinstance(src, Mesh):                   # после ToPoly/автоконвертера — треугольники: сначала
            src = mesh_to_poly(_builder_h(h), src)  # грани-многоугольники (копланарные + одна группа)
        try:
            br = polymesh_to_brep(src)
        except Exception as e:
            raise UnsupportedError(
                "ToBody: the mesh cannot be turned into a body (%s)" % type(e).__name__,
                code=CODE_TOBODY_NOT_PLANAR,
                hint="ToBody works only for FLAT-FACED meshes; keep a curved one in the Poly domain")
        body = CadBody(br)
        # закон когерентности (ТЗ_ДИАГНОСТИКА Д3): грань тела = грань меша по порядку
        # (`polymesh_to_brep` — грань на полигон); теги из имени грани меша → то же имя и id
        ft = src.faces
        if "name" in ft:
            for k, f in enumerate(br.faces()):
                if k < len(ft):
                    t = tags_of_name(ft.value(k, "name"))
                    if t:
                        body.tags[id(f)] = set(t)
        return Payload(KIND_BODY, body)
