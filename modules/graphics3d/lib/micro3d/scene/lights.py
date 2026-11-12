# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.lights — дерево света и его запечённые записи (АРХ_СВЕТ_КАМЕРЫ §2, §2.1; ТЗ С2).

Лампа — вспомогательный объект: что светит и как сильно — здесь, поза — в узле (светит вдоль −Z
узла). Вид лампы — КЛАСС, не флаг (решение Дмитрия); каждая сама запекает себя в запись пакета
(`bake`), запись сама знает свою выборку (`sample`) и мощность (`power`).

  Light               — база: цвет, яркость СО ЗНАКОМ (отрицательная — пасхалка), вкл., тени
  │                     (пожелание), число выборок, связи include/exclude (узлы)
  ├── PointLight      — точка: сила света I, кд; 1/d² в метрах (`Scene.unit`); `lumens=` (Φ/4π)
  │   └── SpotLight   — конус из точки: cone_inner/cone_outer (ПОЛУуглы), профиль t²; `lumens=`
  ├── DirectionalLight — параллельные лучи: освещённость E, лк; `beam_radius` — цилиндр пучка
  │                     (∞ — солнце); `angular_diameter` — мягкость тени (С3)
  ├── AreaLight       — rect(width, height) | disk(radius) | sphere(radius): яркость L, нит;
  │                     излучает вдоль −Z (сфера — наружу), `two_sided`; `lumens=` (Φ/(π·A·unit²))
  └── SkyLight        — купол неба: окружение рендера (value=None) или своё `Environment`

