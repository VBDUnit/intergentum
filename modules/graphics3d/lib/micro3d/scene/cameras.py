# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.cameras — дерево камер (АРХ_СВЕТ_КАМЕРЫ §4, ТЗ_СВЕТ_КАМЕРЫ С1).

Камера — вспомогательный объект: ОПТИКА здесь, поза — в узле (смотрит вдоль −Z узла, +Y — верх
кадра). Вид камеры — КЛАСС, а не флаг (решение Дмитрия): каждая сама знает свою проекцию
(`projection_matrix`), кадрирование (`fit`) и пиксельный сдвиг линий к себе (`bias_params`).

  Camera                 — база: near/far, физическая экспозиция (iso, shutter, f_number) или None
  ├── PerspectiveCamera  — fov_y или фокусное focal_mm на сенсоре sensor_mm (высота кадра, 24 мм у
  │                        36×24); сдвиг объектива shift_x/shift_y (доли кадра: точка на оси уходит
  │                        влево/вниз на shift·ширину/высоту — кадр сдвигается вправо/вверх);
  │                        глубина резкости dof/focus_distance (с f_number) — рендер, С4
  ├── OrthographicCamera — height: видимая высота кадра в единицах сцены
  ├── PanoramaCamera     — equirect: охват h_fov × v_fov (по умолчанию 360° × 180°)
  └── FisheyeCamera      — рыбий глаз: fov (180°), проекция equidistant | equisolid

Нелинейные камеры (`linear = False`) матрицы не имеют: их проекция — `local_dir(u, v, aspect)`
(нормированный экран, u вправо, v вверх, [−1, 1] → направление в осях камеры или None) и
`local_uv(x, y, z, aspect)` (обратно). Кадр рендера строит из них `render.camera.NonlinearFrame`.
`local_dir` есть и у линейных (перспектива — по той же матрице, ортография — ось взгляда): угол
луча пикселя к оси камеры берётся одинаково у всех (виньетка, АРХ_ПОСТПРОЦЕСС §7).

