# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""materials.mapping — проекции координат текстур (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §22.3).

Проекция — узел графа материала уровня POINT: точка → `Coords(p, dx, dy)`, где `p` — кортеж 2 или 3
чисел, `dx`/`dy` — производные по экранным x, y (след сэмпла, §22.2) или None. Проекция читает
точку ТОЛЬКО через её протокол (`vertex_d`, `object_position`, `world_position_d`, `object_normal`,
`screen`, `view_dir_d`) — рендерер, материал и текстура о ней ничего не знают, и одна текстура
ложится любой проекцией (N + M).

Применимость объявлена у класса: `on_surface` (попадание в геометрию) и `on_miss` (промах — фон,
видимое окружение). Неприменимая проекция в графе фона — ошибка при КОМПИЛЯЦИИ (`check_points`), а
не тихий ноль в пикселе.

Общее преобразование координат любой проекции — как свиток «Coordinates» в Максе:
`p' = R·(p ⊙ tiling) + offset` (R — поворот: угол в градусах для 2D, кватернион для 3D); к
производным применяется линейная часть.
"""
import math

from ..core.errors import MalformedError, AbstractMethodError
from .graph import Node, POINT, as_node

_TWO_PI = 2.0 * math.pi


class Coords:
    """Координаты текстуры в точке и их производные по экрану (None — следа нет)."""
    __slots__ = ("p", "dx", "dy")

    def __init__(self, p, dx=None, dy=None):
        self.p = p; self.dx = dx; self.dy = dy

    def __repr__(self):
        return "Coords(%r)" % (self.p,)


class Mapping(Node):
    """База проекции. Наследник задаёт `dims`, `on_surface`, `on_miss` и `coords(point, ctx,
    inputs)` → (p, dx, dy) до общего преобразования (`inputs` — значения его входов-узлов)."""
    own_level = POINT
    dims = 2
    on_surface = True
    on_miss = False

    def __init__(self, tiling=None, offset=None, rotation=None):
        super().__init__()
        n = self.dims
        self.tiling = tuple(float(v) for v in tiling) if tiling is not None else (1.0,) * n
        self.offset = tuple(float(v) for v in offset) if offset is not None else (0.0,) * n
        self.rotation = rotation
        if len(self.tiling) != n or len(self.offset) != n:
            raise MalformedError("%s: tiling/offset — %d numbers each" % (type(self).__name__, n))
        self._lin = _linear(n, self.tiling, rotation)

    # Methods of the shading point needed in addition to the declared attribute reads.
    point_inputs = ()

    def requirements(self):
        return self.point_inputs + tuple("%s.%s" % pair for pair in self.own_reads())

    def coords(self, point, ctx, inputs):
        raise AbstractMethodError()

    def compute(self, ctx, inputs):
        point = ctx.inner
        miss = getattr(point, "is_miss", False)
        if not (self.on_miss if miss else self.on_surface):
            raise MalformedError("%s does not apply to %s" % (type(self).__name__, "a miss (background/environment)"
                                                           if miss else "a surface"))
        p, dx, dy = self.coords(point, ctx, inputs)
        L = self._lin
        off = self.offset
        p = tuple(sum(L[i][j] * p[j] for j in range(len(p))) + off[i] for i in range(len(p)))
        if dx is not None:
            dx = tuple(sum(L[i][j] * dx[j] for j in range(len(dx))) for i in range(len(dx)))
            dy = tuple(sum(L[i][j] * dy[j] for j in range(len(dy))) for i in range(len(dy)))
        return Coords(p, dx, dy)


def _linear(n, tiling, rotation):
    """Линейная часть преобразования: R·diag(tiling)."""
    if n == 2:
        a = math.radians(float(rotation or 0.0))
        c = math.cos(a); s = math.sin(a)
        R = ((c, -s), (s, c))
    else:
        if rotation is None:
            R = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
        else:
            w, x, y, z = rotation.w, rotation.x, rotation.y, rotation.z
            R = ((1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)),
                 (2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)),
                 (2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)))
    return tuple(tuple(R[i][j] * tiling[j] for j in range(n)) for i in range(n))


# ─────────────────────────────────────────────────────────────────────────────
# поверхность
# ─────────────────────────────────────────────────────────────────────────────

class UVMap(Mapping):
    """Ключ вершин с текстурными координатами (`uv`, `uv.1`, `uv.metric`, `uv.natural`, …)."""
    persist = ("channel", "tiling", "offset", "rotation")  # m3d: аргументы конструктора (АРХ_IO §2)

    def __init__(self, channel="uv", **kw):
        if not isinstance(channel, str) or not channel:
            raise MalformedError("UVMap: channel — a non-empty string")
        self.channel = channel
        Mapping.__init__(self, **kw)

    def own_reads(self):
        return (("vertex", self.channel),)

    def coords(self, point, ctx, inputs):
        vd = getattr(point, "vertex_d", None)
        if vd is not None:
            v, found, dx, dy = vd("vertex", self.channel)
        else:                                          # точка без следа (прежний resolve(u, v))
            v, found = point.attr("vertex", self.channel)
            dx = dy = None
        if not found or v is None:
            ctx.note_missing("vertex", self.channel)
            return (0.0, 0.0), None, None
        return (v[0], v[1]), (None if dx is None else (dx[0], dx[1])), \
            (None if dy is None else (dy[0], dy[1]))

    def __repr__(self):
        return "UVMap(%r)" % self.channel


def _xyz(point, space):
    if space == "object":
        return point.object_position()
    return point.world_position_d()


class XYZMap(Mapping):
    """3D-позиция точки в координатах объекта или мира (3D-процедурки на любом теле без UV)."""
    persist = ("space", "tiling", "offset", "rotation")  # m3d: аргументы конструктора (АРХ_IO §2)
    dims = 3

    def __init__(self, space="object", **kw):
        if space not in ("object", "world"):
            raise MalformedError("XYZMap: space object|world")
        self.space = space
        Mapping.__init__(self, **kw)

    @property
    def point_inputs(self):
        return ("object_position" if self.space == "object" else "world_position_d",)

    def coords(self, point, ctx, inputs):
        return _xyz(point, self.space)


_AXES = {"x": (1, 2), "y": (0, 2), "z": (0, 1)}       # ось → оставшиеся координаты (u, v)


def _canon(point, p, dx, dy):
    """Умолчание оси проекции (АРХ_ОСИ §3, §6 п.3): координаты точки → каноническая рамка («Y вверх») осей сцены
    точки (`point.axes`; нет или тождество — как есть). Знаковая перестановка — точно."""
    ax = getattr(point, "axes", None)
    if ax is None or ax.identity:
        return p, dx, dy
    return ax.inv_vector(p), (None if dx is None else ax.inv_vector(dx)), (None if dy is None else ax.inv_vector(dy))


def _check_axis(cls, axis):
    if axis is not None and axis not in _AXES:
        raise MalformedError("%s: axis x|y|z (or None — by the scene axes)" % cls)


class PlanarMap(Mapping):
    """Плоская проекция вдоль оси объекта/мира: (u, v) — две другие координаты. `axis=None` (умолчание) —
    «спереди» по осям сцены (АРХ_ОСИ: канон «z»); явная ось — буквально."""
    persist = ("axis", "space", "tiling", "offset", "rotation")  # m3d: аргументы конструктора (АРХ_IO §2)

    def __init__(self, axis=None, space="object", **kw):
        _check_axis("PlanarMap", axis)
        if space not in ("object", "world"):
            raise MalformedError("PlanarMap: axis x|y|z, space object|world")
        self.axis = axis; self.space = space
        Mapping.__init__(self, **kw)

    @property
    def point_inputs(self):
        return ("object_position" if self.space == "object" else "world_position_d",)

    def coords(self, point, ctx, inputs):
        p, dx, dy = _xyz(point, self.space)
        if self.axis is None:
            p, dx, dy = _canon(point, p, dx, dy)
        i, j = _AXES[self.axis or "z"]
        return (p[i], p[j]), (None if dx is None else (dx[i], dx[j])), \
            (None if dy is None else (dy[i], dy[j]))


class BoxMap(Mapping):
    """Кубическая проекция (как UVW Map «Box» в Максе): плоскость — по доминирующей оси
    геометрической нормали треугольника в координатах объекта."""
    persist = ("tiling", "offset", "rotation")  # m3d: аргументы конструктора (АРХ_IO §2)

    point_inputs = ('object_position', 'object_normal')

    def coords(self, point, ctx, inputs):
        n = point.object_normal()
        ax = max(range(3), key=lambda k: abs(n[k]))
        i, j = _AXES["xyz"[ax]]
        p, dx, dy = point.object_position()
        return (p[i], p[j]), (None if dx is None else (dx[i], dx[j])), \
            (None if dy is None else (dy[i], dy[j]))


def _ang_d(x, y, dx, dy):
    """Производная atan2(y, x) по экранной оси через производные x и y."""
    r2 = x * x + y * y
    if r2 == 0.0:
        return 0.0
    return (x * dy - y * dx) / r2


class CylindricalMap(Mapping):
    """Цилиндрическая проекция вокруг оси объекта: u — угол / 2π, v — высота вдоль оси. `axis=None` (умолчание)
    — вертикаль сцены (АРХ_ОСИ: канон «y»); явная ось — буквально."""
    persist = ("axis", "tiling", "offset", "rotation")  # m3d: аргументы конструктора (АРХ_IO §2)

    def __init__(self, axis=None, **kw):
        _check_axis("CylindricalMap", axis)
        self.axis = axis
        Mapping.__init__(self, **kw)

    point_inputs = ('object_position',)

    def coords(self, point, ctx, inputs):
        p, dx, dy = point.object_position()
        if self.axis is None:
            p, dx, dy = _canon(point, p, dx, dy)
        a = self.axis or "y"
        i, j = _AXES[a]
        k = "xyz".index(a)
        u = math.atan2(p[j], p[i]) / _TWO_PI + 0.5 if (p[j] != 0.0 or p[i] != 0.0) else 0.5   # на оси — как шейдер
        if dx is None:
            return (u, p[k]), None, None
        return ((u, p[k]),
                (_ang_d(p[i], p[j], dx[i], dx[j]) / _TWO_PI, dx[k]),
                (_ang_d(p[i], p[j], dy[i], dy[j]) / _TWO_PI, dy[k]))


def _sphere_uv(x, y, z):
    """Направление/точка → (долгота, широта) в [0, 1]²; ось Y — вверх, v = 1 — север."""
    rh = math.sqrt(x * x + z * z)
    # у полюса долгота любая — 0.5 (как у шейдеров: atan2(0, 0) на видеокарте D3D11 — NaN)
    u = math.atan2(x, -z) / _TWO_PI + 0.5 if rh > 0.0 else 0.5
    return u, (math.atan2(y, rh) / math.pi + 0.5 if (rh > 0.0 or y != 0.0) else 0.5)


def _sphere_uv_d(p, d):
    """Производные (долгота, широта) по экранной оси при производной точки d."""
    x, y, z = p
    rh2 = x * x + z * z
    rh = math.sqrt(rh2)
    r2 = rh2 + y * y
    if rh2 == 0.0 or r2 == 0.0:
        return (0.0, 0.0)
    du = (-z * d[0] + x * d[2]) / rh2 / _TWO_PI        # d atan2(x, −z)
    drh = (x * d[0] + z * d[2]) / rh
    dv = (rh * d[1] - y * drh) / r2 / math.pi          # d atan2(y, rh)
    return (du, dv)


class SphericalMap(Mapping):
    """Сферическая проекция точки объекта вокруг его начала координат (долгота, широта); полюс — вертикаль сцены
    (АРХ_ОСИ)."""
    persist = ("tiling", "offset", "rotation")  # m3d: аргументы конструктора (АРХ_IO §2)

    point_inputs = ('object_position',)

    def coords(self, point, ctx, inputs):
        p, dx, dy = _canon(point, *point.object_position())
        uv = _sphere_uv(*p)
        if dx is None:
            return uv, None, None
        return uv, _sphere_uv_d(p, dx), _sphere_uv_d(p, dy)


class FieldMap(Mapping):
    """Координаты — значение произвольного узла-поля (свои вычисления над ключами, прежний вход
    `Tex(..., uv=узел)`). Следа нет: производные поля граф не несёт."""
    persist = ("field", "dims", "tiling", "offset", "rotation")  # m3d: аргументы конструктора (АРХ_IO §2)
    on_miss = True

    def __init__(self, field, dims=2, **kw):
        if dims not in (2, 3):
            raise MalformedError("FieldMap: dims 2|3")
        self.dims = dims
        Mapping.__init__(self, **kw)
        self.inputs["field"] = as_node(field)

    def coords(self, point, ctx, inputs):
        v = inputs["field"]
        if v is None:
            return (0.0,) * self.dims, None, None
        if not isinstance(v, (tuple, list)):
            v = (v,)
        v = tuple(v[:self.dims]) + (0.0,) * (self.dims - len(v))
        return v, None, None


# ─────────────────────────────────────────────────────────────────────────────
# экран и направление (поверхность и/или промах)
# ─────────────────────────────────────────────────────────────────────────────

class ScreenMap(Mapping):
    """Экранная проекция: (x, y) сэмпла в долях ВЫСОТЫ кадра (клетка текстуры квадратна в
    пикселях), начало — левый верхний угол. Годится и для поверхности, и для фона."""
    persist = ("tiling", "offset", "rotation")  # m3d: аргументы конструктора (АРХ_IO §2)
    on_miss = True

    point_inputs = ('screen',)

    def coords(self, point, ctx, inputs):
        sc = point.screen()
        if sc is None:
            return (0.0, 0.0), None, None
        sx, sy, _w, hgt = sc
        k = 1.0 / hgt
        return (sx * k, sy * k), (k, 0.0), (0.0, k)


class DirectionMap(Mapping):
    """Проекция по направлению взгляда (фон, видимое окружение): `latlong` — долгота/широта
    (равнопромежуточная развёртка неба, ось Y — вверх), `direction` — само единичное направление
    (3D: шахматка/шум «на небесной сфере»). На поверхности — по направлению отражения
    [Д: «свет и камеры»]; кубическая развёртка — [Д]."""
    persist = ("kind", "tiling", "offset", "rotation")  # m3d: аргументы конструктора (АРХ_IO §2)
    on_surface = False
    on_miss = True

    def __init__(self, kind="latlong", **kw):
        if kind not in ("latlong", "direction"):
            raise MalformedError("DirectionMap: kind latlong|direction")
        self.kind = kind
        self.dims = 2 if kind == "latlong" else 3
        Mapping.__init__(self, **kw)

    point_inputs = ('view_dir_d',)

    def coords(self, point, ctx, inputs):
        d, ddx, ddy = point.view_dir_d()
        if self.kind == "direction":
            return d, ddx, ddy
        return _sphere_uv(*d), _sphere_uv_d(d, ddx), _sphere_uv_d(d, ddy)


class DirectionPoint:
    """Точка-НАПРАВЛЕНИЕ для полей над промахом (АРХ_СВЕТ_КАМЕРЫ §2.1: небо-лампа вычисляет
    окружение по направлению выборки): протокол точки промаха без экрана и без следа (производные
    нулевые — выборка сама и есть фильтр). `set(dx, dy, dz)` — единичное направление."""
    __slots__ = ("_d",)
    is_miss = True
    object = None
    face = None
    _ZERO = (0.0, 0.0, 0.0)

    def __init__(self):
        self._d = (0.0, 1.0, 0.0)

    def set(self, dx, dy, dz):
        self._d = (dx, dy, dz)
        return self

    def attr(self, table, key):
        return None, False

    def screen(self):
        return (0.5, 0.5, 1.0, 1.0)

    def view_dir(self):
        return self._d

    def view_dir_d(self):
        return (self._d, self._ZERO, self._ZERO)


def check_points(nodes, miss):
    """Проверка графа ДО рендера: все проекции применимы к виду точки (`miss` — граф фона/окружения
    вычисляется на промахах). Неприменимые — MalformedError с перечнем."""
    bad = []
    seen = set()
    stack = list(nodes)
    while stack:
        nd = stack.pop()
        if id(nd) in seen:
            continue
        seen.add(id(nd))
        if isinstance(nd, Mapping) and not (nd.on_miss if miss else nd.on_surface):
            bad.append(type(nd).__name__)
        stack.extend(nd.inputs.values())
    if bad:
        raise MalformedError("mappings do not apply to %s: %s" % ("a miss (background/environment)" if miss
                                                                else "a surface", ", ".join(sorted(bad))))
