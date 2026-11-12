# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""mesh.boolean_quadric — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..core.constants import (_BOOL_DIFFERENCE, _BOOL_INTERSECTION, _BOOL_UNION, _PMC_IN, _PMC_ON, _PMC_OUT)
from ..core.errors import (UnsupportedError)
from ..core.limits import (_builder_h)
from ..core.linalg import (Vec3)
from ..geom.conic import (_CONIC_EMPTY)
from ..geom.surface import (ConeSurface, CylinderSurface, PlaneSurface, SphereSurface)
from .geometry import (_polymesh_from_faces_list)
from .quadric_tess import (_circle_segs, _polymesh_to_piece, _project_to_plane2d, _split_plane_face_by_loop, _tessellate_cone_between, _tessellate_conic, _tessellate_cylinder_between, _tessellate_sphere_cap)
from .triangulate import (ear_clip)


class QFace:
    """
    Грань тела для квадрик-булеана (C-4.E): аналитическая поверхность + внешний контур-граница
    (3D-точки CCW относительно нормали наружу) + опц. параметрические границы. Тесселируется
    целиком (не пересечена) или обрезанной (split кривой). kind: 'plane'/'cylinder'/'sphere'/
    'cone' — как тесселировать.
    """
    __slots__ = ("surface", "kind", "outer3d", "z_range", "chord_tol", "cap_center")

    def __init__(self, surface, kind, outer3d=None, z_range=None, chord_tol=0.01, cap_center=None):
        self.surface = surface
        self.kind = kind
        self.outer3d = outer3d              # плоскость: контур; крышка: контур-окружность
        self.z_range = z_range              # цилиндр/конус: (z_bot, z_top) вдоль оси
        self.chord_tol = chord_tol
        self.cap_center = cap_center        # центр диска (для торцов)

    def tessellate_whole(self, h=None):
        """Тесселировать грань ЦЕЛИКОМ (не пересечена кривыми). → (positions_flat, tris_flat)."""
        hh = _builder_h(h)
        if self.kind == "plane":
            o = self.surface.origin; ua = self.surface.u_axis; va = self.surface.v_axis
            pts2d = _project_to_plane2d(self.outer3d, o, ua, va)
            _p2, tris = ear_clip(pts2d, None, hh)
            pos = _array.array("f")
            for (u, v) in _p2:
                p = o + ua * u + va * v
                pos.extend([p.x, p.y, p.z])
            return (pos, list(tris))
        if self.kind == "cylinder":
            zb, zt = self.z_range
            pm = _tessellate_cylinder_between(self.surface, zb, zt, self.chord_tol, h=hh)
            return _polymesh_to_piece(pm)
        if self.kind == "sphere":
            # вся сфера (без границ) — тесселяция как UV-сфера через 2 шапочки + пояс?
            # для булеана сфера обычно пересечена; целая — простая UV
            return _tessellate_full_sphere_piece(self.surface, self.chord_tol, hh)
        if self.kind == "cone":
            zb, zt = self.z_range
            pm = _tessellate_cone_between(self.surface, zb, zt, self.chord_tol, h=hh)
            return _polymesh_to_piece(pm)
        if self.kind == "cap":
            # торец-диск: окружность радиуса z_range[0] в плоскости surface, центр cap_center
            r = self.z_range[0]
            n = self.surface.normal
            # базис в плоскости
            seed = Vec3(1, 0, 0) if abs(n.x) < 0.9 else Vec3(0, 1, 0)
            e1 = seed - n * seed.dot(n); e1 = e1 * (1.0 / e1.length())
            e2 = n.cross(e1)
            nseg = _circle_segs(r, self.chord_tol)
            pos = _array.array("f"); ring = []
            for i in range(nseg):
                th = 2.0 * math.pi * i / nseg
                p = self.cap_center + e1 * (r * math.cos(th)) + e2 * (r * math.sin(th))
                ring.append((p.x, p.y, p.z))
            # ear_clip диска в 2D базиса
            pts2d = [((Vec3(*p) - self.cap_center).dot(e1), (Vec3(*p) - self.cap_center).dot(e2)) for p in ring]
            _p2, tris = ear_clip(pts2d, None, hh)
            outpos = _array.array("f")
            for (u, v) in _p2:
                p = self.cap_center + e1 * u + e2 * v
                outpos.extend([p.x, p.y, p.z])
            return (outpos, list(tris))
        return (_array.array("f"), [])


