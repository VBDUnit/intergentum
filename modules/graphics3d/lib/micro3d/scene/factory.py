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
from ..mesh.corners import (transfer_corners, transfer_faces)
from ..mesh.boolean_exact import (_poly_difference, _poly_intersection, _poly_union, _rpolys_to_polymesh)
from ..mesh.geometry import (Mesh, PolyMesh, auto_smooth, clean_mesh, compute_normals, mesh_to_poly, weld_vertices)
from .entity import (_node_kw, _scene_op, is_geometry)
from .modifiers import (ModifiedObject)
from .multi import (MultiObject)
from .primitives.base import (GeneratedObject)
from .primitives.basic import (Box, Plane, Pyramid, TorusKnot)
from .primitives.hedra import (Hedra)
from .primitives.revolve import (Cistern, Cone, Cylinder, Sphere, Spindle, Torus, Tube)
from .primitives.logo import (Logo, logo_material)
from .primitives.teapot import (Teapot)
from .primitives.text import (Text)


# ── Извлечение тел ↔ полигоны (C-1.5) ─────────────────────────────────────────

def _body_to_rpolys(obj, h=None):
    """
    Тело (PolyMesh / Mesh / примитив / ModifiedObject) → список полигонов в ТОЧНЫХ
    Fraction-вершинах для булеана. PolyMesh — грани как есть; Mesh — треугольники.
    Координаты (float32 позиций) — кратчайшей десятичной записью в точности float32 (`_to_rat32`).
    """
    hh = _builder_h(h)
    # привести к геометрии в родном типе
    g = obj
    if isinstance(g, (GeneratedObject, ModifiedObject, MultiObject)):
        g = g.mesh
    polys = []
    if isinstance(g, PolyMesh):
        pos = g.positions
        for f in range(g.face_count):
            vs = g.face_vertices(f)
            polys.append([(_to_rat(pos[v*3]), _to_rat(pos[v*3+1]), _to_rat(pos[v*3+2]))
                          for v in vs])
    elif isinstance(g, Mesh):
        pos = g.positions; idx = g.indices
        for t in range(g.triangle_count):
            i0, i1, i2 = idx[t*3], idx[t*3+1], idx[t*3+2]
            polys.append([
                (_to_rat(pos[i0*3]), _to_rat(pos[i0*3+1]), _to_rat(pos[i0*3+2])),
                (_to_rat(pos[i1*3]), _to_rat(pos[i1*3+1]), _to_rat(pos[i1*3+2])),
                (_to_rat(pos[i2*3]), _to_rat(pos[i2*3+1]), _to_rat(pos[i2*3+2]))])
    else:
        # прочее с триангуляцией
        gg = g.provide(["triangles", "positions"], hh)
        pos = gg["positions"]; idx = gg["triangles"]
        for t in range(len(idx) // 3):
            i0, i1, i2 = idx[t*3], idx[t*3+1], idx[t*3+2]
            polys.append([
                (_to_rat(pos[i0*3]), _to_rat(pos[i0*3+1]), _to_rat(pos[i0*3+2])),
                (_to_rat(pos[i1*3]), _to_rat(pos[i1*3+1]), _to_rat(pos[i1*3+2])),
                (_to_rat(pos[i2*3]), _to_rat(pos[i2*3+1]), _to_rat(pos[i2*3+2]))])
    return polys


def _boolean(op, a, b, h):
    """Общий путь булеана мешей: точный булеан на плоскостях (дробление + классификация) → PolyMesh; ключи углов операндов
    (развёртка UV) и идентичность граней переносятся по геометрии (АРХ §22.7а, §23.2) — булеан
    несёт развёртку и id обоих (id второго операнда солятся)."""
    hh = _builder_h(h)
    res = _rpolys_to_polymesh(op(_body_to_rpolys(a, hh), _body_to_rpolys(b, hh), hh), hh)
    srcs = [_corner_source(x, hh) for x in (a, b)]
    if any(s.tri_corners.keys() for s in srcs):
        transfer_corners(hh, srcs, res)
    transfer_faces(hh, srcs, res)              # идентичность граней по геометрии (АРХ §23.2)
    return res


def _corner_source(obj, h):
    """Геометрия операнда для переноса углов: родной Mesh/PolyMesh или его триангуляция."""
    g = obj.mesh if isinstance(obj, (GeneratedObject, ModifiedObject, MultiObject)) else obj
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
    """
    «Convert To Mesh» (максовский Collapse): схлопнуть генератор в редактируемый меш,
    ПОТЕРЯВ параметры. Группы сглаживания и нормали сохраняются.
    Меш-операции (weld/clean/compute_normals/auto_smooth) делают это неявно: они
    возвращают Mesh, и узел перестаёт быть примитивом.
    """
    obj = node.payload
    if isinstance(obj, Mesh):
        return node                        # уже редактируемый Mesh
    if not is_geometry(obj):
        raise UnsupportedError("%s does not provide triangles" % type(obj).__name__)
    # объект сам схлопывается в Mesh (полиморфно). Collapse хочет нормали по группам —
    # досчитываем их поверх (VNormal), если их ещё нет. Тип не разбираем.
    # СУЩЕСТВО ПРОЦЕССА СЦЕНЫ, а не своё `Homeostasis()` (канон §8 одно существо, §17 множитель):
    # прежнее дефолтное существо игнорировало лимиты сцены — голодная сцена его не останавливала,
    # а множитель ×1000, выданный для тяжёлой честной работы, здесь терялся (честное душилось).
    with self._process():
        h = self.h
        h.stress()                                     # §1 пол + §2 упорство
        mesh = obj.to_mesh(h)
        if mesh.channel("normal") is None:
            mesh = compute_normals(h, mesh)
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
    old_arrays = list(_geom_arrays(old.mesh if isinstance(old, GeneratedObject) else old))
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
    """
    Собрать N-угольные грани из узла (Mesh→PolyMesh, P3). Генератор схлопывается в
    меш и конвертируется; уже-PolyMesh остаётся как есть. Эвристика (копланарность +
    группа) — приближение (Макс хранит грани явно; из треугольников — угадываем).
    """
    with self._process():
        p = node.payload
        if isinstance(p, PolyMesh):
            return node                    # уже poly — предусловие, не диспетч
        src = p.to_mesh(self.h)            # начинка сама схлопывается в Mesh
        return _op_replace(self, node, mesh_to_poly(self.h, src,
                                                    coplanar_angle_deg, weld_tol))


def _scene_clean(self, node, area_eps=1e-12):
    """Почистить меш узла: вырожденные треугольники (площадь ≤ `area_eps`) и висячие вершины."""
    with self._process():
        return _op_replace(self, node, clean_mesh(self.h, node.payload, area_eps))


def _scene_compute_normals(self, node):
    """Пересчитать нормали меша узла по геометрии."""
    with self._process():
        return _op_replace(self, node, compute_normals(self.h, node.payload))


def _scene_auto_smooth(self, node, angle_deg=45.0):
    """Назначить группы сглаживания по углу между гранями (кнопка Auto Smooth в Максе).
    Нормали НЕ считает — их посчитает compute_normals, читая назначенные маски."""
    return _op_replace(self, node, auto_smooth(self.h, node.payload, angle_deg))


_scene_auto_smooth = _scene_op(_scene_auto_smooth)