Записи: точечные и направленная — ДЕЛЬТА (`delta = True`): интегратор считает их аналитически,
прежним кодом и с прежними полями → прежние кадры бит-в-бит. Площадные и небо — выборкой:
`sample(px, py, pz, nx, ny, nz, u1, u2) → (lx, ly, lz, расстояние, wr, wg, wb) | None`, вклад
выборки = лепестки(l) · (wr, wg, wb) · (n·l); вес уже включает 1/N и геометрию источника.
Выборка детерминирована: R2 со сдвигом от хеша (зерно точки затенения, номер лампы) — `r2_shift`.
"""
import math

from ..core.errors import MalformedError, AbstractMethodError, UsageError
from ..core.fmt import _fmt
from ..core.linalg import Vec3
from ..materials.environment import Environment
from ..materials.graph import CompiledField, Const, Mul
from ..materials.mapping import DirectionPoint
from .entity import HelperObject, Node

_INF = float("inf")
_TWO_PI = 2.0 * math.pi
_FOUR_PI = 4.0 * math.pi

#: число выборок площадной лампы, неба и светящегося меша, если ни лампа, ни рендер его не задали
#: (решение Дмитрия 2026-11-03: 16 → 6 — финал комнаты S3 в 5–6 раз быстрее, на глаз почти как 16)
DEFAULT_LIGHT_SAMPLES = 6

#: коды видов записи (первое поле; точечные — прежние коды кортежа интегратора)
LK_DIR, LK_POINT, LK_SPOT, LK_AREA, LK_SKY = 0, 1, 2, 3, 4

#: дефолтные источники (когда в сцене нет ни одной ВКЛЮЧЁННОЙ лампы, небо не считается) — как
#: в 3ds Max. Направления — К источнику.
DEFAULT_LIGHT_DIRS = (
    (-0.5, 0.8, 0.6),      # слева-сверху-спереди (основной)
    (0.4, -0.6, -0.3),     # снизу-справа-сзади (подсветка)
)
#: освещённость дефолтных ламп, лк: белый Ламберт лицом к ключевой читается как 0.9 (ШАГ1 §3)
DEFAULT_LIGHT_INTENSITY = (math.pi * 0.9, math.pi * 0.35)


# ─────────────────────────────────────────────────────────────────────────────
# Детерминированная выборка (АРХ §2.1, §3): R2 + сдвиг Крэнли–Паттерсона от хеша
# ─────────────────────────────────────────────────────────────────────────────

#: R2 — низкодисперсная последовательность на пластическом числе g: шаги 1/g и 1/g²
R2_A1 = 0.7548776662466927
R2_A2 = 0.5698402909980532
_M32 = 0xFFFFFFFF
_GOLD32 = 0x9E3779B1          # ⌊2³²/φ⌋ — мультипликативное хеширование (Кнут)


def hash32(a, b):
    """Целый хеш пары (32 бита): мультипликативное перемешивание золотым сечением со сдвигами."""
    x = (a & _M32) * _GOLD32 & _M32
    x ^= x >> 15
    x = ((x + (b & _M32)) & _M32) * _GOLD32 & _M32
    x ^= x >> 13
    x = x * _GOLD32 & _M32
    x ^= x >> 16
    return x


def r2_shift(seed, light_index):
    """Сдвиг Крэнли–Паттерсона (r1, r2) ∈ [0, 1)² для (зерно точки, номер лампы)."""
    return (hash32(seed, 2 * light_index + 1) / 4294967296.0,
            hash32(seed, 2 * light_index + 2) / 4294967296.0)


def concentric_disk(u1, u2):
    """Квадрат [0, 1)² → единичный диск с сохранением площади (концентрическое отображение Ширли):
    равномерная выборка диска без отказов. Одно место — площадная лампа, линза DOF."""
    a = 2.0 * u1 - 1.0; b = 2.0 * u2 - 1.0
    if a == 0.0 and b == 0.0:
        return 0.0, 0.0
    if abs(a) > abs(b):
        phi = (math.pi / 4.0) * (b / a)
        return a * math.cos(phi), a * math.sin(phi)
    phi = math.pi / 2.0 - (math.pi / 4.0) * (a / b)
    return b * math.cos(phi), b * math.sin(phi)


def _basis(nx, ny, nz):
    """Ортонормированный базис (t, b) вокруг единичного n (без ветвления по малой компоненте —
    по знаку z: обе ветки гладкие)."""
    s = 1.0 if nz >= 0.0 else -1.0
    a = -1.0 / (s + nz)
    b = nx * ny * a
    return ((1.0 + s * nx * nx * a, s * b, -s * nx), (b, s + ny * ny * a, -ny))


# ─────────────────────────────────────────────────────────────────────────────
# Проверки параметров
# ─────────────────────────────────────────────────────────────────────────────

def _num(v, what, lo=None, finite=True, allow_eq=True):
    try:
        x = float(v)
    except (TypeError, ValueError, OverflowError):
        raise MalformedError("%s: a number" % what) from None
    if x != x or (finite and x in (_INF, -_INF)):
        raise MalformedError("%s: a finite number" % what)
    if lo is not None and (x < lo or (x == lo and not allow_eq)):
        raise MalformedError("%s: number %s %s" % (what, "≥" if allow_eq else ">", _fmt(lo)))
    return x


def _color(c):
    try:
        t = tuple(float(x) for x in c)
    except (TypeError, ValueError):
        raise MalformedError("color: RGB") from None
    if len(t) != 3 or any(x != x or x in (_INF, -_INF) for x in t):
        raise MalformedError("color: three finite numbers")
    return t


def _node_ids(nodes, what):
    if nodes is None:
        return None
    try:
        lst = list(nodes)
    except TypeError:
        raise MalformedError("%s: a set of scene nodes" % what) from None
    if not all(isinstance(n, Node) for n in lst):
        raise MalformedError("%s: a set of scene nodes (Node)" % what)
    return frozenset(n.id for n in lst)


# ─────────────────────────────────────────────────────────────────────────────
# Записи пакета (picklable, O(1) байт; уходят воркерам в заголовке задания)
# ─────────────────────────────────────────────────────────────────────────────

class LightRecord:
    """Запись лампы в пакете. Поля дельта-ламп — прежние поля кортежа интегратора в прежнем смысле:
    kind; (x, y, z) — позиция (точка, конус) или направление К источнику (направленная); (r, g, b)
    — цвет·сила в единицах пакета; ось (ax, ay, az) и профиль конуса (cos_outer, inv_soft).
    Общие: связи (`only`/`skip` — множества номеров узлов пакета или None), пожелание теней,
    число выборок (площадные, небо, мягкая направленная), `hard` — видимость мягкого источника одним
    лучом к центру, `spread` — полуугол диска направленной."""
    __slots__ = ("kind", "x", "y", "z", "r", "g", "b", "ax", "ay", "az", "cos_outer", "inv_soft",
                 "ox", "oy", "oz", "beam_r2", "only", "skip", "shadows", "samples", "hard", "spread")
    delta = True

    def __init__(self, kind, x, y, z, r, g, b, ax=0.0, ay=0.0, az=0.0, cos_outer=0.0, inv_soft=0.0):
        self.kind = kind
        self.x = x; self.y = y; self.z = z
        self.r = r; self.g = g; self.b = b
        self.ax = ax; self.ay = ay; self.az = az
        self.cos_outer = cos_outer; self.inv_soft = inv_soft
        self.ox = self.oy = self.oz = 0.0
        self.beam_r2 = _INF
        self.only = None
        self.skip = None
        self.shadows = False
        self.samples = 1
        self.hard = False           # видимость мягкого источника — одним лучом к центру (shadows="hard")
        self.spread = 0.0           # полуугол диска направленной (мягкая тень), рад

    def affects(self, obj):
        """Светит ли лампа на узел пакета с номером `obj` (связи include/exclude)."""
        if self.only is not None:
            return obj in self.only
        if self.skip is not None:
            return obj not in self.skip
        return True

    def spread_dir(self, u1, u2):
        """Направление К источнику в конусе полуугла `spread` вокруг оси (x, y, z) — мягкая тень
        направленной (равномерно по телесному углу)."""
        cmax = math.cos(self.spread)
        ct = 1.0 - u1 * (1.0 - cmax)
        st = math.sqrt(max(0.0, 1.0 - ct * ct))
        ph = _TWO_PI * u2
        (tx, ty, tz), (bx, by, bz) = _basis(self.x, self.y, self.z)
        c1 = st * math.cos(ph); c2 = st * math.sin(ph)
        return (c1 * tx + c2 * bx + ct * self.x, c1 * ty + c2 * by + ct * self.y,
                c1 * tz + c2 * bz + ct * self.z)

    def center_ray(self, px, py, pz, nx, ny, nz):
        """Луч видимости «жёсткого» режима (shadows="hard") — к центру источника: (l, расстояние)."""
        raise AbstractMethodError()

    def power(self):
        """Оценка мощности ПО МОДУЛЮ (выбор ламп по важности; знак — в вкладе)."""
        k = abs(self.r) + abs(self.g) + abs(self.b)
        if self.kind == LK_DIR:
            return _INF if k else 0.0
        return _FOUR_PI * k

    def bind(self, h):
        """Процесс, вычисляющий тайл (у полей неба — своё существо)."""

    def radiance(self, px, py, pz, dx, dy, dz):
        """Яркость источника, видимая из p по единичному направлению d (зеркало в растре,
        АРХ_РЕНДЕРЕРЫ §5.2): (r, g, b, расстояние) или None. Дельта-источник — None (нулевая площадь)."""
        return None

    def pdf_dir(self, px, py, pz, nx, ny, nz, dx, dy, dz):
        """Плотность (по телесному углу) выборки `sample` из точки p с затеняющей нормалью n в
        направлении d — ТА ЖЕ, что у `sample` (MIS в растре, АРХ_РЕНДЕРЕРЫ §5.3). Дельта — 0."""
        return 0.0


class AreaRecord(LightRecord):
    """Площадная: rect/disk — центр (x, y, z), полуоси U (ax..), V (vx..), нормаль излучения e;
    sphere — центр и радиус. (r, g, b) — цвет·L (нит). Выборка — по площади (rect, disk) или по
    телесному углу видимого конуса (sphere)."""
    __slots__ = ("shape", "vx", "vy", "vz", "ex", "ey", "ez", "area", "radius", "two_sided")
    delta = False

    def sample(self, px, py, pz, nx, ny, nz, u1, u2):
        n = self.samples
        if self.shape == "sphere":
            return self._sample_sphere(px, py, pz, u1, u2, n)
        if self.shape == "disk":
            s, t = concentric_disk(u1, u2)
        else:
            s = 2.0 * u1 - 1.0; t = 2.0 * u2 - 1.0
        qx = self.x + s * self.ax + t * self.vx
        qy = self.y + s * self.ay + t * self.vy
        qz = self.z + s * self.az + t * self.vz
        dx = qx - px; dy = qy - py; dz = qz - pz
        d2 = dx * dx + dy * dy + dz * dz
        if d2 == 0.0:
            return None
        dist = math.sqrt(d2)
        lx = dx / dist; ly = dy / dist; lz = dz / dist
        cl = -(lx * self.ex + ly * self.ey + lz * self.ez)
        if self.two_sided:
            cl = abs(cl)
        if cl <= 0.0:
            return None
        k = self.area * cl / (n * d2)
        return (lx, ly, lz, dist, self.r * k, self.g * k, self.b * k)

    def radiance(self, px, py, pz, dx, dy, dz):
        if self.shape == "sphere":
            cx = px - self.x; cy = py - self.y; cz = pz - self.z
            b = cx * dx + cy * dy + cz * dz
            c = cx * cx + cy * cy + cz * cz - self.radius * self.radius
            disc = b * b - c
            if disc < 0.0:
                return None
            sq = math.sqrt(disc)
            t = -b - sq
            if t <= 0.0:
                t = -b + sq
            if t <= 0.0:
                return None
            return (self.r, self.g, self.b, t)
        den = dx * self.ex + dy * self.ey + dz * self.ez
        if den == 0.0 or (den > 0.0 and not self.two_sided):
            return None                                # к нам светит лицо: луч навстречу нормали
        t = ((self.x - px) * self.ex + (self.y - py) * self.ey + (self.z - pz) * self.ez) / den
        if t <= 0.0:
            return None
        qx = px + dx * t - self.x; qy = py + dy * t - self.y; qz = pz + dz * t - self.z
        uu = self.ax * self.ax + self.ay * self.ay + self.az * self.az
        vv = self.vx * self.vx + self.vy * self.vy + self.vz * self.vz
        s_ = (qx * self.ax + qy * self.ay + qz * self.az) / uu
        t_ = (qx * self.vx + qy * self.vy + qz * self.vz) / vv
        inside = (s_ * s_ + t_ * t_ <= 1.0) if self.shape == "disk" else (abs(s_) <= 1.0 and abs(t_) <= 1.0)
        return (self.r, self.g, self.b, t) if inside else None

    def pdf_dir(self, px, py, pz, nx, ny, nz, dx, dy, dz):
        if self.shape == "sphere":
            cx = self.x - px; cy = self.y - py; cz = self.z - pz
            dc2 = cx * cx + cy * cy + cz * cz
            R = self.radius
            if dc2 <= R * R:
                return 1.0 / _FOUR_PI
            if self.radiance(px, py, pz, dx, dy, dz) is None:
                return 0.0
            cmax = math.sqrt(max(0.0, 1.0 - R * R / dc2))
            return 1.0 / (_TWO_PI * (1.0 - cmax))
        rad = self.radiance(px, py, pz, dx, dy, dz)
        if rad is None:
            return 0.0
        cl = abs(dx * self.ex + dy * self.ey + dz * self.ez)
        if cl <= 0.0:
            return 0.0
        t = rad[3]
        return t * t / (self.area * cl)

    def center_ray(self, px, py, pz, nx, ny, nz):
        dx = self.x - px; dy = self.y - py; dz = self.z - pz
        d = math.sqrt(dx * dx + dy * dy + dz * dz)
        if d == 0.0:
            return (nx, ny, nz, 0.0)
        return (dx / d, dy / d, dz / d, max(0.0, d - self.radius))

    def _sample_sphere(self, px, py, pz, u1, u2, n):
        cx = self.x - px; cy = self.y - py; cz = self.z - pz
        dc2 = cx * cx + cy * cy + cz * cz
        R = self.radius
        if dc2 <= R * R:                               # точка внутри сферы — вся сфера направлений
            ct = 1.0 - 2.0 * u1
            st = math.sqrt(max(0.0, 1.0 - ct * ct))
            ph = _TWO_PI * u2
            k = _FOUR_PI / n
            return (st * math.cos(ph), st * math.sin(ph), ct, R, self.r * k, self.g * k, self.b * k)
        dc = math.sqrt(dc2)
        wx = cx / dc; wy = cy / dc; wz = cz / dc
        s2 = R * R / dc2
        cmax = math.sqrt(max(0.0, 1.0 - s2))
        ct = 1.0 - u1 * (1.0 - cmax)
        st = math.sqrt(max(0.0, 1.0 - ct * ct))
        ph = _TWO_PI * u2
        (tx, ty, tz), (bx, by, bz) = _basis(wx, wy, wz)
        c1 = st * math.cos(ph); c2 = st * math.sin(ph)
        lx = c1 * tx + c2 * bx + ct * wx
        ly = c1 * ty + c2 * by + ct * wy
        lz = c1 * tz + c2 * bz + ct * wz
        # расстояние до ближней поверхности сферы вдоль l (для луча тени, С3)
        disc = R * R - dc2 * st * st
        dist = dc * ct - math.sqrt(disc if disc > 0.0 else 0.0)
        k = _TWO_PI * (1.0 - cmax) / n                 # телесный угол конуса / N
        return (lx, ly, lz, dist, self.r * k, self.g * k, self.b * k)

    def power(self):
        k = abs(self.r) + abs(self.g) + abs(self.b)
        return math.pi * self.area * k * (2.0 if self.two_sided else 1.0)


class SkyRecord(LightRecord):
    """Небо: (r, g, b) — яркость-константа (нит) или поле окружения `field` по направлению.
    Выборка — косинусная полусфера вокруг затеняющей нормали (вес L·π/N на n·l = 1)."""
    __slots__ = ("field", "_pt", "dist", "axes")
    delta = False

    def center_ray(self, px, py, pz, nx, ny, nz):
        return (nx, ny, nz, _INF)                       # «центр» купола — зенит точки

    def bind(self, h):
        if self.field is not None:
            self.field.bind(h)
            self._pt = DirectionPoint()

    def sample(self, px, py, pz, nx, ny, nz, u1, u2):
        dist = getattr(self, "dist", None)
        if dist is not None:                           # по важности яркости карты (ТЗ_ОКРУЖЕНИЕ E4)
            got = dist.sample(u1, u2)
            if got is None:
                return None
            (lx, ly, lz), p = got                      # канон неба → мир (АРХ_ОСИ §3)
            ax = self.axes
            if ax is not None:
                lx, ly, lz = ax.vector((lx, ly, lz))
            if lx * nx + ly * ny + lz * nz <= 0.0:
                return None
            v = self.radiance(px, py, pz, lx, ly, lz)
            k = 1.0 / (self.samples * p)
            return (lx, ly, lz, _INF, v[0] * k, v[1] * k, v[2] * k)
        r = math.sqrt(u1)
        ph = _TWO_PI * u2
        a = r * math.cos(ph); b = r * math.sin(ph)
        c = math.sqrt(max(0.0, 1.0 - u1))
        if c <= 0.0:
            return None
        (tx, ty, tz), (bx, by, bz) = _basis(nx, ny, nz)
        lx = a * tx + b * bx + c * nx
        ly = a * ty + b * by + c * ny
        lz = a * tz + b * bz + c * nz
        k = math.pi / (self.samples * c)
        if self.field is None:
            return (lx, ly, lz, _INF, self.r * k, self.g * k, self.b * k)
        v = self.field.evaluate(self._sky(lx, ly, lz))
        if not isinstance(v, (tuple, list)):
            v = (v, v, v)
        elif len(v) < 3:
            v = (v[0], v[0], v[0])
        return (lx, ly, lz, _INF, v[0] * k, v[1] * k, v[2] * k)

    def _sky(self, dx, dy, dz):
        """Точка-направление поля неба: мировое направление → канон неба («Y вверх», АРХ_ОСИ §3)."""
        ax = self.axes
        if ax is not None:
            dx, dy, dz = ax.inv_vector((dx, dy, dz))
        return self._pt.set(dx, dy, dz)

    def pdf_dir(self, px, py, pz, nx, ny, nz, dx, dy, dz):
        c = nx * dx + ny * dy + nz * dz
        dist = getattr(self, "dist", None)
        if dist is not None:
            if c <= 0.0:
                return 0.0
            ax = self.axes
            return dist.pdf(ax.inv_vector((dx, dy, dz)) if ax is not None else (dx, dy, dz))
        return c / math.pi if c > 0.0 else 0.0

    def radiance(self, px, py, pz, dx, dy, dz):
        if self.field is None:
            return (self.r, self.g, self.b, _INF)
        v = self.field.evaluate(self._sky(dx, dy, dz))
        if not isinstance(v, (tuple, list)):
            v = (v, v, v)
        elif len(v) < 3:
            v = (v[0], v[0], v[0])
        return (v[0], v[1], v[2], _INF)

    def power(self):
        return _INF


# ─────────────────────────────────────────────────────────────────────────────
# Контекст запекания: что запись берёт у рендера
# ─────────────────────────────────────────────────────────────────────────────

class LightBake:
    """Что лампе нужно знать при запекании: `unit` (метров в единице сцены), окружение рендера
    (`env` — для неба без своего значения), существо (`h` — компиляция полей), узлы геометрии
    пакета в порядке номеров (`nodes` — для связей)."""
    __slots__ = ("unit", "env", "h", "nodes", "_index", "axes")

    def __init__(self, unit, env, h, nodes, axes=None):
        self.unit = unit
        self.env = env
        self.h = h
        self.nodes = nodes
        self._index = None
        self.axes = axes if axes is not None and not axes.identity else None   # оси сцены (АРХ_ОСИ): небо

    def mask(self, ids):
        """Номера узлов пакета, сами или чьи предки — в `ids` (связь с группой действует на её
        геометрию). None — связи нет."""
        if ids is None:
            return None
        out = set()
        for i, nd in enumerate(self.nodes):
            self.h.stress()
            p = nd
            while p is not None:
                if p.id in ids:
                    out.add(i)
                    break
                p = p.parent
        return frozenset(out)


# ─────────────────────────────────────────────────────────────────────────────
# Дерево ламп
# ─────────────────────────────────────────────────────────────────────────────

class Light(HelperObject):
    """База ламп: цвет, яркость (физическая величина класса, ЛЮБОГО знака), вкл., пожелание теней и
    число выборок, связи по узлам (`include` — только на них, `exclude` — на всех, кроме них;
    одновременно — отказ). Сама не светит: вид — наследник."""
    __slots__ = ("color", "intensity", "enabled", "shadows", "shadow_samples", "include", "exclude")
    type_name = "light"
    #: короткое имя вида в текстовом дампе сцены (как persp/ortho у камер)
    kind_name = "light"

    def __init__(self, color=(1.0, 1.0, 1.0), intensity=1.0, enabled=True, shadows=True,
                 shadow_samples=None, include=None, exclude=None):
        if type(self) is Light:
            raise UsageError("Light is a base: take PointLight, SpotLight, DirectionalLight, AreaLight, SkyLight")
        self.color = _color(color)
        self.intensity = None if intensity is None else _num(intensity, "intensity")
        self.enabled = bool(enabled)
        self.shadows = bool(shadows)
        if shadow_samples is not None and (isinstance(shadow_samples, bool)
                                           or not isinstance(shadow_samples, int) or shadow_samples < 1):
            raise MalformedError("shadow_samples: an integer ≥ 1 or None")
        self.shadow_samples = shadow_samples
        if include is not None and exclude is not None:
            raise MalformedError("include OR exclude, not both")
        self.include = _node_ids(include, "include")
        self.exclude = _node_ids(exclude, "exclude")

    def bake(self, world, ctx):
        raise AbstractMethodError()

    def _links(self, rec, ctx):
        rec.only = ctx.mask(self.include)
        rec.skip = ctx.mask(self.exclude)
        rec.shadows = self.shadows
        rec.samples = self.shadow_samples or DEFAULT_LIGHT_SAMPLES
        return rec

    def describe(self):
        c = self.color
        return "light %s intensity=%s rgb(%s,%s,%s)%s" % (
            self.kind_name, _fmt(self.intensity if self.intensity is not None else 0.0),
            _fmt(c[0]), _fmt(c[1]), _fmt(c[2]), "" if self.enabled else " off")

    def __repr__(self):
        return "%s(%s)" % (type(self).__name__, _fmt(self.intensity if self.intensity is not None else 0.0))


class PointLight(Light):
    """Точка (omni): сила света I, кд; освещённость I·cos/d², d — в метрах (`Scene.unit`).
    `lumens=Φ` — сахар: I = Φ / 4π."""
    persist = ("intensity", "color", "enabled", "shadows", "shadow_samples", "include", "exclude")  # m3d: аргументы конструктора (АРХ_IO §2)
    persist_node_ids = ("include", "exclude")
    __slots__ = ()
    kind_name = "omni"

    def __init__(self, intensity=1.0, color=(1.0, 1.0, 1.0), lumens=None, **kw):
        if lumens is not None:
            intensity = _num(lumens, "lumens") / self._lumen_solid_angle(kw)
        super().__init__(color=color, intensity=intensity, **kw)

    def _lumen_solid_angle(self, kw):
        return _FOUR_PI

    def bake(self, world, ctx):
        c = self.color
        px, py, pz = world.transform_point(0.0, 0.0, 0.0)
        k = self.intensity / (ctx.unit * ctx.unit)
        return self._links(LightRecord(LK_POINT, px, py, pz, c[0] * k, c[1] * k, c[2] * k), ctx)


class SpotLight(PointLight):
    """Конус из точки вдоль −Z узла: `cone_inner`/`cone_outer` — ПОЛУуглы, профиль t² между ними.
    `lumens=Φ` — I = Φ / (2π(1 − cos cone_outer)) (поток в конусе внешнего угла)."""
    persist = ("intensity", "color", "cone_inner", "cone_outer", "enabled", "shadows", "shadow_samples", "include", "exclude")  # m3d: аргументы конструктора (АРХ_IO §2)
    persist_node_ids = ("include", "exclude")
    __slots__ = ("cone_inner", "cone_outer")
    kind_name = "spot"

    def __init__(self, intensity=1.0, color=(1.0, 1.0, 1.0), cone_inner=math.radians(20),
                 cone_outer=math.radians(30), lumens=None, **kw):
        ci = _num(cone_inner, "cone_inner", 0.0)
        co = _num(cone_outer, "cone_outer", 0.0, allow_eq=False)
        if co > math.pi or ci > co:
            raise MalformedError("SpotLight: 0 ≤ cone_inner ≤ cone_outer ≤ π")
        self.cone_inner = ci
        self.cone_outer = co
        super().__init__(intensity=intensity, color=color, lumens=lumens, **kw)

    def _lumen_solid_angle(self, kw):
        return _TWO_PI * (1.0 - math.cos(self.cone_outer))

    def bake(self, world, ctx):
        c = self.color
        px, py, pz = world.transform_point(0.0, 0.0, 0.0)
        k = self.intensity / (ctx.unit * ctx.unit)
        ax, ay, az = world.transform_dir(0.0, 0.0, -1.0)
        A = Vec3(ax, ay, az).normalized()
        co = math.cos(self.cone_outer); ci = math.cos(self.cone_inner)
        inv = 1.0 / (ci - co) if ci > co else 0.0              # 0 → жёсткий край конуса
        return self._links(LightRecord(LK_SPOT, px, py, pz, c[0] * k, c[1] * k, c[2] * k,
                                       A.x, A.y, A.z, co, inv), ctx)


class DirectionalLight(Light):
    """Параллельные лучи вдоль −Z узла: освещённость E на перпендикулярной площадке, лк.
    `beam_radius` — радиус цилиндра пучка вокруг оси узла (∞ — солнце; позиция узла задаёт ось);
    `angular_diameter` — угловой размер диска источника (мягкость тени, С3; солнце ≈ 0.53°)."""
    persist = ("intensity", "color", "beam_radius", "angular_diameter", "enabled", "shadows", "shadow_samples", "include", "exclude")  # m3d: аргументы конструктора (АРХ_IO §2)
    persist_node_ids = ("include", "exclude")
    __slots__ = ("beam_radius", "angular_diameter")
    kind_name = "dir"

    def __init__(self, intensity=1.0, color=(1.0, 1.0, 1.0), beam_radius=_INF, angular_diameter=0.0,
                 **kw):
        self.beam_radius = _num(beam_radius, "beam_radius", 0.0, finite=False, allow_eq=False)
        self.angular_diameter = _num(angular_diameter, "angular_diameter", 0.0)
        if self.angular_diameter >= math.pi:
            raise MalformedError("angular_diameter < π")
        super().__init__(color=color, intensity=intensity, **kw)

    def bake(self, world, ctx):
        fx, fy, fz = world.transform_dir(0.0, 0.0, -1.0)            # куда светит
        rec = directional_record(Vec3(-fx, -fy, -fz).normalized(), self.color, self.intensity)
        if self.beam_radius != _INF:
            rec.ox, rec.oy, rec.oz = world.transform_point(0.0, 0.0, 0.0)
            rec.beam_r2 = self.beam_radius * self.beam_radius
        rec.spread = 0.5 * self.angular_diameter
        return self._links(rec, ctx)


def directional_record(L, c, e):
    """Направленная запись: L — единичное направление К источнику, освещённость e."""
    return LightRecord(LK_DIR, L.x, L.y, L.z, c[0] * e, c[1] * e, c[2] * e)


AREA_SHAPES = ("rect", "disk", "sphere")


class AreaLight(Light):
    """Площадной источник: яркость L (нит — как свечение материала), излучает вдоль −Z узла
    (сфера — наружу), `two_sided` — обе стороны. Формы: rect(width, height) в плоскости XY узла,
    disk(radius), sphere(radius). `lumens=Φ` — L = Φ / (π·A·unit²) (двусторонняя — /(2π·A·unit²)):
    A в метрах, поэтому яркость из потока — при запекании (`luminance(unit)`)."""
    persist = ("shape", "width", "height", "radius", "two_sided", "intensity", "color", "lumens", "enabled", "shadows", "shadow_samples", "include", "exclude")  # m3d: аргументы конструктора (АРХ_IO §2)
    persist_node_ids = ("include", "exclude")
    __slots__ = ("shape", "width", "height", "radius", "two_sided", "lumens")
    kind_name = "area"

    def __init__(self, shape="rect", width=1.0, height=1.0, radius=0.5, two_sided=False, intensity=1.0,
                 color=(1.0, 1.0, 1.0), lumens=None, **kw):
        if shape not in AREA_SHAPES:
            raise MalformedError("AreaLight.shape: %s" % "|".join(AREA_SHAPES))
        self.shape = shape
        self.width = _num(width, "width", 0.0, allow_eq=False)
        self.height = _num(height, "height", 0.0, allow_eq=False)
        self.radius = _num(radius, "radius", 0.0, allow_eq=False)
        self.two_sided = bool(two_sided)
        self.lumens = None if lumens is None else _num(lumens, "lumens")
        super().__init__(color=color, intensity=None if lumens is not None else intensity, **kw)

    def local_area(self):
        """Площадь излучающей поверхности в единицах сцены² (без масштаба узла)."""
        if self.shape == "rect":
            return self.width * self.height
        if self.shape == "disk":
            return math.pi * self.radius * self.radius
        return _FOUR_PI * self.radius * self.radius

    def luminance(self, unit=1.0):
        """Яркость L, нит: заданная или из потока (A — в метрах²)."""
        if self.lumens is None:
            return self.intensity
        a = self.local_area() * unit * unit
        return self.lumens / ((2.0 if self.two_sided and self.shape != "sphere" else 1.0) * math.pi * a)

    def bake(self, world, ctx):
        c = self.color
        L = self.luminance(ctx.unit)
        rec = AreaRecord(LK_AREA, 0.0, 0.0, 0.0, c[0] * L, c[1] * L, c[2] * L)
        rec.shape = self.shape
        rec.x, rec.y, rec.z = world.transform_point(0.0, 0.0, 0.0)
        rec.two_sided = self.two_sided
        if self.shape == "sphere":
            sx, sy, sz = world.transform_dir(1.0, 0.0, 0.0)
            rec.radius = self.radius * math.sqrt(sx * sx + sy * sy + sz * sz)
            rec.area = _FOUR_PI * rec.radius * rec.radius
            rec.ax = rec.ay = rec.az = rec.vx = rec.vy = rec.vz = 0.0
            rec.ex = rec.ey = rec.ez = 0.0
        else:
            hu, hv = ((0.5 * self.width, 0.5 * self.height) if self.shape == "rect"
                      else (self.radius, self.radius))
            ux, uy, uz = world.transform_dir(hu, 0.0, 0.0)
            vx, vy, vz = world.transform_dir(0.0, hv, 0.0)
            rec.ax, rec.ay, rec.az = ux, uy, uz
            rec.vx, rec.vy, rec.vz = vx, vy, vz
            cx = uy * vz - uz * vy; cy = uz * vx - ux * vz; cz = ux * vy - uy * vx
            cross = math.sqrt(cx * cx + cy * cy + cz * cz)       # |U×V| — масштаб узла учтён
            rec.area = 4.0 * cross if self.shape == "rect" else math.pi * cross
            ex, ey, ez = world.transform_dir(0.0, 0.0, -1.0)
            el = math.sqrt(ex * ex + ey * ey + ez * ez) or 1.0
            rec.ex, rec.ey, rec.ez = ex / el, ey / el, ez / el
            rec.radius = 0.0
        return self._links(rec, ctx)


class SkyLight(Light):
    """Купол неба: яркость по направлению, нит. `value=None` — окружение рендера (окружение сцены
    или `ambient=`), иначе своё (`Environment(value, strength)`: константа или текстура).
    Явный SkyLight в сцене выключает неявное небо (средняя × альбедо); видимость окружения камере
    не меняется."""
    persist_node_ids = ("include", "exclude")

    def persist_args(self):
        """m3d: своё окружение — значением (константа или узел) и силой."""
        env = self.environment
        out = {"value": None if env is None else (env.node if env.node is not None else env.constant),
               "strength": 1.0 if env is None else env.strength, "color": self.color}
        out.update({k: getattr(self, k) for k in ("enabled", "shadows", "shadow_samples", "include", "exclude")})
        return out
    __slots__ = ("environment",)
    kind_name = "sky"

    def __init__(self, value=None, strength=1.0, color=(1.0, 1.0, 1.0), **kw):
        self.environment = None if value is None else Environment(value, strength)
        if value is None and strength != 1.0:
            raise MalformedError("SkyLight: strength — only with its own value (the scene environment has its own strength)")
        super().__init__(color=color, intensity=1.0, **kw)

    def bake(self, world, ctx):
        env = self.environment if self.environment is not None else ctx.env
        c = self.color
        rec = SkyRecord(LK_SKY, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        rec._pt = None
        rec.dist = None
        rec.axes = ctx.axes
        if env is None:
            rec.field = None
        elif env.node is None:
            rec.field = None
            m = env.mean
            rec.r = c[0] * m[0]; rec.g = c[1] * m[1]; rec.b = c[2] * m[2]
        else:
            node = env.radiance_node()
            if c != (1.0, 1.0, 1.0):
                node = Mul(node, Const(c))             # поле × цвет лампы — узлом графа
            rec.field = CompiledField(node, ctx.h)
        return self._links(rec, ctx)


# ─────────────────────────────────────────────────────────────────────────────
# Свет сцены → записи (одно правило умолчаний для рендера и транслятора)
# ─────────────────────────────────────────────────────────────────────────────

def counts_as_light(light):
    """Гасит ли лампа дефолтный свет: включённая и не небо (АРХ §2)."""
    return light.enabled and not isinstance(light, SkyLight)


def default_lights(axes=None):
    """Две дефолтные направленные (Макс): [(DirectionalLight, направление К ней)] — сцену не пачкаем. `axes` —
    оси сцены (АРХ_ОСИ): «сверху» — по вертикали сцены."""
    out = [(DirectionalLight(intensity=e), Vec3(*d).normalized())
           for d, e in zip(DEFAULT_LIGHT_DIRS, DEFAULT_LIGHT_INTENSITY)]
    if axes is not None and not axes.identity:
        out = [(lg, axes.vector(d)) for lg, d in out]
    return out


def default_records(axes=None):
    """Записи дефолтных ламп (без связей, без теней) в осях сцены."""
    return [directional_record(d, lg.color, lg.intensity) for lg, d in default_lights(axes)]
