# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""brep.topology — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..core.errors import CoreGapError
from ..core.limits import _Block, _builder_h
from ..core.linalg import (Vec3, _rot_axis_angle, _vec3c)


# ═════════════════════════════════════════════════════════════════════════════
# B-REP ЯДРО (BREP_ЭПИК.md). Настоящее граничное представление: топология ОТДЕЛЬНО
# от геометрии. Solid→Shell→Face→Loop→CoEdge→Edge→Vertex. mesh/poly = частный случай
# (планарные грани + линейные рёбра). Максовская часть (mesh/poly/BSP) НЕ ЗАТРАГИВАЕТСЯ.
# ═════════════════════════════════════════════════════════════════════════════

# --- B-1.1 Топология (чистая связность, геометрия по ссылке) ---

class BVertex:
    """Топологическая вершина B-rep. Геометрия — точка (Vec3) + tolerance-сфера."""
    __slots__ = ("point", "tol", "_id", "coedges")

    def __init__(self, point, tol=1e-7, vid=None):
        self.point = point if isinstance(point, Vec3) else Vec3(*point)
        self.tol = tol
        self._id = vid
        self.coedges = []          # исходящие coedge (для навигации)

    def __repr__(self):
        return "BVertex(%.4g, %.4g, %.4g)" % (self.point.x, self.point.y, self.point.z)


class BEdge:
    """
    Топологическое ребро B-rep. Геометрия — Curve (Line/Circle/Ellipse/IntersectionCurve).
    Хранит 2 вершины, диапазон параметра, p-curves (2D-образ на смежных гранях), tolerance-трубу.
    coedges — СПИСОК (radial-lite): 2=манифолд, 1=свободная кромка, >2=non-manifold стык.
    """
    __slots__ = ("curve", "v_start", "v_end", "t0", "t1", "pcurves", "tol", "flags",
                 "coedges", "_id")

    def __init__(self, curve, v_start, v_end, t0=0.0, t1=1.0, tol=1e-7, eid=None):
        self.curve = curve
        self.v_start = v_start
        self.v_end = v_end
        self.t0 = t0
        self.t1 = t1
        self.pcurves = {}          # Face → p-curve (2D-параметрический образ)
        self.tol = tol
        self.flags = set()         # {'seam', 'degenerate', ...}
        self.coedges = []          # radial-lite: список использований ребра
        self._id = eid

    def is_manifold(self):
        return len(self.coedges) == 2

    def is_free(self):
        return len(self.coedges) == 1

    def other_vertex(self, v):
        return self.v_end if v is self.v_start else self.v_start

    def __repr__(self):
        return "BEdge(%r → %r, %d coedge)" % (self.v_start, self.v_end, len(self.coedges))


class BCoEdge:
    """
    Использование ребра в конкретной петле (half-edge / co-edge / «fin»). Ориентация: совпадает
    ли обход петли с направлением кривой ребра. mate — парный coedge того же ребра. vertex —
    явная start-вершина (для Euler-операторов, GWB-стиль); если None — берётся из edge+orientation.
    edge может быть None (dangling coedge из mvfs).
    """
    __slots__ = ("edge", "orientation", "loop", "next", "prev", "mate", "vertex", "_id")

    def __init__(self, edge=None, orientation=True, ceid=None, vertex=None):
        self.edge = edge
        self.orientation = orientation    # True=FORWARD (вдоль кривой), False=REVERSED
        self.loop = None
        self.next = None
        self.prev = None
        self.mate = None                  # соседний coedge того же ребра
        self.vertex = vertex              # явная start-вершина (Euler-операторы)
        self._id = ceid

    def start_vertex(self):
        if self.vertex is not None:
            return self.vertex
        if self.edge is None:
            return None
        return self.edge.v_start if self.orientation else self.edge.v_end

    def end_vertex(self):
        # топологически: конец текущего = начало следующего в петле (если связано)
        if self.next is not None and self.next is not self:
            nv = self.next.vertex
            if nv is not None:
                return nv
        if self.mate is not None:
            mv = self.mate.vertex
            if mv is not None:
                return mv
        if self.edge is None:
            return None
        return self.edge.v_end if self.orientation else self.edge.v_start

    def __repr__(self):
        return "BCoEdge(%s%r)" % ("" if self.orientation else "~", self.edge)