def _tessellate_full_sphere_piece(sph, chord_tol, h=None):
    """Целая сфера → кусок (UV через 2 шапочки от экватора). Для булеана-редко (обычно резана)."""
    cap_n = _tessellate_sphere_cap(sph, 0.0, True, chord_tol, h=h)
    cap_s = _tessellate_sphere_cap(sph, 0.0, False, chord_tol, h=h)
    pn = _polymesh_to_piece(cap_n); ps = _polymesh_to_piece(cap_s)
    # объединить (stitch сварит экватор)
    merged = _stitch_pieces([(pn[0], pn[1], False), (ps[0], ps[1], False)], h=h)
    return _polymesh_to_piece(merged)


def _body_to_qfaces(body, chord_tol=0.01):
    """
    Грани тела как QFace-набор (C-4.E). Box→6 плоскостей с контурами; Cylinder→боковина(z-диап)
    +2 торца; Sphere→1 сфера; Cone→боковина+торцы. Аналитические грани для булеана.
    """
    faces = []
    tn = getattr(body, "type_name", "")
    if tn == "box":
        hw = body.width / 2.0; hh_ = body.height / 2.0; hd = body.depth / 2.0
        # 6 граней с контурами (CCW относительно нормали наружу)
        specs = [
            ((1, 0, 0), (hw, 0, 0), [(hw, -hh_, -hd), (hw, hh_, -hd), (hw, hh_, hd), (hw, -hh_, hd)]),
            ((-1, 0, 0), (-hw, 0, 0), [(-hw, -hh_, -hd), (-hw, -hh_, hd), (-hw, hh_, hd), (-hw, hh_, -hd)]),
            ((0, 1, 0), (0, hh_, 0), [(-hw, hh_, -hd), (-hw, hh_, hd), (hw, hh_, hd), (hw, hh_, -hd)]),
            ((0, -1, 0), (0, -hh_, 0), [(-hw, -hh_, -hd), (hw, -hh_, -hd), (hw, -hh_, hd), (-hw, -hh_, hd)]),
            ((0, 0, 1), (0, 0, hd), [(-hw, -hh_, hd), (hw, -hh_, hd), (hw, hh_, hd), (-hw, hh_, hd)]),
            ((0, 0, -1), (0, 0, -hd), [(-hw, -hh_, -hd), (-hw, hh_, -hd), (hw, hh_, -hd), (hw, -hh_, -hd)]),
        ]
        for (n, o, contour) in specs:
            surf = PlaneSurface(origin=o, normal=n)
            faces.append(QFace(surf, "plane", outer3d=[Vec3(*c) for c in contour], chord_tol=chord_tol))
    elif tn == "cylinder":
        r = body.radius; hh_ = body.height / 2.0
        # боковина (ось Y, z_range по оси = высота)
        cyl = CylinderSurface(origin=(0, 0, 0), axis=(0, 1, 0), radius=r)
        faces.append(QFace(cyl, "cylinder", z_range=(-hh_, hh_), chord_tol=chord_tol))
        # 2 торца (плоскости y=±hh_, контур = окружность)
        for sgn in (1, -1):
            surf = PlaneSurface(origin=(0, sgn * hh_, 0), normal=(0, sgn, 0))
            faces.append(QFace(surf, "cap", cap_center=Vec3(0, sgn * hh_, 0), chord_tol=chord_tol,
                               z_range=(r,)))  # z_range[0]=радиус диска
    elif tn == "sphere":
        faces.append(QFace(SphereSurface(center=(0, 0, 0), radius=body.radius), "sphere", chord_tol=chord_tol))
    elif tn == "cone":
        hh_ = body.height / 2.0
        cone = ConeSurface(origin=(0, -hh_, 0), axis=(0, 1, 0), radius1=body.radius1,
                           radius2=body.radius2, height=body.height)
        faces.append(QFace(cone, "cone", z_range=(0, body.height), chord_tol=chord_tol))
        # торцы
        surf_b = PlaneSurface(origin=(0, -hh_, 0), normal=(0, -1, 0))
        faces.append(QFace(surf_b, "cap", cap_center=Vec3(0, -hh_, 0), chord_tol=chord_tol, z_range=(body.radius1,)))
        if body.radius2 > 1e-9:
            surf_t = PlaneSurface(origin=(0, hh_, 0), normal=(0, 1, 0))
            faces.append(QFace(surf_t, "cap", cap_center=Vec3(0, hh_, 0), chord_tol=chord_tol, z_range=(body.radius2,)))
    return faces


