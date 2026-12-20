# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.factory — модуль пакета micro3d (см. ARCHITECTURE.md)."""
import math
import array as _array
import contextlib as _contextlib
import warnings as _warnings
import abc as _abc
import enum as _enum
from fractions import Fraction as _Fraction
import zlib as _zlib
import struct as _struct
import base64 as _b64
import lzma as _lzma

from ..core.errors import (MalformedError, UnsupportedError)
from ..core.limits import (Homeostasis, _builder_h)
from ..core.rational import (_to_rat32 as _to_rat)
from ..mesh.shading import compact_masks, current_surface, record_surface
from ..mesh.corners import (transfer_corners, transfer_faces)
from ..mesh.boolean_exact import (_convex_patch, _poly_boolean, _poly_difference, _poly_intersection, _poly_union, _rpolys_to_polymesh)
from ..mesh.geometry import (Mesh, PolyMesh, auto_smooth, clean_mesh, compute_normals, mesh_to_poly, weld_vertices)
from .entity import (_node_kw, _scene_op, is_geometry)
from .cad_object import CADBody
from ..cad.sampling import body_geometry
from .modifiers import (AutoSmooth, ModifiedObject)
from .multi import (MultiObject)
from ..mesh.topology import require_solid
from .primitives.base import (GeneratedObject)
from .primitives.basic import (Box, Plane, Pyramid, TorusKnot)
from .primitives.hedra import (Hedra)
from .primitives.revolve import (Cistern, Cone, Cylinder, Sphere, Spindle, Torus, Tube)
from .primitives.logo import (Logo, logo_material)
from .primitives.teapot import (Teapot)
from .primitives.text import (Text)


# ── Извлечение тел ↔ полигоны (C-1.5) ─────────────────────────────────────────

def _body_to_rpolys(obj, h=None, *, source=None):
    """Send only planar convex patches to the exact clipper. Retain the source face and triangle."""
    hh = _builder_h(h)
    hh.stress()
    g = _corner_source(obj, hh)
    mesh = g.to_mesh(hh)
    hh.stress_amount((len(mesh.positions)+len(mesh.indices))/8)
    hh.charge(mesh.vertex_count*640 + mesh.triangle_count*360)
    pos = mesh.positions
    points = [tuple(_to_rat(v) for v in pos[i:i+3]) for i in range(0,len(pos),3)]
    polys = []
    compact = set()
    if isinstance(g, PolyMesh):
        for f in range(g.face_count):
            loop = [points[v] for v in g.face_vertices(f)]
            if _convex_patch(loop, hh):
                polys.append(loop)
                compact.add(f)
                if source is not None:
                    source.append((f, None, g.f_smoothing[f]))
    for t in range(mesh.triangle_count):
        f = mesh.tri_face[t] if mesh.tri_face is not None else t
        if f in compact:
            continue
        polys.append([points[v] for v in mesh.indices[3*t:3*t+3]])
        if source is not None:
            source.append((f, t, mesh.smoothing[t] if mesh.smoothing is not None else 0))
    return polys


def _contains_cad(obj, h):
    with h.descend():
        if isinstance(obj, CADBody):
            return True
        if isinstance(obj, MultiObject):
            return any(_contains_cad(child, h) for child in obj.bodies)
        if isinstance(obj, ModifiedObject):
            return _contains_cad(obj.base, h)
        return False


def _boolean(op, a, b, h):
    """Clip convex pieces, then recover attributes from their exact source patches."""
    hh = _builder_h(h)
    hh.stress()
    if _contains_cad(a, hh) or _contains_cad(b, hh):
        raise UnsupportedError("mesh Boolean needs explicit CAD conversion", code="BOOLEAN_MIXED",
                               hint="pass body.to_mesh() or use Scene.boolean for CAD history")
    a, b = _corner_source(a, hh), _corner_source(b, hh)
    for label, obj in (("left", a), ("right", b)):
        require_solid(obj, hh, "mesh Boolean " + label + " operand")
    parents = ([], [])
    left = _body_to_rpolys(a, hh, source=parents[0])
    right = _body_to_rpolys(b, hh, source=parents[1])
    origins = []
    name = {_poly_union: "union", _poly_difference: "difference", _poly_intersection: "intersection"}[op]
    fragments = _poly_boolean(name, left, right, hh, origins)
    # An original collinear corner can carry a deliberate break in UV or shading.
    original = (v for side in (left,right) for loop in side for v in loop)
    hh.charge(sum(map(len, left)) * 80 + sum(map(len, right)) * 80)
    res = _rpolys_to_polymesh(fragments, hh, origins=origins, protected=original)
    if res.face_count:
        require_solid(res, hh, "mesh Boolean result")
    else:
        return res
    lineage = [(side, *parents[side][index]) for side, index in origins]
    sources = (a, b)
    transfer_corners(hh, sources, res, parents=lineage, reverse=name == "difference")
    transfer_faces(hh, sources, res, parents=lineage)
    _inherit_masks(hh, sources, res, lineage)
    return record_surface(hh,res)