class BLoop:
    """Замкнутая петля co-edge'ей — граница грани. is_outer: внешняя или дырка."""
    __slots__ = ("coedges", "is_outer", "face", "_id")

    def __init__(self, coedges=None, is_outer=True, lid=None):
        self.coedges = coedges or []
        self.is_outer = is_outer
        self.face = None
        self._id = lid
        for ce in self.coedges:
            ce.loop = self

    def vertices(self):
        return [ce.start_vertex() for ce in self.coedges]

    def __repr__(self):
        return "BLoop(%d coedge, %s)" % (len(self.coedges), "outer" if self.is_outer else "hole")


class BFace:
    """
    Грань B-rep. Геометрия — Surface (Plane/Cylinder/Sphere/Cone). loops — [внешняя]+дырки.
    orientation — согласована ли нормаль поверхности с «наружу тела».
    """
    __slots__ = ("surface", "loops", "orientation", "shell", "_id")

    def __init__(self, surface, loops=None, orientation=True, fid=None):
        self.surface = surface
        self.loops = loops or []
        self.orientation = orientation
        self.shell = None
        self._id = fid
        for lp in self.loops:
            lp.face = self

    def outer_loop(self):
        for lp in self.loops:
            if lp.is_outer:
                return lp
        return self.loops[0] if self.loops else None

    def edges(self):
        seen = []
        for lp in self.loops:
            for ce in lp.coedges:
                if ce.edge not in seen:
                    seen.append(ce.edge)
        return seen

    def __repr__(self):
        return "BFace(%s, %d loop)" % (type(self.surface).__name__, len(self.loops))


class BShell:
    """Связный набор граней. closed — замкнутая оболочка (граница тела) или открытая."""
    __slots__ = ("faces", "closed", "solid", "_id")

    def __init__(self, faces=None, closed=True, sid=None):
        self.faces = faces or []
        self.closed = closed
        self.solid = None
        self._id = sid
        for f in self.faces:
            f.shell = self

    def __repr__(self):
        return "BShell(%d faces, %s)" % (len(self.faces), "closed" if self.closed else "open")


class BSolid:
    """Тело: внешняя оболочка + полости (voids). shells[0]=внешняя."""
    __slots__ = ("shells", "_id")

    def __init__(self, shells=None, sid=None):
        self.shells = shells or []
        self._id = sid
        for sh in self.shells:
            sh.solid = self

    def outer_shell(self):
        return self.shells[0] if self.shells else None

    def faces(self):
        return [f for sh in self.shells for f in sh.faces]

    def __repr__(self):
        return "BSolid(%d shells, %d faces)" % (len(self.shells), len(self.faces()))


class BRep:
    """
    Контейнер B-rep модели (= Body/Compound). Может держать несколько solid, свободные оболочки/
    рёбра (non-manifold). Верхний объект B-rep представления тела.
    """
    __slots__ = ("solids", "_next_id", "regions", "_storage", "_construction")

    def __init__(self, solids=None):
        self.solids = solids or []
        self._next_id = 0
        self.regions = None
        self._storage = ()
        # Optional immutable input for local charts. Valid only with the
        # exact ordered boundary from which it was issued.
        self._construction = None

    def _boundary_storage(self):
        """Private topology and the immutable analytic data it references."""
        if self.regions is not None:
            return self._storage
        # The incidence list also bounds vertices, edge uses and curves.
        size = 1024 + (self._construction.size if self._construction else 0)
        for solid in self.solids:
            for shell in solid.shells:
                size += 512
                for face in shell.faces:
                    size += 1024 + sum(512 + 1536 * len(loop.coedges) for loop in face.loops)
        return (_Block(size),)

    def faces(self):
        return [f for s in self.solids for f in s.faces()]

    def all_edges(self):
        seen = []
        for f in self.faces():
            for lp in f.loops:
                for ce in lp.coedges:
                    if ce.edge is not None and ce.edge not in seen:
                        seen.append(ce.edge)
        return seen

    def all_vertices(self):
        seen = []
        for f in self.faces():
            for lp in f.loops:
                for ce in lp.coedges:
                    v = ce.start_vertex()
                    if v is not None and v not in seen:
                        seen.append(v)
        # рёбра могут нести вершины, не покрытые coedge
        for e in self.all_edges():
            for v in (e.v_start, e.v_end):
                if v is not None and v not in seen:
                    seen.append(v)
        return seen

    def euler(self):
        """(V, E, F, χ=V−E+F). Для замкнутого тела рода g: χ=2−2g."""
        V = len(self.all_vertices()); E = len(self.all_edges()); F = len(self.faces())
        return V, E, F, V - E + F

    def __repr__(self):
        V, E, F, chi = self.euler()
        return "BRep(%d solid, V=%d E=%d F=%d χ=%d)" % (len(self.solids), V, E, F, chi)


