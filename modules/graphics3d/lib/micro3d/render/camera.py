# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.camera — кадр камеры «мир ↔ экран» и выбор камеры рендера (АРХ_СВЕТ_КАМЕРЫ §4).

Оптика — у камеры (`scene.cameras`: матрица проекции, кадрирование — методами класса, не флагом
вида); здесь — кадр (`CameraFrame`, линейный — `ScreenFrame`), выбор камеры рендера
(`resolve_camera`: явная → активная → НЕЯВНАЯ 3/4, в сцену не добавляется) и кадрирование узла
(`frame_object` — явная операция: двигает камеру, без камеры — добавляет её в сцену)."""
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

from ..core.errors import (MalformedError, UnsupportedError, AbstractMethodError)
from ..core.limits import (_builder_h)
from ..core.linalg import (Quat, Vec3, _mat4_inverse, _mat4_mul, _transform4)
from ..scene.cameras import (Camera, PerspectiveCamera)
from ..scene.entity import (Node, SceneObject)
from ..scene.lights import (concentric_disk)

#: неявная камера по умолчанию — как вьюпорт Perspective Макса: азимут 45°, возвышение 30°
#: (камера справа-спереди-сверху, Y — вверх), кадр всей сцены (АРХ_СВЕТ_КАМЕРЫ §4)
DEFAULT_VIEW_AZIMUTH = math.radians(45.0)
DEFAULT_VIEW_ELEVATION = math.radians(30.0)
#: запас кадрирования по умолчанию (доля сверх габарита)
FRAME_MARGIN = 1.15


class Ray:
    """Луч: начало `origin` и направление `dir` (Vec3) — из `unproject` (пиксель → луч камеры)."""
    __slots__ = ("origin", "dir")

    def __init__(self, origin, direction):
        self.origin = origin
        self.dir = direction

    def __repr__(self):
        return "Ray(%r -> %r)" % (self.origin, self.dir)


def camera_matrices(camera_node, aspect):
    """Возвращает (view16, proj16) для узла-камеры; проекция — методом камеры (у нелинейной —
    отказ: у неё нет матрицы, кадр — `frame`)."""
    cam = camera_node.payload
    if not isinstance(cam, Camera):
        raise MalformedError("the node is not a camera")
    view = _mat4_inverse(camera_node.world_matrix().m)
    return view, cam.projection_matrix(aspect)


class CameraFrame:
    """
    Кадр камеры: связь «мир ↔ экран» одной камеры и одного размера кадра (АРХ_СВЕТ_КАМЕРЫ §4).
    `ray(sx, sy)` → (ox, oy, oz, dx, dy, dz), `project(x, y, z)` → (sx, sy, глубина), `linear` —
    есть ли матрица проекции `pv`. Экран: x вправо, y вниз, центр пикселя (i, j) — (i + .5, j + .5).
    Нелинейные кадры (панорама, рыбий глаз) — свои наследники (`linear = False`, без матрицы).
    """
    __slots__ = ()
    linear = False

    def project(self, x, y, z):
        raise AbstractMethodError()

    def ray(self, sx, sy):
        raise AbstractMethodError()


class ScreenFrame(CameraFrame):
    """
    ЛИНЕЙНЫЙ кадр (перспектива, ортография, сдвиг объектива): связь «мир ↔ экран» одной камеры и одного кадра (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §22.2): матрица
    проекции·вида `pv`, её обратная и размер кадра в пикселях (у рендера с сэмплами — в СЭМПЛАХ).
    Экран: x вправо, y вниз, центр пикселя (i, j) — (i + 0.5, j + 0.5). Одно определение для
    публичных `project`/`unproject` и для следа сэмпла в записи попадания (DRY).
    """
    __slots__ = ("pv", "inv", "width", "height", "lens")
    linear = True

    def __init__(self, pv, width, height, lens=None):
        self.pv = tuple(pv)
        self.inv = _mat4_inverse(self.pv)
        self.width = float(width)
        self.height = float(height)
        self.lens = lens                   # ThinLens — глубина резкости (рейкаст), None — точечная

    def covers(self, sx, sy):
        return True

    @classmethod
    def of(cls, camera_node, width, height):
        view, proj = camera_matrices(camera_node, width / float(height))
        return cls(_mat4_mul(proj, view), width, height)

    def project(self, x, y, z):
        """Мировая точка → (sx, sy, ndc_z)."""
        cx, cy, cz, cw = _transform4(self.pv, x, y, z, 1.0)
        if cw == 0.0:
            cw = 1e-12
        return ((cx / cw * 0.5 + 0.5) * self.width, (1.0 - (cy / cw * 0.5 + 0.5)) * self.height,
                cz / cw)

    def ray(self, sx, sy):
        """Точка экрана → луч (начало на ближней плоскости, направление к дальней; не нормирован).
        Годится и для перспективы, и для ортографии."""
        nx = 2.0 * sx / self.width - 1.0
        ny = 1.0 - 2.0 * sy / self.height
        inv = self.inv
        ax, ay, az, aw = _transform4(inv, nx, ny, -1.0, 1.0)
        bx, by, bz, bw = _transform4(inv, nx, ny, 1.0, 1.0)
        if aw == 0.0:
            aw = 1e-12
        if bw == 0.0:
            bw = 1e-12
        ax /= aw; ay /= aw; az /= aw
        return ax, ay, az, bx / bw - ax, by / bw - ay, bz / bw - az


class NonlinearFrame(CameraFrame):
    """Кадр НЕЛИНЕЙНОЙ камеры (панорама, рыбий глаз — АРХ_СВЕТ_КАМЕРЫ §4.1): позиция и оси узла +
    проекция камеры (`local_dir`/`local_uv`). Лучи — из позиции камеры; `project` → (sx, sy,
    РАССТОЯНИЕ); точки вне кадра (рыбий глаз за кругом) — `ray` None, `covers` False."""
    __slots__ = ("cam", "o", "R", "width", "height", "aspect", "lens")
    linear = False

    def __init__(self, camera_node, width, height):
        self.cam = camera_node.payload
        W = camera_node.world_matrix()
        self.o = W.transform_point(0.0, 0.0, 0.0)
        axes = []
        for d in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)):
            x, y, z = W.transform_dir(*d)
            n = math.sqrt(x * x + y * y + z * z) or 1.0
            axes.append((x / n, y / n, z / n))
        self.R = tuple(axes)                       # оси камеры в мире: X, Y, Z (взгляд — −Z)
        self.width = float(width)
        self.height = float(height)
        self.aspect = self.width / self.height
        self.lens = None

    def _dir(self, sx, sy):
        d = self.cam.local_dir(2.0 * sx / self.width - 1.0, 1.0 - 2.0 * sy / self.height, self.aspect)
        if d is None:
            return None
        X, Y, Z = self.R
        return (d[0] * X[0] + d[1] * Y[0] + d[2] * Z[0], d[0] * X[1] + d[1] * Y[1] + d[2] * Z[1],
                d[0] * X[2] + d[1] * Y[2] + d[2] * Z[2])

    def covers(self, sx, sy):
        return self._dir(sx, sy) is not None

    def ray(self, sx, sy):
        d = self._dir(sx, sy)
        if d is None:
            return None
        o = self.o
        return o[0], o[1], o[2], d[0], d[1], d[2]

    def project(self, x, y, z):
        o = self.o
        rx = x - o[0]; ry = y - o[1]; rz = z - o[2]
        X, Y, Z = self.R
        lx = rx * X[0] + ry * X[1] + rz * X[2]
        ly = rx * Y[0] + ry * Y[1] + rz * Y[2]
        lz = rx * Z[0] + ry * Z[1] + rz * Z[2]
        u, v = self.cam.local_uv(lx, ly, lz, self.aspect)
        return ((u + 1.0) * 0.5 * self.width, (1.0 - v) * 0.5 * self.height,
                math.sqrt(rx * rx + ry * ry + rz * rz))


class ThinLens:
    """Тонкая линза глубины резкости (АРХ_СВЕТ_КАМЕРЫ §4.1): позиция и оси камеры, радиус апертуры
    (единицы сцены) и расстояние фокуса вдоль оси взгляда. `ray(луч, u1, u2)` — луч из точки линзы
    (концентрический диск) в точку фокуса пиксельного луча."""
    __slots__ = ("o", "right", "up", "fwd", "radius", "focus")

    def __init__(self, camera_node, radius, focus):
        W = camera_node.world_matrix()
        self.o = W.transform_point(0.0, 0.0, 0.0)
        ax = []
        for d in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, -1.0)):
            x, y, z = W.transform_dir(*d)
            n = math.sqrt(x * x + y * y + z * z) or 1.0
            ax.append((x / n, y / n, z / n))
        self.right, self.up, self.fwd = ax
        self.radius = radius
        self.focus = focus

    def ray(self, ox, oy, oz, dx, dy, dz, u1, u2):
        f = self.fwd
        df = dx * f[0] + dy * f[1] + dz * f[2]
        if df <= 0.0:
            return ox, oy, oz, dx, dy, dz
        # точка фокуса: пересечение пиксельного луча с плоскостью фокуса (из позиции камеры)
        o = self.o
        t = self.focus / df
        px = o[0] + dx * t; py = o[1] + dy * t; pz = o[2] + dz * t
        s, q = concentric_disk(u1, u2)
        s *= self.radius; q *= self.radius
        r = self.right; u = self.up
        lx = o[0] + s * r[0] + q * u[0]; ly = o[1] + s * r[1] + q * u[1]; lz = o[2] + s * r[2] + q * u[2]
        ex = px - lx; ey = py - ly; ez = pz - lz
        n = math.sqrt(ex * ex + ey * ey + ez * ez) or 1.0
        return lx, ly, lz, ex / n, ey / n, ez / n


def lens_of(scene, camera_node):
    """Линза рендера или None (камера без `dof`): радиус апертуры f/(2N) в единицах сцены, фокус —
    `focus_distance` или расстояние до центра ограничивающей сферы сцены вдоль взгляда."""
    cam = camera_node.payload
    if not getattr(cam, "dof", False):
        return None
    if cam.f_number is None:
        raise MalformedError("dof=True: an aperture f_number is needed")
    radius = cam.focal_mm / 1000.0 / (2.0 * cam.f_number) / scene.unit
    focus = cam.focus_distance
    if focus is None:
        c, _r = bounding_sphere(scene)
        W = camera_node.world_matrix()
        o = W.transform_point(0.0, 0.0, 0.0)
        f = Vec3(*W.transform_dir(0.0, 0.0, -1.0)).normalized()
        focus = max((c.x - o[0]) * f.x + (c.y - o[1]) * f.y + (c.z - o[2]) * f.z, 1e-6)
    return ThinLens(camera_node, radius, focus)


def frame(camera_node, width, height):
    """Фабрика кадра камеры (АРХ_СВЕТ_КАМЕРЫ §4): линейная → `ScreenFrame`, нелинейная →
    `NonlinearFrame`."""
    cam = camera_node.payload
    if not isinstance(cam, Camera):
        raise MalformedError("the node is not a camera")
    if cam.linear:
        return ScreenFrame.of(camera_node, width, height)
    return NonlinearFrame(camera_node, width, height)


def camera_pv(camera_node, aspect):
    """Матрица проекции·вида линейной камеры или None (нелинейная — без матрицы)."""
    if not camera_node.payload.linear:
        return None
    view, proj = camera_matrices(camera_node, aspect)
    return _mat4_mul(proj, view)


def ortho_toward(pv):
    """Направление К камере у ОРТОГРАФИЧЕСКОЙ матрицы `pv` (единичное, постоянное для всего кадра)
    или None — перспектива/нелинейная (к камере — от точки к позиции камеры). Ортография ⇔ строка w
    матрицы — (0, 0, 0, w): лучи параллельны; их направление — ядро строк x и y (векторное
    произведение), знак — к уменьшению ndc z (ближе к камере)."""
    if pv is None or pv[12] != 0.0 or pv[13] != 0.0 or pv[14] != 0.0:
        return None
    ax, ay, az = pv[0], pv[1], pv[2]
    bx, by, bz = pv[4], pv[5], pv[6]
    dx = ay * bz - az * by; dy = az * bx - ax * bz; dz = ax * by - ay * bx
    ln = math.sqrt(dx * dx + dy * dy + dz * dz)
    if ln == 0.0:
        return None
    dx /= ln; dy /= ln; dz /= ln
    if pv[8] * dx + pv[9] * dy + pv[10] * dz > 0.0:
        dx = -dx; dy = -dy; dz = -dz
    return (dx, dy, dz)


def project(world_point, camera_node, width, height):
    """3D-точка мира → (sx, sy, глубина): у линейной камеры — ndc z, у нелинейной — расстояние.
    Публичная (PLAN §10½.2)."""
    x, y, z = world_point
    return frame(camera_node, width, height).project(x, y, z)


def unproject(sx, sy, camera_node, width, height):
    """Точка экрана → Ray из камеры (None — точка вне кадра нелинейной камеры). Публичная."""
    r = frame(camera_node, width, height).ray(sx, sy)
    if r is None:
        return None
    ox, oy, oz, dx, dy, dz = r
    return Ray(Vec3(ox, oy, oz), Vec3(dx, dy, dz).normalized())


def bounding_sphere(scene, node=None):
    """Грубая ограничивающая сфера (из мирового AABB). → (center Vec3, radius)."""
    bb = scene.world_aabb(node)
    if bb is None:
        return (Vec3(0.0, 0.0, 0.0), 1.0)
    (minx, miny, minz), (maxx, maxy, maxz) = bb
    cx = 0.5 * (minx + maxx); cy = 0.5 * (miny + maxy); cz = 0.5 * (minz + maxz)
    rx = maxx - cx; ry = maxy - cy; rz = maxz - cz
    r = math.sqrt(rx * rx + ry * ry + rz * rz)
    return (Vec3(cx, cy, cz), r if r > 0.0 else 1.0)


#: прикидка живых байт одной точки кадрирования (кортеж из трёх float в списке) — под кортизол
_FRAME_POINT_BYTES = 136


def _frame_points(scene, node=None, limit=20000, h=None):
    """Мировые точки геометрии (с прореживанием до `limit` на узел) — для точного кадрирования.
    Вооружена (канон §7, §16, §22): узел — капля, точки узла — кортизол ДО списка и работа
    батчем узла. Список транзитный: вызывающий отпускает `len(точек) × _FRAME_POINT_BYTES`
    (ровно заряженное — не `scope`: внутри `provide` может строить кэш геометрии сцены)."""
    h = _builder_h(h)                          # кадрирование — процесс (§8)
    roots = [node] if node is not None else [scene.root]
    pts = []
    stack = list(roots)
    while stack:
        h.stress()
        nd = stack.pop()
        stack.extend(nd.children)
        p = nd.payload
        if not (isinstance(p, SceneObject) and "positions" in p.provides()):
            continue
        arr = p.provide(["positions"], h)["positions"]
        n = len(arr) // 3
        if n == 0:
            continue
        step = max(1, n // limit)
        k = (n + step - 1) // step
        h.charge(k * _FRAME_POINT_BYTES)       # кортизол — ДО списка точек
        h.stress_amount(k / 1024.0)            # работа узла — батчем (§22)
        W = nd.world_matrix()
        for i in range(0, n, step):
            pts.append(W.transform_point(arr[i*3], arr[i*3+1], arr[i*3+2]))
    return pts


def _axes(rotation_dirs):
    fwd, right, up = (Vec3(*d).normalized() for d in rotation_dirs)
    if fwd.length() == 0.0:
        fwd = Vec3(0.0, 0.0, -1.0)
    return fwd, right, up


def fit_position(scene, node, cam, fwd, right, up, aspect, margin, fit):
    """Кадрирование: оптику и плоскости подбирает камера (`cam.fit`), здесь — точки кадрирования
    и позиция камеры вдоль её взгляда. → позиция Vec3.

    fit="tight"  — по НАСТОЯЩЕЙ ПРОЕКЦИИ геометрии (прореженные вершины): кадр плотный и точный;
    fit="box"    — по восьми углам габаритного ящика: дёшево, круглые тела — с запасом;
    fit="sphere" — по описанной сфере: от ракурса не зависит, вытянутое — почти пустой кадр."""
    if fit not in ("box", "sphere", "tight"):
        raise MalformedError("fit: tight|box|sphere")
    with scene._process() as h:
        center, r = bounding_sphere(scene, node)
        corners = None
        held = 0                                # точки кадрирования — транзитная память (§16)
        if fit == "tight":
            corners = _frame_points(scene, node, h=h) or None
            held = len(corners or ()) * _FRAME_POINT_BYTES
        if corners is None and fit in ("box", "tight"):
            bb = scene.world_aabb(node)
            if bb is not None:
                (x0, y0, z0), (x1, y1, z1) = bb
                corners = [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
        if corners:
            cs = [sum(p[k] for p in corners) / len(corners) for k in range(3)]
            center = Vec3(cs[0], cs[1], cs[2])
        try:
            d, center = cam.fit(corners, center, r, right, up, fwd, aspect, margin)
        finally:
            h.release(held)
    return Vec3(center.x - fwd.x * d, center.y - fwd.y * d, center.z - fwd.z * d)


def default_view_rotation(axes=None):
    """Поворот неявной камеры 3/4 (азимут/возвышение — `DEFAULT_VIEW_*`) в осях сцены (АРХ_ОСИ: сверху — по
    вертикали сцены)."""
    az, el = DEFAULT_VIEW_AZIMUTH, DEFAULT_VIEW_ELEVATION
    d = Vec3(-math.cos(el) * math.sin(az), -math.sin(el), -math.cos(el) * math.cos(az))
    q = Quat.look_rotation(d, Vec3(0.0, 1.0, 0.0))
    return axes.quat * q if axes is not None and not axes.identity else q


def resolve_camera(scene, camera_node, aspect):
    """Камера рендера (АРХ_СВЕТ_КАМЕРЫ §4) — одно правило для всех рендереров: явная → активная
    сцены → НЕЯВНАЯ перспективная 3/4, кадрирующая всю сцену. Неявная живёт на отдельном узле, в
    граф сцены НЕ входит (сцену не пачкаем). → узел камеры."""
    if camera_node is not None:
        if not isinstance(getattr(camera_node, "payload", None), Camera):
            raise MalformedError("camera_node: the node is not a camera")
        return camera_node
    with scene._process() as h:
        h.stress()                             # выбор камеры — операция (§1)
        nd = scene.active_camera()
    if nd is not None:
        return nd
    cam = PerspectiveCamera()
    rot = default_view_rotation(scene.axes)
    fwd, right, up = _axes((rot.rotate(Vec3(0.0, 0.0, -1.0)), rot.rotate(Vec3(1.0, 0.0, 0.0)),
                            rot.rotate(Vec3(0.0, 1.0, 0.0))))
    pos = fit_position(scene, None, cam, fwd, right, up, aspect, FRAME_MARGIN, "tight")
    return Node(scene, -1, "<default camera>", cam, pos, rot)


def frame_object(scene, node=None, camera_node=None, aspect=4.0 / 3.0, margin=FRAME_MARGIN,
                 fit="tight"):
    """
    Поставить камеру так, чтобы объект (`node`; None — вся сцена) целиком попал в кадр. ЯВНАЯ
    операция над сценой: НАПРАВЛЕНИЕ камеры не меняется — двигается позиция, оптику и плоскости
    подбирает сама камера (`Camera.fit`). Камера — `camera_node`, иначе активная; в сцене нет
    камер — добавляется перспективная с ракурсом неявной камеры (3/4). → узел камеры.
    """
    if fit not in ("box", "sphere", "tight"):
        raise MalformedError("fit: tight|box|sphere")
    if camera_node is None:
        camera_node = scene.active_camera()      # активная камера (TD-4.5)
    if camera_node is None:
        camera_node = scene.add_camera(rotation=default_view_rotation(scene.axes))
    cam = camera_node.payload
    if not isinstance(cam, Camera):
        raise MalformedError("frame_object: the node is not a camera")
    Wc = camera_node.world_matrix()
    fwd, right, up = _axes((Wc.transform_dir(0.0, 0.0, -1.0), Wc.transform_dir(1.0, 0.0, 0.0),
                            Wc.transform_dir(0.0, 1.0, 0.0)))
    pos = fit_position(scene, node, cam, fwd, right, up, aspect, margin, fit)
    scene.set_transform(camera_node, translation=pos)
    return camera_node