def _inherit_masks(h, sources, result, lineage):
    """Smoothing bits are local to each operand. Reuse an occupied bit only within its owner."""
    h.stress_amount(len(lineage)/8)
    used = [0, 0]
    for side, _, _, mask in lineage:
        used[side] |= mask
    compact = None
    if sum(n.bit_count() for n in used) > 32:
        compact = compact_masks(h, result, lineage)
    else:
        available = iter(1 << i for i in range(32) if not used[0] & (1 << i))
        mapping = [(1 << i, next(available)) for i in range(32) if used[1] & (1 << i)]
    analytic = result.faces.column("cad_smoothing")
    if analytic:
        current = [current_surface(h,obj) for obj in sources]
        result.faces.add("cad_smoothing", _array.array("q", analytic[1]))
        analytic = result.faces.column("cad_smoothing")
    for row, (side, face, _, mask) in enumerate(lineage):
        if compact is not None:
            value = compact[row]
        else:
            value = sum(new for old,new in mapping if mask & old) if side else mask
        result.f_smoothing[row] = value
        if analytic is not None:
            src = sources[side].faces.column("cad_smoothing")
            if not src or src[1][face] < 0:
                analytic[1][row] = -1
            elif current[side] and src[1][face] == mask:
                analytic[1][row] = value
            else:
                # The analytic normal was already invalidated by an edit before clipping.
                analytic[1][row] = 1 << 32


def _corner_source(obj, h):
    """Геометрия операнда для переноса углов: родной Mesh/PolyMesh или его триангуляция."""
    g = obj._mesh_in(h) if isinstance(obj, (GeneratedObject, ModifiedObject, MultiObject)) else obj
    if isinstance(obj, ModifiedObject):
        for diagnostic in obj._diags:
            if diagnostic.status in ("skipped", "failed"):
                raise UnsupportedError("mesh Boolean: incomplete input: %s" % diagnostic,
                                       code="BOOLEAN_INCOMPLETE_INPUT", hint=diagnostic.hint)
    return g if isinstance(g, (Mesh, PolyMesh)) else g.to_mesh(h)


def boolean_union(a, b, h=None):
    """Объединение двух тел (union) → PolyMesh. Точный plane-based булеан (CAD_ЭПИК)."""
    return _boolean(_poly_union, a, b, h)


def boolean_difference(a, b, h=None):
    """Разность a − b (вычесть b из a) → PolyMesh."""
    return _boolean(_poly_difference, a, b, h)


def boolean_intersection(a, b, h=None):
    """Пересечение a ∩ b (общий объём) → PolyMesh."""
    return _boolean(_poly_intersection, a, b, h)


def _add_box(self, size=None, width=1.0, height=1.0, depth=1.0,
             width_segs=1, height_segs=1, depth_segs=1,
             parent=None, name="box", material=None, representation=None, **trs):
    """size — кубическое удобство: задаёт сразу все три стороны.
    representation (§11): POLY (дефолт) → PolyMesh (Editable Poly); MESH → треугольный Mesh."""
    if size is not None:
        width = height = depth = float(size)
    return _add_generated(self, Box(width, height, depth,
                                    width_segs, height_segs, depth_segs,
                                    representation=representation),
                          parent, name, material, trs)


def _add_plane(self, size=None, width=1.0, depth=1.0, width_segs=1, depth_segs=1,
               parent=None, name="plane", material=None, **trs):
    """Плоскость-генератор в XZ (нормаль +Y): `size` — квадрат, иначе `width`×`depth`, сегменты.
    Поверхность открыта (проверка сцены не ждёт замкнутости)."""
    if size is not None:
        width = depth = float(size)
    return _add_generated(self, Plane(width, depth, width_segs, depth_segs),
                          parent, name, material, trs)


def _add_text(self, text="Text", font="r", size=1.0, height=0.2, segments=4,
              spacing=0.0, parent=None, name="text", material=None, family="serif", **trs):
    """Трёхмерный текст (3ds Max Text + Extrude). Шрифты — библиотека сцены (`Scene.fonts`)."""
    return _add_generated(self, Text(text, font, size, height, segments, spacing, family, self.fonts),
                          parent, name, material, trs)


def _add_teapot(self, radius=1.0, segments=8, body=True, lid=True, spout=True,
                handle=True, parent=None, name="teapot", material=None, **trs):
    """Чайник Юты (3ds Max Teapot). Части — флагами, как галочками в Максе."""
    return _add_generated(self, Teapot(radius, segments, body, lid, spout, handle),
                          parent, name, material, trs)