Пресеты вида (`view_rotation`) — ПОВОРОТ узла, не оптика: front/back/left/right/top/bottom и углы
изометрии iso_<x><y><z> (p/n — с какой стороны камера: iso_ppp — с +X +Y +Z), `iso` = iso_ppp.
"""
import math

from ..core.errors import MalformedError, UnsupportedError
from ..core.fmt import _fmt
from ..core.linalg import Quat, Vec3
from .entity import HelperObject

#: высота кадра 35-мм плёнки (36×24), мм
FILM_HEIGHT_MM = 24.0


def _pos(v, what, allow_zero=False):
    try:
        x = float(v)
    except (TypeError, ValueError, OverflowError):
        raise MalformedError("%s: a positive finite number" % what) from None
    if not (x > 0.0 or (allow_zero and x == 0.0)) or x == float("inf"):
        raise MalformedError("%s: a positive finite number" % what)
    return x


class Camera(HelperObject):
    """База камер: ближняя/дальняя плоскости и физическая экспозиция (все три — или ни одной)."""
    __slots__ = ("near", "far", "iso", "shutter", "f_number")
    type_name = "camera"
    #: есть ли у камеры матрица проекции (линейная проекция); нелинейные — С4
    linear = True

    def on_added(self, scene, node):
        """Первая камера сцены — активная по умолчанию (TD-4.5)."""
        if scene._active_camera is None:
            scene.set_active_camera(node)

    def __init__(self, near=0.01, far=10000.0, iso=None, shutter=None, f_number=None):
        self.near = _pos(near, "near")
        self.far = _pos(far, "far")
        if self.far <= self.near:
            raise MalformedError("far > near")
        self.iso = None if iso is None else _pos(iso, "iso")
        self.shutter = None if shutter is None else _pos(shutter, "shutter")
        self.f_number = None if f_number is None else _pos(f_number, "f_number")

    def ev100(self):
        """EV100 физической камеры: log2(N²/t) − log2(ISO/100); None — экспозиция не задана."""
        if self.iso is None or self.shutter is None or self.f_number is None:
            return None
        return math.log2(self.f_number * self.f_number / self.shutter) - math.log2(self.iso / 100.0)

    def projection_matrix(self, aspect):
        raise UnsupportedError("%s: no projection matrix (non-linear camera)" % type(self).__name__)

    def fit(self, corners, center, radius, right, up, fwd, aspect, margin):
        """Кадрировать: подобрать оптику/плоскости → (расстояние от центра, новый центр)."""
        raise UnsupportedError("%s cannot frame" % type(self).__name__)

    def bias_params(self):
        """(tan половины угла | None, видимая высота | None) — для сдвига линий к камере (TD-1)."""
        return (None, None)


class PerspectiveCamera(Camera):
    """Перспективная (физическая) камера."""
    persist = ("fov_y", "sensor_mm", "shift_x", "shift_y", "dof", "focus_distance", "near", "far", "iso", "shutter", "f_number")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("fov_y", "sensor_mm", "shift_x", "shift_y", "dof", "focus_distance")
    type_name = "camera"

    def __init__(self, fov_y=None, focal_mm=None, sensor_mm=FILM_HEIGHT_MM, shift_x=0.0, shift_y=0.0,
                 dof=False, focus_distance=None, near=0.01, far=10000.0, iso=None, shutter=None,
                 f_number=None):
        super().__init__(near, far, iso, shutter, f_number)
        self.sensor_mm = _pos(sensor_mm, "sensor_mm")
        if fov_y is not None and focal_mm is not None:
            raise MalformedError("PerspectiveCamera: fov_y OR focal_mm, not both")
        if focal_mm is not None:
            fov_y = 2.0 * math.atan(self.sensor_mm / (2.0 * _pos(focal_mm, "focal_mm")))
        self.fov_y = _pos(fov_y, "fov_y") if fov_y is not None else math.radians(50.0)
        if self.fov_y >= math.pi:
            raise MalformedError("fov_y < 180°")
        self.shift_x = float(shift_x)
        self.shift_y = float(shift_y)
        self.dof = bool(dof)
        self.focus_distance = None if focus_distance is None else _pos(focus_distance, "focus_distance")

    @property
    def focal_mm(self):
        return self.sensor_mm / (2.0 * math.tan(self.fov_y * 0.5))

    def projection_matrix(self, aspect):
        """Перспективная матрица; сдвиг объектива — off-axis (точка на оси уходит на shift·кадр)."""
        f = 1.0 / math.tan(self.fov_y * 0.5)
        n = self.near; fa = self.far
        nf = 1.0 / (n - fa)
        return (f / aspect, 0.0, 2.0 * self.shift_x, 0.0,
                0.0, f, 2.0 * self.shift_y, 0.0,
                0.0, 0.0, (fa + n) * nf, 2.0 * fa * n * nf,
                0.0, 0.0, -1.0, 0.0)

    def bias_params(self):
        return (math.tan(self.fov_y * 0.5), None)

    def local_dir(self, u, v, aspect=1.0):
        """Направление луча точки кадра (u, v ∈ [−1, 1], v — вверх) в осях камеры (взгляд −Z) — по
        той же матрице проекции (сдвиг объектива — off-axis): та же оптика, что у нелинейных."""
        f = 1.0 / math.tan(self.fov_y * 0.5)
        return ((u + 2.0 * self.shift_x) * aspect / f, (v + 2.0 * self.shift_y) / f, -1.0)

    def fit(self, corners, center, radius, right, up, fwd, aspect, margin):
        """Дистанция АНАЛИТИЧЕСКАЯ (обрезки нет): |a| ≤ (d + w)·tan → d ≥ |a|·margin/tan − w; затем
        центрирование проекции ящика (под перспективой центр ящика ≠ центр силуэта)."""
        ty = math.tan(self.fov_y * 0.5)
        tx = ty * aspect
        if corners:
            cx0, cy0, cz0 = center.x, center.y, center.z
            d = 1.0
            for _ in range(4):
                d = 0.0
                for p in corners:
                    dx = p[0] - cx0; dy = p[1] - cy0; dz = p[2] - cz0
                    a = dx*right.x + dy*right.y + dz*right.z
                    b = dx*up.x + dy*up.y + dz*up.z
                    w = dx*fwd.x + dy*fwd.y + dz*fwd.z
                    d = max(d, abs(a) * margin / tx - w, abs(b) * margin / ty - w)
                d = max(d, 1e-6)
                nx = []; ny = []
                for p in corners:
                    dx = p[0] - cx0; dy = p[1] - cy0; dz = p[2] - cz0
                    wp = d + dx*fwd.x + dy*fwd.y + dz*fwd.z
                    if wp <= 1e-9:
                        wp = 1e-9
                    nx.append((dx*right.x + dy*right.y + dz*right.z) / (wp * tx))
                    ny.append((dx*up.x + dy*up.y + dz*up.z) / (wp * ty))
                mx = 0.5 * (min(nx) + max(nx)); my = 0.5 * (min(ny) + max(ny))
                if abs(mx) < 1e-4 and abs(my) < 1e-4:
                    break
                sx = mx * tx * d; sy = my * ty * d
                cx0 += right.x * sx + up.x * sy
                cy0 += right.y * sx + up.y * sy
                cz0 += right.z * sx + up.z * sy
            center = Vec3(cx0, cy0, cz0)
            # ближняя/дальняя — по ГЛУБИНАМ углов ящика при итоговом центре (сфера после
            # центрирования уже не про те точки: ближняя по ней резала передние грани — найдено
            # Р2.1, когда сканлайн перестал рисовать ближе ближней плоскости, ≡ рейкаст)
            depths = [d + (p[0] - cx0) * fwd.x + (p[1] - cy0) * fwd.y + (p[2] - cz0) * fwd.z for p in corners]
            self.near = max(min(depths) * 0.9, d * 0.001)
            self.far = max(depths) * 1.1 + 1.0
            return d, center
        fov_x = 2.0 * math.atan(tx)
        d = max(radius / math.sin(self.fov_y * 0.5), radius / math.sin(fov_x * 0.5)) * margin
        self.near = max(d - radius, d * 0.001)
        self.far = d + 2.0 * radius + 1.0
        return d, center

    def describe(self):
        return "camera persp fov=%sdeg near=%s far=%s" % (
            _fmt(math.degrees(self.fov_y)), _fmt(self.near), _fmt(self.far))

    def __repr__(self):
        return "PerspectiveCamera(fov_y=%.4g°)" % math.degrees(self.fov_y)


class OrthographicCamera(Camera):
    """Ортографическая камера: `height` — видимая высота кадра в единицах сцены."""
    persist = ("height", "near", "far", "iso", "shutter", "f_number")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("height",)
    type_name = "camera"

    def __init__(self, height=2.0, near=0.01, far=10000.0, iso=None, shutter=None, f_number=None):
        super().__init__(near, far, iso, shutter, f_number)
        self.height = _pos(height, "height")

    def projection_matrix(self, aspect):
        top = self.height * 0.5
        right = top * aspect
        n = self.near; fa = self.far
        return (1.0 / right, 0.0, 0.0, 0.0,
                0.0, 1.0 / top, 0.0, 0.0,
                0.0, 0.0, -2.0 / (fa - n), -(fa + n) / (fa - n),
                0.0, 0.0, 0.0, 1.0)

    def local_dir(self, u, v, aspect=1.0):
        """Направление луча ортографии — ось взгляда (−Z) у любой точки кадра."""
        return (0.0, 0.0, -1.0)

    def bias_params(self):
        return (None, self.height)

    def fit(self, corners, center, radius, right, up, fwd, aspect, margin):
        if corners:
            hy = hx = 0.0
            for p in corners:
                dx = p[0] - center.x; dy = p[1] - center.y; dz = p[2] - center.z
                hx = max(hx, abs(dx*right.x + dy*right.y + dz*right.z))
                hy = max(hy, abs(dx*up.x + dy*up.y + dz*up.z))
            self.height = 2.0 * max(hy, hx / aspect) * margin or 2.0 * radius
        else:
            self.height = 2.0 * radius * margin
        d = radius * 2.0 + 1.0
        self.near = 0.001
        self.far = d + 2.0 * radius + 1.0
        return d, center

    def describe(self):
        return "camera ortho height=%s near=%s far=%s" % (_fmt(self.height), _fmt(self.near), _fmt(self.far))

    def __repr__(self):
        return "OrthographicCamera(height=%.4g)" % self.height


class PanoramaCamera(Camera):
    """Панорама equirect: долгота = u·h_fov/2 (от взгляда −Z, вправо — к +X), широта = v·v_fov/2."""
    persist = ("h_fov", "v_fov", "near", "far", "iso", "shutter", "f_number")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("h_fov", "v_fov")
    linear = False

    def __init__(self, h_fov=2.0 * math.pi, v_fov=math.pi, near=0.01, far=10000.0, iso=None,
                 shutter=None, f_number=None):
        super().__init__(near, far, iso, shutter, f_number)
        self.h_fov = _pos(h_fov, "h_fov")
        self.v_fov = _pos(v_fov, "v_fov")
        if self.h_fov > 2.0 * math.pi or self.v_fov > math.pi:
            raise MalformedError("PanoramaCamera: h_fov ≤ 360°, v_fov ≤ 180°")

    def local_dir(self, u, v, aspect=1.0):
        lon = u * self.h_fov * 0.5
        lat = v * self.v_fov * 0.5
        cl = math.cos(lat)
        return (cl * math.sin(lon), math.sin(lat), -cl * math.cos(lon))

    def local_uv(self, x, y, z, aspect=1.0):
        rh = math.sqrt(x * x + z * z)
        return (math.atan2(x, -z) / (self.h_fov * 0.5), math.atan2(y, rh) / (self.v_fov * 0.5))

    def describe(self):
        return "camera panorama %sx%sdeg" % (_fmt(math.degrees(self.h_fov)), _fmt(math.degrees(self.v_fov)))

    def __repr__(self):
        return "PanoramaCamera(%.4g°×%.4g°)" % (math.degrees(self.h_fov), math.degrees(self.v_fov))


FISHEYE_MAPPINGS = ("equidistant", "equisolid")


class FisheyeCamera(Camera):
    """Рыбий глаз: круг изображения вписан в высоту кадра (r — расстояние от центра в полувысотах:
    (u·aspect, v)); equidistant θ = r·fov/2, equisolid r = sin(θ/2)/sin(fov/4); r > 1 — луча нет."""
    persist = ("fov", "mapping", "near", "far", "iso", "shutter", "f_number")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("fov", "mapping")
    linear = False

    def __init__(self, fov=math.pi, mapping="equidistant", near=0.01, far=10000.0, iso=None,
                 shutter=None, f_number=None):
        super().__init__(near, far, iso, shutter, f_number)
        self.fov = _pos(fov, "fov")
        if self.fov > 2.0 * math.pi:
            raise MalformedError("FisheyeCamera: fov ≤ 360°")
        if mapping not in FISHEYE_MAPPINGS:
            raise MalformedError("FisheyeCamera.mapping: %s" % "|".join(FISHEYE_MAPPINGS))
        self.mapping = mapping

    def local_dir(self, u, v, aspect=1.0):
        x = u * aspect
        r = math.sqrt(x * x + v * v)
        if r > 1.0:
            return None
        if self.mapping == "equidistant":
            th = r * self.fov * 0.5
        else:
            th = 2.0 * math.asin(min(1.0, r * math.sin(self.fov * 0.25)))
        if r == 0.0:
            return (0.0, 0.0, -1.0)
        s = math.sin(th) / r
        return (x * s, v * s, -math.cos(th))

    def local_uv(self, x, y, z, aspect=1.0):
        rho = math.sqrt(x * x + y * y)
        th = math.atan2(rho, -z)
        if self.mapping == "equidistant":
            r = th / (self.fov * 0.5)
        else:
            r = math.sin(th * 0.5) / math.sin(self.fov * 0.25)
        if rho == 0.0:
            return (0.0, 0.0)
        return (x / rho * r / aspect, y / rho * r)

    def describe(self):
        return "camera fisheye %sdeg %s" % (_fmt(math.degrees(self.fov)), self.mapping)

    def __repr__(self):
        return "FisheyeCamera(%.4g°, %s)" % (math.degrees(self.fov), self.mapping)


# ─────────────────────────────────────────────────────────────────────────────
# Пресеты вида: поворот узла камеры (взгляд по −Z, верх кадра +Y)
# ─────────────────────────────────────────────────────────────────────────────

_SIDES = {
    "front": ((0.0, 0.0, -1.0), (0.0, 1.0, 0.0)),
    "back": ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0)),
    "left": ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),        # камера слева (−X), смотрит в +X
    "right": ((-1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
    "top": ((0.0, -1.0, 0.0), (0.0, 0.0, -1.0)),       # сверху; верх кадра — −Z мира (как у Макса)
    "bottom": ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
}
#: имена углов изометрии: с какой стороны по X, Y, Z стоит камера
CORNER_VIEWS = tuple("iso_%s%s%s" % (a, b, c) for b in "pn" for a in "pn" for c in "pn")
SIDE_VIEWS = tuple(_SIDES)


def _canon_view(name, axes):
    """Имя пресета в КАНОНИЧЕСКОЙ рамке (АРХ_ОСИ §3): стороны и `iso` — направления (то же имя), углы `iso_pnp` —
    координаты (сторона камеры по X, Y, Z буквально) → угол канона со знаками R⁻¹·s."""
    if axes is None or axes.identity or name not in CORNER_VIEWS:
        return name
    s = axes.inv_vector(tuple(1.0 if ch == "p" else -1.0 for ch in name[4:]))
    return "iso_" + "".join("p" if v > 0 else "n" for v in s)


def view_direction(name, axes=None):
    """Направление взгляда пресета (единичный кортеж) в осях сцены `axes` (None — канон «Y вверх»): стороны и
    `iso` идут за вертикалью (`top` смотрит вниз), углы `iso_pnp` — буквально (АРХ_ОСИ §0)."""
    if axes is not None and not axes.identity:
        return axes.vector(view_direction(_canon_view(name, axes)))
    if name in _SIDES:
        return _SIDES[name][0]
    if name == "iso":
        name = "iso_ppp"
    if name in CORNER_VIEWS:
        s = [1.0 if ch == "p" else -1.0 for ch in name[4:]]
        k = -1.0 / math.sqrt(3.0)
        return (s[0] * k, s[1] * k, s[2] * k)
    raise MalformedError("view: %s, iso or %s" % ("/".join(SIDE_VIEWS), "/".join(CORNER_VIEWS)))


def view_rotation(name, axes=None):
    """Поворот узла камеры для пресета вида (АРХ_СВЕТ_КАМЕРЫ §4) в осях сцены `axes` → Quat: верх кадра —
    вертикаль сцены (у `top`/`bottom` — как у Макса)."""
    if axes is not None and not axes.identity:
        return axes.quat * view_rotation(_canon_view(name, axes))
    d = view_direction(name)
    up = _SIDES[name][1] if name in _SIDES else (0.0, 1.0, 0.0)
    return Quat.look_rotation(Vec3(*d), Vec3(*up))