def _point_in_quadric_body(point, quadrics, tol=1e-7):
    """
    PMC (метод A, C-4.C): точка ВНУТРИ выпуклого квадрик-тела ⟺ все implicit ≤ 0 (нормали
    наружу). Возвращает _PMC_IN / _PMC_OUT / _PMC_ON. Тело — пересечение полупространств
    (Box=6 плоскостей, Cylinder=боковая+2торца, Sphere, Cone). Робастно (знаки, без ray casting).
    """
    p = point if isinstance(point, Vec3) else Vec3(*point)
    on = False
    for surf in quadrics:
        f = surf.implicit(p)
        if f > tol:
            return _PMC_OUT                           # снаружи хотя бы одного полупространства
        if abs(f) <= tol:
            on = True                                 # на границе одной из квадрик
    return _PMC_ON if on else _PMC_IN


def _classify_piece(piece, other_quadrics, tol=1e-7):
    """
    Классифицировать КУСОК грани относительно другого тела (C-4.C). Тестовая точка — центроид
    первого треугольника куска (вдали от швов). Возвращает _PMC_IN/_PMC_OUT/_PMC_ON.
    piece = (positions_flat, triangles_flat).
    """
    pos, tris = piece
    if len(tris) < 3:
        return _PMC_OUT
    # центроид первого треугольника
    a, b, c = tris[0], tris[1], tris[2]
    cx = (pos[a*3] + pos[b*3] + pos[c*3]) / 3.0
    cy = (pos[a*3+1] + pos[b*3+1] + pos[c*3+1]) / 3.0
    cz = (pos[a*3+2] + pos[b*3+2] + pos[c*3+2]) / 3.0
    return _point_in_quadric_body(Vec3(cx, cy, cz), other_quadrics, tol)


def _select_piece(piece_class, from_a, op):
    """
    Таблица отбора куска (C-4.C, ресёрч). piece_class — PMC куска относительно ДРУГОГО тела.
    from_a — кусок принадлежит телу A (иначе B). op — операция. Возвращает (keep, flip_normal).
      union:        A вне B + B вне A
      intersection: A внутри B + B внутри A
      difference A−B: A вне B (keep) + B внутри A (keep, ИНВЕРСИЯ нормали)
    """
    if op == _BOOL_UNION:
        keep = (piece_class == _PMC_OUT)
        return keep, False
    if op == _BOOL_INTERSECTION:
        keep = (piece_class == _PMC_IN)
        return keep, False
    if op == _BOOL_DIFFERENCE:
        if from_a:
            return (piece_class == _PMC_OUT), False   # часть A снаружи B — оставить
        else:
            return (piece_class == _PMC_IN), True     # часть B внутри A — оставить с инверсией
    return False, False


def _stitch_pieces(pieces, weld_digits=6, h=None):
    """
    STITCH (C-4.D): собрать watertight PolyMesh из отобранных кусков. Каждый кусок =
    (positions_flat, triangles_flat, flip_normal). Вершины СВАРИВАЮТСЯ по совпадению координат
    (weld_digits знаков) — точки швов из ОДНОЙ кривой идентичны → сшиваются в общую вершину →
    watertight. flip_normal=True разворачивает намотку (для части B в difference). Результат —
    единый PolyMesh.
    """
    hh = _builder_h(h)
    positions = _array.array("f")
    vmap = {}
    faces = []

    def gvid(x, y, z):
        key = (round(x, weld_digits), round(y, weld_digits), round(z, weld_digits))
        gi = vmap.get(key)
        if gi is None:
            gi = len(positions) // 3
            positions.extend([float(x), float(y), float(z)])
            vmap[key] = gi
        return gi

    for piece in pieces:
        pos, tris, flip = piece[0], piece[1], (piece[2] if len(piece) > 2 else False)
        for t in range(0, len(tris), 3):
            a, b, c = tris[t], tris[t+1], tris[t+2]
            ga = gvid(pos[a*3], pos[a*3+1], pos[a*3+2])
            gb = gvid(pos[b*3], pos[b*3+1], pos[b*3+2])
            gc = gvid(pos[c*3], pos[c*3+1], pos[c*3+2])
            if ga == gb or gb == gc or ga == gc:
                continue                              # вырожденный треугольник — пропуск
            if flip:
                faces.append([ga, gc, gb])            # инверсия намотки (нормаль наружу)
            else:
                faces.append([ga, gb, gc])
    return _polymesh_from_faces_list(positions, faces, hh)