def _add_logo(self, size=1.0, letters=True, inner_frame=True, outer_frame=True, parent=None,
              name="logo", material=None, **trs):
    """Логотип VBD (АРХ_ЛОГОТИП.md): `size` — ширина внешней рамки, части — флагами; материал по
    умолчанию — золото Дмитрия (`logo_material()`)."""
    return _add_generated(self, Logo(size, letters, inner_frame, outer_frame), parent, name,
                          material if material is not None else logo_material(), trs)


def _add_torus_knot(self, radius=1.0, tube_radius=0.15, p=2, q=3, segments=120,
                    sides=12, parent=None, name="torus_knot", material=None, **trs):
    """Узел тора (3ds Max TorusKnot): кривая (p,q) на торе, вдоль неё протянут круг."""
    return _add_generated(self, TorusKnot(radius, tube_radius, p, q, segments, sides),
                          parent, name, material, trs)


def _add_hedra(self, kind="icosa", radius=1.0, parent=None, name="hedra",
               material=None, **trs):
    """Правильный многогранник (3ds Max Hedra): tetra/cube/octa/dodeca/icosa."""
    return _add_generated(self, Hedra(kind, radius), parent, name, material, trs)


def _add_pyramid(self, width=1.0, depth=1.0, height=1.0, top_scale=0.0,
                 width_segs=1, depth_segs=1, parent=None, name="pyramid",
                 material=None, **trs):
    """top_scale > 0 → усечённая пирамида."""
    return _add_generated(self, Pyramid(width, depth, height, top_scale,
                                        width_segs, depth_segs),
                          parent, name, material, trs)


def _add_generated(self, obj, parent, name, material, trs):
    """Положить объект-генератор в узел сцены (общая часть всех add_*) — через `Scene.add`."""
    return self.add(obj, parent, name, material, **_node_kw(trs))


def _add_sphere(self, radius=1.0, rings=16, segments=32, sector=360.0, parent=None,
                name="sphere", material=None, **trs):
    """Сфера как ОБЪЕКТ (не мешок треугольников): у неё есть радиус, её можно менять."""
    return _add_generated(self, Sphere(radius, rings, segments, sector),
                          parent, name, material, trs)


def _add_cylinder(self, radius=1.0, height=2.0, segments=32, height_segs=1,
                  sector=360.0, parent=None, name="cylinder", material=None, **trs):
    """Цилиндр-генератор (параметры живые): радиус, высота по Y, сегменты по кругу и по высоте,
    сектор в градусах (дуга — docstring `Cylinder`); `translation=`/`rotation=`/`scale=` — поза."""
    return _add_generated(self, Cylinder(radius, height, segments, height_segs, sector),
                          parent, name, material, trs)


def _add_cone(self, radius1=1.0, radius2=0.0, height=2.0, segments=32, sector=360.0,
              parent=None, name="cone", material=None, **trs):
    """radius2 = 0 → остриё; radius2 > 0 → усечённый конус (как в Максе)."""
    return _add_generated(self, Cone(radius1, radius2, height, segments, sector),
                          parent, name, material, trs)


def _add_tube(self, radius1=1.0, radius2=0.6, height=2.0, segments=32, sector=360.0,
              parent=None, name="tube", material=None, **trs):
    """Труба-генератор: внешний `radius1`, внутренний `radius2`, высота по Y, сегменты, сектор."""
    return _add_generated(self, Tube(radius1, radius2, height, segments, sector),
                          parent, name, material, trs)


def _add_torus(self, radius=1.0, tube_radius=0.3, segments=32, sides=16, sector=360.0,
               parent=None, name="torus", material=None, **trs):
    """Тор-генератор: радиус кольца, радиус трубки, сегменты по кольцу и по трубке, сектор в градусах
    (дуга сектора — от +X к −Z, docstring `Torus`)."""
    return _add_generated(self, Torus(radius, tube_radius, segments, sides, sector),
                          parent, name, material, trs)


def _add_cistern(self, radius=1.0, height=2.0, cap_height=0.5, segments=32,
                 cap_segs=6, sector=360.0, parent=None, name="cistern",
                 material=None, **trs):
    """Цистерна (3ds Max Oil Tank)."""
    return _add_generated(self, Cistern(radius, height, cap_height, segments,
                                        cap_segs, sector),
                          parent, name, material, trs)


def _add_spindle(self, radius=1.0, height=2.0, cap_height=0.7, segments=32,
                 sector=360.0, parent=None, name="spindle", material=None, **trs):
    """Шпиндель (3ds Max Spindle)."""
    return _add_generated(self, Spindle(radius, height, cap_height, segments, sector),
                          parent, name, material, trs)