# ═════════════════════════════════════════════════════════════════════════════
# B-2.5 — EULER-ОПЕРАТОРЫ (РЕСЁРЧ_euler_операторы.md). Фундамент топологической хирургии.
# Мутировать топологию ТОЛЬКО через них — сохраняют инвариант V−E+F=2(S−H)+R по построению.
# Прямая правка указателей = источник тонких багов связности. Базис: mvfs/mev/mef/kemr.
# ═════════════════════════════════════════════════════════════════════════════

def _fwd_coedge(edge):
    """FORWARD-coedge ребра (обходит v_start→v_end). Fable: НЕ брать coedges[0] — порядок в
    списке не гарантирует ориентацию (addhe аппендит False потом True → [0] реверсный!)."""
    for ce in edge.coedges:
        if ce.orientation:
            return ce
    return None


def _rev_coedge(edge):
    """REVERSED-coedge ребра (обходит v_end→v_start)."""
    for ce in edge.coedges:
        if not ce.orientation:
            return ce
    return None


# --- B-3.4 Удаление граней + SEW (сшивка) + сборка булеана ---

#: модули, чьи объекты копирует `brep_clone` (топология и её геометрия); прочее (Vec3, числа,
#: строки) — значения, делятся как есть
_PKG = __name__.rsplit(".", 2)[0]               # имя пакета — как его загрузили (ТЗ_ОТНОСИТЕЛЬНЫЕ_ИМПОРТЫ)
_CLONE_MODULES = (_PKG + ".brep.", _PKG + ".geom.")


def _slots_of(cls):
    out = []
    for k in cls.__mro__:
        for s in k.__dict__.get("__slots__", ()):
            if s not in out:
                out.append(s)
    return out


def brep_clone(brep, h=None, *, face_map=None):
    """Глубокая копия B-rep (вершины, рёбра, коребра, петли, грани, оболочки, тела и их кривые и
    поверхности) БЕЗ рекурсии — очередью: тело любой величины (рекурсивный `deepcopy` по цепочкам
    коребро → близнец → грань упирался в предел стека). Ссылки внутри копии — на копии; Vec3 и
    числа — значения. Если передан face_map, он получает id исходных граней → новые грани."""
    hh = _builder_h(h)
    with hh.transaction():
        start = hh.live_bytes
        mapping = {} if face_map is not None else None
        root = _copy_boundary(brep, hh, mapping)
        size = hh.live_bytes - start
        # The swept graph, selected cells and proof are immutable. Remapping
        # allocates a new topology and binding, never another graph.
        root._storage = (_Block(size),) + brep._storage[1:]
        hh._retain(root._storage, prepaid=size, borrow=brep._storage[1:])
        if mapping is not None:
            face_map.update(mapping)
        return root


def _copy_boundary(brep, hh, face_map):
    hh.stress()
    hh.charge(512)
    memo = {}
    todo = []

    def own(o):
        k = id(o)
        got = memo.get(k)
        if got is not None:
            return got[1]
        hh.charge(512)                           # объект, запись memo и место в очереди
        c = object.__new__(type(o))
        memo[k] = (o, c)                        # оригинал держим: id не переиспользуется до конца
        todo.append(o)
        if face_map is not None and isinstance(o, BFace):
            hh.charge(128)
            face_map[k] = c
        return c

    def conv(v):
        t = type(v)
        if t.__module__.startswith(_CLONE_MODULES) or (brep.regions is not None and t is Vec3):
            return own(v)
        if t is list:
            hh.stress_amount(len(v) / 64)
            hh.charge(64 + len(v) * 16)
            return [conv(x) for x in v]
        if t is tuple:
            hh.stress_amount(len(v) / 64)
            hh.charge(64 + len(v) * 16)
            return tuple(conv(x) for x in v)
        if t is dict:
            hh.stress_amount(len(v) / 64)
            hh.charge(256 + len(v) * 128)
            return {conv(k): conv(x) for k, x in v.items()}
        if t is set:
            hh.stress_amount(len(v) / 64)
            hh.charge(256 + len(v) * 128)
            return {conv(x) for x in v}
        if t is _array.array:
            hh.stress_amount(len(v) / 64)
            hh.charge(128 + len(v) * v.itemsize)
            return _array.array(v.typecode, v)
        return v

    if brep.regions is not None:
        brep.regions.check(brep, hh)
    if brep._construction is not None:
        hh.charge(brep._construction.size)
    root = own(brep)
    n = 0
    while todo:
        o = todo.pop()
        n += 1
        if not (n - 1) & 255:
            hh.stress()
            hh.stress_amount(1)
        c = memo[id(o)][1]
        for s in _slots_of(type(o)):
            if o is brep and s in ("regions", "_storage"):
                continue
            if hasattr(o, s):
                value = getattr(o, s)
                if brep.regions is not None and s == "graph":
                    # Share only frozen section data. Rebind the resource context.
                    object.__setattr__(c, s, value)
                else:
                    object.__setattr__(c, s, conv(value))
    root.regions = brep.regions.remap(root, memo, hh) if brep.regions is not None else None
    return root