def _curve_points(conic_or_lines, chord_tol=0.01):
    """Получить 3D-точки кривой (коника → тесселяция; маршевая полилиния → .lines)."""
    if conic_or_lines.lines is not None:
        return [p if isinstance(p, Vec3) else Vec3(*p) for p in conic_or_lines.lines]
    return _tessellate_conic(conic_or_lines, chord_tol)


def _face_intersection_curves(qf, other_faces, chord_tol=0.01):
    """Кривые пересечения грани qf с гранями другого тела (C-4.E). Возвращает список замкнутых
    контуров 3D-точек, лежащих в пределах грани qf."""
    curves = []
    for of in other_faces:
        try:
            conics = qf.surface.intersect(of.surface)
        except Exception:
            continue
        for cn in conics:
            if cn.kind == _CONIC_EMPTY:
                continue
            pts = _curve_points(cn, chord_tol)
            if len(pts) >= 3:
                curves.append(pts)
    return curves


def _boolean_quadric(body_a, body_b, op, chord_tol=0.01, h=None):
    """
    Квадрик-булеан (C-4.E): union/intersection/difference двух квадрик-тел. Конвейер
    intersect→split→classify→select→stitch. Аналитические грани → ГЛАДКИЙ результат («не Max»).
    Возвращает watertight PolyMesh.
    """
    hh = _builder_h(h)
    faces_a = _body_to_qfaces(body_a, chord_tol)
    faces_b = _body_to_qfaces(body_b, chord_tol)
    # всё — в КАНОНИЧЕСКОЙ рамке примитивов («Y вверх»: грани из параметров), результат — осями сцены (АРХ_ОСИ §3)
    ax_a, ax_b = getattr(body_a, "_axes", None), getattr(body_b, "_axes", None)
    ax = ax_a if ax_a is not None else ax_b
    if ax_a is not None and ax_b is not None and ax_a != ax_b:
        raise UnsupportedError("quadric boolean: the bodies are in different scene axes (%s and %s)" % (ax_a.name, ax_b.name))
    quads_a = _canon(body_a)
    quads_b = _canon(body_b)
    pieces = []

    def process(faces_self, faces_other, quads_other, from_a):
        for qf in faces_self:
            curves = _face_intersection_curves(qf, faces_other, chord_tol)
            # только плоские грани умеем резать замкнутой кривой (C-4.E MVP)
            if curves and qf.kind == "plane":
                # взять первую замкнутую кривую (окружность/эллипс) — дырка
                loop = curves[0]
                op_piece, ip_piece = _split_plane_face_by_loop(qf.surface, qf.outer3d, loop, chord_tol, hh)
                for piece in (op_piece, ip_piece):
                    cls = _classify_piece(piece, quads_other)
                    keep, flip = _select_piece(cls, from_a, op)
                    if keep:
                        pieces.append((piece[0], piece[1], flip))
            else:
                whole = qf.tessellate_whole(hh)
                if len(whole[1]) < 3:
                    continue
                cls = _classify_piece(whole, quads_other)
                keep, flip = _select_piece(cls, from_a, op)
                if keep:
                    pieces.append((whole[0], whole[1], flip))

    process(faces_a, faces_b, quads_b, True)
    process(faces_b, faces_a, quads_a, False)
    out = _stitch_pieces(pieces, h=hh)
    if ax is not None and not ax.identity:
        pos = _array.array(out.positions.typecode, out.positions)
        out = out.with_positions(ax.apply_flat(pos), hh)
    return out


