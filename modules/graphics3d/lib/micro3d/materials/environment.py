# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""materials.environment — окружение и фон (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §22.6).

Две разные вещи (как в Максе: Environment Map и фон вьюпорта), обе — ПОЛЕ над точкой-промахом
(тот же граф, те же проекции, тот же протокол точки §22.2):

- `Environment` — сценовая яркость по направлению (нит): константа (прежний `ambient` — сахар) или
  текстура + проекция (по умолчанию `DirectionMap("latlong")`), множитель силы, флаг `visible`
  (видно камере как небо → промахи `beauty`, проходит экспозицию и тонмап). Освещение растра —
  средняя яркость × альбедо (§7.4); среднее считается ОДИН раз при создании (выборка с огромным
  следом: фильтр текстуры сам даёт среднее — шахматка аналитически, растр — верхом мипов), не в
  кадре.
- `Background` — что камера видит на промахах в ОТОБРАЖАЕМОМ пространстве: константа RGBA (прежний
  `background=`) или текстура + проекция (по умолчанию `ScreenMap()`), или любой узел-поле.
"""
from ..core.errors import MalformedError
from .graph import Const, Node, Tex, as_node
from .mapping import Coords, DirectionMap, Mapping, ScreenMap, check_points

#: «огромный» след для средней по полю: фильтр любой честной текстуры сходится к среднему
_HUGE = 1e6


def _rgb(v, what):
    if isinstance(v, (int, float)):
        v = (float(v),) * 3
    try:
        t = tuple(float(c) for c in v)
    except (TypeError, ValueError):
        raise MalformedError("%s: a number or RGB" % what)
    if len(t) == 1:
        t = t * 3
    # знак любой: отрицательная яркость — пасхалка (АРХ_СВЕТ_КАМЕРЫ §0 п.1); NaN и ∞ — отказ
    if len(t) < 3 or any(c != c or c in (float("inf"), float("-inf")) for c in t[:3]):
        raise MalformedError("%s: finite numbers" % what)
    return t[:3]


def _field(value, mapping, default_mapping, what):
    """Значение → (узел-поле, константа или None)."""
    if isinstance(value, Node):
        if mapping is not None:
            raise MalformedError("%s: the mapping is set on the texture, not on a ready node" % what)
        check_points([value], miss=True)               # поле над промахом: отказ ДО рендера
        return value, None
    if all(hasattr(value, a) for a in ("inputs", "coords_node", "evaluate")):    # текстура
        if mapping is not None and not isinstance(mapping, Mapping):
            raise MalformedError("%s: mapping — a projection (Mapping)" % what)
        if mapping is None and getattr(value, "mapping", None) is None:
            mapping = default_mapping                  # своя проекция текстуры — её выбор
        node = Tex(value, mapping)
        check_points([node], miss=True)                # поле над промахом: отказ ДО рендера
        return node, None
    if mapping is not None:
        raise MalformedError("%s: a mapping makes sense only on a texture" % what)
    return None, value


class Background:
    """Фон кадра (display): константа RGBA, текстура (+ проекция, по умолчанию экранная) или
    узел-поле. Константа — прежний путь (`clear` элемента `color`), поле — запись на промахах."""
    def persist_args(self):
        """m3d: значение — константа RGBA или узел-поле (проекция уже в узле)."""
        return {"value": self.node if self.node is not None else self.constant}
    __slots__ = ("node", "constant")

    def __init__(self, value=(0.0, 0.0, 0.0, 0.0), mapping=None):
        node, const = _field(value, mapping, ScreenMap(), "Background")
        if node is None:
            try:
                c = tuple(float(x) for x in const)
            except (TypeError, ValueError):
                raise MalformedError("Background: RGBA, a texture or a node")
            if len(c) == 3:
                c = c + (1.0,)
            if len(c) != 4:
                raise MalformedError("Background: RGBA (4 numbers) or RGB")
            const = c
        self.node = node
        self.constant = const

    @classmethod
    def of(cls, value):
        """Параметр `background=` рендера → Background (None — фона не задано)."""
        if value is None or isinstance(value, Background):
            return value
        return cls(value)

    def __repr__(self):
        return "Background(%r)" % (self.constant if self.node is None else self.node,)


class Environment:
    """Окружение сцены (scene-referred, нит): константа или текстура по направлению; `strength` —
    множитель (знак любой: отрицательное окружение — пасхалка, по умолчанию всё положительное);
    `visible` — видно камере на промахах. `mean` — средняя яркость (RGB) для освещения
    растра, посчитанная при создании."""
    def persist_args(self):
        """m3d: значение (константа или узел-поле — проекция уже в узле), сила, видимость."""
        return {"value": self.node if self.node is not None else self.constant,
                "strength": self.strength, "visible": self.visible}
    __slots__ = ("node", "constant", "strength", "visible", "mean")

    def __init__(self, value=0.08, strength=1.0, visible=False, mapping=None):
        node, const = _field(value, mapping, DirectionMap("latlong"), "Environment")
        try:
            s = float(strength)
        except (TypeError, ValueError):
            raise MalformedError("Environment.strength: a finite number")
        if s != s or s in (float("inf"), float("-inf")):       # знак любой (пасхалка)
            raise MalformedError("Environment.strength: a finite number")
        self.node = node
        self.strength = s
        self.visible = bool(visible)
        if node is None:
            self.constant = _rgb(const, "Environment")
            self.mean = tuple(c * s for c in self.constant)
        else:
            self.constant = None
            self.mean = tuple(c * s for c in _rgb(_mean_of(node), "Environment: field mean"))

    @classmethod
    def of(cls, value):
        if value is None or isinstance(value, Environment):
            return value
        return cls(value)

    def radiance_node(self):
        """Поле яркости с силой: узел над точкой-промахом (для видимого окружения)."""
        if self.node is None:
            return Const(self.mean)
        return _Scaled(self.node, self.strength)

    def __repr__(self):
        return "Environment(%r, strength=%g, visible=%s)" % (
            self.constant if self.node is None else self.node, self.strength, self.visible)


class _Scaled(Node):
    """Поле × число (сила окружения) — по компонентам цвета."""

    def __init__(self, node, k):
        super().__init__()
        self.inputs["v"] = as_node(node)
        self.k = float(k)

    def compute(self, ctx, inputs):
        v = inputs["v"]
        if isinstance(v, (tuple, list)):
            return tuple(c * self.k for c in v[:3])
        return (v * self.k,) * 3


def _mean_of(node):
    """Среднее поля текстуры: её выборка с огромным следом (фильтр честной текстуры сходится к
    среднему — АРХ §22.9 п.4). Поле без текстуры на входе — значение в точке (константа)."""
    if isinstance(node, Tex):
        tex = node.texture
        km = getattr(tex, "known_mean", None)          # средняя известна без растра (лайтбокс: ленивый)
        if km is not None:
            return km()
        params = {}
        for k, v in tex.inputs().items():
            pv = v
            if hasattr(v, "evaluate") and hasattr(v, "inputs"):
                pv = _mean_of(Tex(v))
            elif isinstance(v, Node):
                raise MalformedError("Environment: a texture parameter node — the mean is undefined")
            params[k] = pv
        dims = node.inputs["coords"].dims
        p = (0.5,) * dims
        big = (_HUGE,) * dims
        return tex.evaluate(Coords(p, big, big), params)
    if isinstance(node, Const):
        return node.value
    raise MalformedError("Environment: field mean — only for a texture or a constant")