def brep_translate(brep, offset):
    """
    Сдвинуть B-rep тело на вектор offset СОГЛАСОВАННО (B-3.4): вершины + центры/origin кривых +
    origin поверхностей. Нужно для позиционирования тел перед булеаном (и вообще трансформаций).
    """
    if brep.regions is not None:
        raise CoreGapError("transform the implicit definition before rebuilding the boundary",
                           code="SECTION_FRAME")
    d = offset if isinstance(offset, Vec3) else Vec3(*offset)
    for v in brep.all_vertices():
        v.point = v.point + d
    # Several windows of one spatial curve can be used by different edges.
    moved = set()
    for e in brep.all_edges():
        c = e.curve
        if c is None or c in moved:
            continue
        moved.add(c)
        if hasattr(c, "center"):
            c.center = c.center + d
        if hasattr(c, "origin"):
            c.origin = c.origin + d
    seen = set()
    for f in brep.faces():
        s = f.surface
        if s is None or id(s) in seen:
            continue
        seen.add(id(s))
        if hasattr(s, "origin"):
            s.origin = s.origin + d
        if hasattr(s, "center"):
            s.center = s.center + d
    return brep


def _brep_remove_face(brep, face):
    """
    Удалить грань из тела (B-3.4, хирургия). Убрать из shell, снять coedge грани с рёбер
    (рёбра теряют использование). Осиротевшие рёбра (0 coedge) — в мусор. После удаления тело
    НЕвалидно (норма для середины булеана). Возвращает список освободившихся рёбер (1 coedge).
    """
    freed = []
    for lp in face.loops:
        for ce in lp.coedges:
            e = ce.edge
            if e is not None and ce in e.coedges:
                e.coedges.remove(ce)
                if ce.mate is not None and ce.mate.mate is ce:
                    ce.mate.mate = None
                if len(e.coedges) == 1:
                    freed.append(e)
    # убрать грань из shell
    for s in brep.solids:
        for sh in s.shells:
            if face in sh.faces:
                sh.faces.remove(face)
    return freed


def brep_rotate(brep, axis, angle):
    """
    Повернуть B-rep тело вокруг оси через начало координат СОГЛАСОВАННО (B-3.5): вершины +
    точки И направления кривых (center/origin/direction/axis/u_dir/v_dir) + поверхностей
    (origin/center/normal/axis/u_axis/v_axis). Поворот линеен → точки и направления крутятся
    одной формулой. Пара к brep_translate (произвольное позиционирование тел под булеан).
    """
    if brep.regions is not None:
        raise CoreGapError("transform the implicit definition before rebuilding the boundary",
                           code="SECTION_FRAME")
    k = _vec3c(axis)
    k = k * (1.0 / k.length())
    # A declared quarter turn is an exact signed permutation in an
    # axial frame. Do not introduce a cos(pi/2) gap between its trims.
    if math.isfinite(angle) and math.remainder(angle, math.pi/2) == 0:
        q = round(math.remainder(angle, math.tau)/(math.pi/2))
        ca, sa = ((1.,0.), (0.,1.), (-1.,0.), (0.,-1.))[q % 4]
    else:
        ca, sa = math.cos(angle), math.sin(angle)

    def rp(p):
        return _rot_axis_angle(_vec3c(p), k, ca, sa)

    for v in brep.all_vertices():
        v.point = rp(v.point)
    seen = set()
    for e in brep.all_edges():
        c = e.curve
        if c is None or id(c) in seen:
            continue
        seen.add(id(c))
        for attr in ("center", "origin", "direction", "axis", "u_dir", "v_dir"):
            if hasattr(c, attr):
                val = getattr(c, attr)
                if val is not None:
                    setattr(c, attr, rp(val))
    for f in brep.faces():
        s = f.surface
        if s is None or id(s) in seen:
            continue
        seen.add(id(s))
        for attr in ("origin", "center", "normal", "axis", "u_axis", "v_axis"):
            if hasattr(s, attr):
                val = getattr(s, attr)
                if val is not None:
                    setattr(s, attr, rp(val))
    return brep