def _canon(body):
    """Точные поверхности тела в канонической рамке (квадрик-примитив) — или то, что тело отдаёт."""
    q = body._canon_quadrics() if hasattr(body, "_canon_quadrics") else None
    return q if q is not None else body.to_quadrics()


def _box_cylindrical_hole(half, radius, chord_tol=0.01, h=None):
    """
    ДЕМОНСТРАЦИЯ конвейера «не Max» (C-4.3): блок 2·half кубический со СКВОЗНЫМ круглым
    отверстием радиуса radius по оси Z. Собирает watertight PolyMesh:
      - 2 грани z=±half с КРУГЛОЙ дыркой (ear_clip: квадрат-контур + окружность-дырка);
      - 4 целые боковые грани блока;
      - гладкая боковина отверстия (цилиндр, θ по сагитте — ГЛАДКОЕ круглое ребро);
      - общие вершины окружности → watertight стык грани-с-дыркой и боковины.
    Объём = (2·half)³ − π·radius²·(2·half). Демонстрирует, что весь конвейер сходится в
    гладкую деталь. Потом станет частью булеан-диспетча (Box − Cylinder).
    """
    hh = _builder_h(h)
    r = float(radius); H = float(half)
    # число сегментов окружности по сагитте (ГЛАДКОСТЬ ребра)
    ratio = 1.0 - chord_tol / r
    if ratio <= -1.0:
        n = 8
    else:
        dth = 2.0 * math.acos(max(-1.0, min(1.0, ratio)))
        n = int(math.ceil(2.0 * math.pi / dth)) if dth > 1e-9 else 512
    n = max(8, min(1024, n))
    # окружности отверстия на z=+H и z=−H (общие вершины грани и боковины)
    circ_top = [(r * math.cos(2*math.pi*i/n), r * math.sin(2*math.pi*i/n), H) for i in range(n)]
    circ_bot = [(r * math.cos(2*math.pi*i/n), r * math.sin(2*math.pi*i/n), -H) for i in range(n)]
    positions = _array.array("f")
    vindex = {}

    def vid(p):
        key = (round(p[0], 9), round(p[1], 9), round(p[2], 9))
        if key in vindex:
            return vindex[key]
        i = len(positions) // 3
        positions.extend([float(p[0]), float(p[1]), float(p[2])])
        vindex[key] = i
        return i

    faces = []
    # 4 угла квадрата грани
    sq_top = [(-H, -H, H), (H, -H, H), (H, H, H), (-H, H, H)]
    sq_bot = [(-H, -H, -H), (H, -H, -H), (H, H, -H), (-H, H, -H)]

    # грань z=+H с дыркой: ear_clip в 2D (x,y), контур квадрата + дырка окружность
    def ring_face(square, circle, znorm_up):
        contour2d = [(p[0], p[1]) for p in square]
        hole2d = [(p[0], p[1]) for p in circle]
        # ear_clip требует дырку в ПРОТИВОПОЛОЖНОЙ ориентации к контуру
        pts2d, tris = ear_clip(contour2d, [hole2d], hh)
        z = square[0][2]
        # индексы: pts2d → 3D (z фиксирован)
        local = [vid((px, py, z)) for (px, py) in pts2d]
        for t in range(0, len(tris), 3):
            a, b, c = local[tris[t]], local[tris[t+1]], local[tris[t+2]]
            if znorm_up:
                faces.append([a, b, c])
            else:
                faces.append([a, c, b])                # нормаль вниз

    ring_face(sq_top, circ_top, True)
    ring_face(sq_bot, circ_bot, False)

    # 4 боковые грани блока (целые квады, нормаль наружу)
    tv = [vid(p) for p in sq_top]
    bv = [vid(p) for p in sq_bot]
    for i in range(4):
        j = (i + 1) % 4
        faces.append([bv[i], bv[j], tv[j], tv[i]])

    # боковина отверстия: цилиндр, нормаль ВНУТРЬ (в отверстие). n квадов.
    ct = [vid(p) for p in circ_top]
    cb = [vid(p) for p in circ_bot]
    for i in range(n):
        j = (i + 1) % n
        # нормаль внутрь отверстия: порядок обхода обратный внешнему
        faces.append([cb[i], ct[i], ct[j], cb[j]])

    return _polymesh_from_faces_list(positions, faces, hh)