def _convert_to_mesh(self, node):
    """Collapse the node to editable indexed triangles, keeping face and corner data."""
    obj = node.payload
    if isinstance(obj, Mesh):
        return node                        # уже редактируемый Mesh
    if not is_geometry(obj):
        raise UnsupportedError("%s does not provide triangles" % type(obj).__name__)
    # Draw-time splits must never become part of the editing topology.
    with self._process():
        h = self.h
        h.stress()                                     # §1 пол + §2 упорство
        mesh = obj.to_mesh(h)
    return _op_replace(self, node, mesh)


def _geom_arrays(geom):
    """Все array-буферы примитива (для учёта кортизола: релиз при смерти геометрии).
    Генератор/стек разворачиваются в кэш-меш; тип сам перечисляет свои буферы."""
    if isinstance(geom, (GeneratedObject, ModifiedObject, MultiObject)):
        geom = geom.mesh
    return geom._kernel_buffers()


def _geom_bytes(geom):
    return sum(a.itemsize * len(a) for a in _geom_arrays(geom))


def _op_replace(self, node, newmesh):
    """
    Заменить начинку узла новым мешем. Меш-операция над ГЕНЕРАТОРОМ схлопывает его
    в меш (максовский Collapse): параметры теряются, группы и нормали остаются.
    """
    old = node.payload
    if not is_geometry(old):
        raise MalformedError("mesh operation: the node does not provide triangles")
    # §16: отпустить кортизол СТАРЫХ буферов, которые новый меш НЕ переиспользует
    # (по identity — clean/compute_normals делят positions/indices со старым).
    new_arrays = list(_geom_arrays(newmesh))
    new_ids = set(id(a) for a in new_arrays)
    # A CAD cache is released as a unit by the payload transition.
    # Its mesh may still be shared with a second instance or a feature.
    old_arrays = [] if hasattr(old, "_residency") else list(_geom_arrays(old))
    old_ids = set(id(a) for a in old_arrays)
    freed = sum(a.itemsize * len(a) for a in old_arrays if id(a) not in new_ids)
    added = sum(a.itemsize * len(a) for a in new_arrays if id(a) not in old_ids)
    self.h.release(freed)
    self._live_bytes += added - freed                # §16: живая память объекта — дельта
    if self._live_bytes < 0:
        self._live_bytes = 0
    node.payload = newmesh
    node._geom_dirty = True
    return node


def _scene_weld(self, node, tolerance=1e-6):
    """Сварить совпадающие вершины меша узла (допуск `tolerance`); payload узла заменяется."""
    with self._process():
        return _op_replace(self, node, weld_vertices(self.h, node.payload, tolerance))


def _scene_to_poly(self, node, coplanar_angle_deg=1.0, weld_tol=1e-6):
    """Collapse to editable faces. Preserve analytic ownership whenever it exists."""
    with self._process():
        p = node.payload
        if isinstance(p, PolyMesh):
            return node
        if isinstance(p, CADBody):
            body = p.body(h=self.h)
            if body is not None:
                return _op_replace(self, node, body_geometry(body, self.h, poly=True))
        src = p._mesh_in(self.h) if isinstance(p, (GeneratedObject, ModifiedObject, MultiObject)) else p
        if isinstance(src, PolyMesh):
            return _op_replace(self, node, src)
        return _op_replace(self, node, mesh_to_poly(self.h, src.to_mesh(self.h),
                                                    coplanar_angle_deg, weld_tol))


def _scene_clean(self, node, area_eps=1e-12):
    """Почистить меш узла: вырожденные треугольники (площадь ≤ `area_eps`) и висячие вершины."""
    with self._process():
        return _op_replace(self, node, clean_mesh(self.h, node.payload, area_eps))


def _scene_compute_normals(self, node):
    """Пересчитать нормали меша узла по геометрии."""
    with self._process() as h:
        if not isinstance(node.payload, (Mesh, PolyMesh)):
            raise UnsupportedError("compute_normals needs editable geometry. Convert explicitly first.")
        return _op_replace(self, node, compute_normals(h, node.payload))


def _scene_auto_smooth(self, node, angle_deg=45.0):
    """Назначить группы сглаживания по углу между гранями (кнопка Auto Smooth в Максе).
    Нормали НЕ считает — их посчитает compute_normals, читая назначенные маски."""
    if not isinstance(node.payload, (Mesh, PolyMesh)):
        angle = float(angle_deg)
        if not 0 <= angle <= 180:
            raise MalformedError("auto_smooth angle must be between 0 and 180 degrees")
        p = node.payload
        if isinstance(p, ModifiedObject) and p.stack and isinstance(p.stack[-1], AutoSmooth):
            p.stack[-1].angle = angle
            p.stack[-1].enabled = True
            p.invalidate()
            return node
        return self.add_modifier(node, AutoSmooth(angle))
    return _op_replace(self, node, auto_smooth(self.h, node.payload, angle_deg))


_scene_auto_smooth = _scene_op(_scene_auto_smooth)
