# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.entity — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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
from ..core.limits import (Homeostasis)
from ..core.linalg import (Mat4, Quat, Vec3, _mat3_to_quat)


# ─────────────────────────────────────────────────────────────────────────────
# 4. KERNEL-ГЕОМЕТРИЯ — то, и ТОЛЬКО то, что знает рендерер: треугольники,
#    отрезки, точки. Поверхностно-разрежённый тир. Объём (4-й тип) — зарезервирован
#    под radiance/среды (PLAN §1.1/§12.3), здесь не реализуется.
#    Атрибуты вершины — РАСШИРЯЕМЫЕ ИМЕНОВАННЫЕ КАНАЛЫ (normal/uv/color/...),
#    не фиксированная структура: новый источник добавляет канал, не трогая ядро.
# ─────────────────────────────────────────────────────────────────────────────

# ─────────────────────────────────────────────────────────────────────────────
# ОБЪЕКТНАЯ МОДЕЛЬ (TD-4): стройная иерархия сущностей сцены.
#
#   Базовая сущность
#     ├── Прикрепляемое к объекту сцены (позиции своей НЕ имеет)
#     │     Материал / Текстура / Модификатор геометрии / ИК-решатель
#     └── Объект сцены (стоит в сцене: узел даёт позицию/поворот/масштаб)
#           Геометрический объект / Облако точек / Вспомогательный объект / Сплайн
#
# Узел (Node) = «где стоит» (трансформ, родитель, дети).
# Начинка узла (payload) = «что это» — наследник Объекта сцены.
#
# ЗАПРОС ГЕОМЕТРИИ: рендерер/транслятор просит У ОБЪЕКТА разом список того, что
# нужно ("triangles", "edges", "points", ...) + НЕОБЯЗАТЕЛЬНЫЙ контекст. Объект
# видит весь запрос сразу → может внутри переиспользовать промежуточные данные
# (таблицу смежности, пересчёт CAD-дерева) и кэшировать. Чего не умеет — честная
# ошибка UnsupportedError, а не молчаливая пустота.
# ─────────────────────────────────────────────────────────────────────────────

class Entity:
    """Базовая сущность — общий предок всего, что живёт в модели сцены."""
    __slots__ = ()
    type_name = "entity"


class Attachable(Entity):
    """Прикрепляемое к объекту сцены: материал, текстура, модификатор, ИК-решатель.
    Своей позиции в сцене НЕ имеет — существует только будучи прикреплённым."""
    __slots__ = ()
    type_name = "attachable"


class SceneObject(Entity):
    """
    Объект сцены — «нечто, стоящее в сцене». Позицию/поворот/масштаб даёт узел (Node),
    в который объект положен начинкой. Сам объект знает только «что он такое».

    Интерфейс геометрии (единый для транслятора и всех рендереров):
        obj.provide(what, context=None) -> dict {имя: данные}
    где what — список запрошенных имён из GEOMETRY_KINDS. Объект отдаёт РОВНО то,
    что просили. Не умеет — UnsupportedError.
    """
    __slots__ = ()
    type_name = "object"

    def provide(self, what, context=None):
        """Выдать запрошенные виды данных. По умолчанию объект не даёт ничего."""
        raise UnsupportedError(
            "%s does not provide geometry (requested: %s)" % (self.type_name, list(what)))

    def provides(self):
        """Какие виды данных объект в принципе умеет отдавать (множество имён)."""
        return frozenset()

    # ——— протокол размещения (АРХ_СЦЕНА_API §2): объект сам знает, что ему нужно в сцене ————
    @property
    def accepts_material(self):
        """Можно ли назначить узлу с этим объектом материал (у объектов с поверхностью — да)."""
        return is_geometry(self)

    def on_added(self, scene, node):
        """Подготовка ПОСЛЕ того, как `Scene.add` положил объект в узел (под существом сцены).
        По умолчанию — ничего; камера, сырой меш, стеки, CAD — своё. Расширение (CAD v2):
        регистрация в графе/документе сцены — здесь, снятие — в `on_removed`."""
        return None

    def on_removed(self, scene, node):
        """Симметрично `on_added`: узел с объектом удалён из сцены (`remove_node`)."""
        return None

    def describe(self):
        """
        Короткое тип-специфичное описание СУТИ объекта (без имени узла, материала,
        позиции — их добавляет отладочный вывод сцены). Полиморфный: каждый тип
        описывает себя сам. Внешний код (scene_text) НЕ разбирает типы через isinstance.
        Формат: '<вид> <ключевые метрики>'. По умолчанию — только тип.
        """
        return self.type_name

    def to_mesh(self, h=None):
        """
        Схлопнуть объект в треугольный Mesh (Collapse). Полиморфный: каждый тип знает,
        как из себя сделать Mesh — внешний код (MultiObject, convert, weld) НЕ разбирает
        типы через isinstance. Даёт ГОЛЫЙ Mesh (без досчёта нормалей — это забота
        вызывающего, если нужно). По умолчанию — через provide('triangles').
        """
        hh = h if h is not None else Homeostasis()
        g = self.provide(["triangles", "positions"], hh)
        from ..mesh.geometry import Mesh  # поздний импорт (разрыв цикла)
        return Mesh(g["positions"], len(g["positions"]) // 3,
                    g["triangles"], len(g["triangles"]) // 3)

    def render_mesh(self, h=None):
        """
        Геометрия для пакета рендера (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §3–§4): треугольный Mesh с нормалями
        вершин (расщеплёнными по группам сглаживания), всеми колонками вершин, таблицей граней и
        `tri_face`. Полиморфный: у меша — он сам, у poly — кеш, у генераторов и стеков — их меш.
        По умолчанию — Collapse + нормали.
        """
        hh = h if h is not None else Homeostasis()
        return self.to_mesh(hh).render_mesh(hh)      # одно правило рендер-меша — у Mesh (§22.7а)


class MeshFacade:
    """
    Объект, чья геометрия — его кэш-меш `self.mesh` (генератор, стек модификаторов, контейнер
    тел): ОДНО делегирование «кишок» меша (экспортёры, операции меша, рендер читают их напрямую),
    а не копия в каждом классе (DRY). Всё, что привязано к треугольникам — грани (`faces`,
    `tri_face`) и углы (`tri_corners`, АРХ §22.7а), — делегируется тоже: операция над таким
    объектом (Collapse в меш) не теряет их молча.
    """
    __slots__ = ()

    def to_mesh(self, h=None):
        return self._mesh_in(h).to_mesh(h)

    def render_mesh(self, h=None):
        return self._mesh_in(h).render_mesh(h)    # геометрия рендера — у кэш-меша (АРХ §3–§4)

    @property
    def positions(self):
        return self.mesh.positions

    @property
    def indices(self):
        return self.mesh.indices           # Mesh и PolyMesh оба несут .indices

    @property
    def vertex_count(self):
        return self.mesh.vertex_count

    @property
    def triangle_count(self):
        return self.mesh.triangle_count

    @property
    def channels(self):
        return self.mesh.channels

    @property
    def smoothing(self):
        """Маски групп сглаживания per-TRIANGLE (Mesh и PolyMesh отдают одинаково)."""
        return self.mesh.smoothing

    @property
    def faces(self):
        return self.mesh.faces

    @property
    def tri_face(self):
        return self.mesh.tri_face

    @property
    def tri_corners(self):
        return self.mesh.tri_corners

    def channel(self, name):
        return self.mesh.channel(name)

    def bounds_local(self, h=None):
        return self.mesh.bounds_local(h)


#: закрытый список того, что можно запросить у объекта сцены
GEOMETRY_KINDS = frozenset((
    "triangles",    # индексы треугольников (array 'I', 3 на треугольник)
    "positions",    # позиции вершин (array 'f', 3 на вершину)
    "edges",        # отрезки-рёбра (array 'I', 2 на ребро)
    "points",       # индексы точек (облако)
    "normals",      # нормали вершин (канал "normal")
    "uv",           # текстурные координаты (канал "uv")
    "colors",       # цвета вершин (канал "color")
    "silhouette",   # силуэтные рёбра — ТРЕБУЕТ контекст камеры
))


#: вид данных → имя канала вершин (каналы исторически в единственном числе)
_KIND_TO_CHANNEL = {"normals": "normal", "uv": "uv", "colors": "color"}


_CHANNEL_TO_KIND = {v: k for k, v in _KIND_TO_CHANNEL.items()}


class HelperObject(SceneObject):
    """
    Вспомогательный объект (TD-4): камера, источник света, пустышка, линейки, гизмо.
    Стоит в сцене (позиция от узла), но собственной геометрии для рендера НЕ даёт —
    provide() честно отвечает UnsupportedError. В финальный кадр не рендерится
    (только вьюпорт редактора).
    """
    __slots__ = ()
    type_name = "helper"
    viewport_only = True                # не участвует в финальном рендере


class Empty(HelperObject):
    """Дамми/маркер/контейнер группы — без геометрии."""
    persist = ("name",)  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("name",)

    def __init__(self, name="empty"):
        self.name = name

    def __repr__(self):
        return "Empty(%r)" % self.name


# ─────────────────────────────────────────────────────────────────────────────
# КОНСТРЕЙНТЫ (TD-4.6): решатели, подмешивающие ориентацию в мировую матрицу узла.
#
# Констрейнт — Attachable (живёт на узле, своей позиции в сцене не имеет). На каждом
# пересчёте мировой матрицы узел спрашивает свой констрейнт: «какой поворот подмешать?»
# Базовый класс задаёт интерфейс; наследники реализуют разные решатели (look-at сейчас,
# цепочки/позиция/орбита — потом), не переделывая узел.
# ─────────────────────────────────────────────────────────────────────────────

class Constraint(Attachable):
    """
    База решателя ориентации/позиции узла. Наследник реализует
    `solve_rotation(node, parent_world) -> Quat | None` — какой МИРОВОЙ поворот
    должен иметь узел (None = не вмешиваться, оставить собственный TRS-поворот).
    """
    __slots__ = ()
    type_name = "constraint"

    def solve_rotation(self, node, parent_world):
        return None


class LookAtConstraint(Constraint):
    """
    Смотреть на цель (3ds Max Look-At / Target). Разворачивает узел так, чтобы его
    −Z (взгляд камеры) указывал на target-узел; +Y тянется к up. Даёт Target Camera
    и Target Spot без ручного подбора поворота.

    up_node (необязательно) — узел, задающий «верх» динамически; иначе `up`; `up=None` — вертикаль сцены
    узла (АРХ_ОСИ).
    """
    persist = ("target", "up", "up_node")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("target", "up", "up_node")
    type_name = "look_at"

    def __init__(self, target, up=None, up_node=None):
        if not isinstance(target, Node):
            raise MalformedError("LookAtConstraint: the target is a node (Node)")
        self.target = target
        self.up = Vec3(*up) if up is not None else None
        self.up_node = up_node

    def solve_rotation(self, node, parent_world):
        # мировая позиция наблюдателя (из уже собранной родительской матрицы + локали)
        lt = node._t
        ox = parent_world.m[0]*lt.x + parent_world.m[1]*lt.y + parent_world.m[2]*lt.z + parent_world.m[3]
        oy = parent_world.m[4]*lt.x + parent_world.m[5]*lt.y + parent_world.m[6]*lt.z + parent_world.m[7]
        oz = parent_world.m[8]*lt.x + parent_world.m[9]*lt.y + parent_world.m[10]*lt.z + parent_world.m[11]
        # мировая позиция цели (её собственная мировая матрица; возможная рекурсия
        # ловится полом-в-единицу в climb — кольцо сжигает серотонин, не виснет)
        tw = self.target.world_matrix()
        tx, ty, tz = tw.m[3], tw.m[7], tw.m[11]
        fwd = Vec3(tx - ox, ty - oy, tz - oz)
        if fwd.length() < 1e-9:
            return None                              # цель в точке наблюдателя — не крутим
        up = self.up if self.up is not None else node._scene.axes.up
        if self.up_node is not None:
            uw = self.up_node.world_matrix()
            up = Vec3(uw.m[3] - ox, uw.m[7] - oy, uw.m[11] - oz)
        world_rot = Quat.look_rotation(fwd, up)
        # solve_rotation обязан вернуть ЛОКАЛЬНЫЙ поворот (узел строит world = parent @ local).
        # Снимаем родительский поворот: local_rot = inverse(parent_rot) * world_rot.
        pr = _mat3_to_quat(parent_world.m)
        return pr.conjugate() * world_rot

    def __repr__(self):
        return "LookAtConstraint(→ %r)" % self.target.name


# ─────────────────────────────────────────────────────────────────────────────
# 6. NODE — узел сценографа. Трансформ (TRS) + родитель + дети + payload.
#    Мировая матрица: ЛЕНИВО, кэш с ВЕРСИОННОЙ инвалидацией → правка O(1)
#    (без обхода поддерева), запрос O(глубины) с дешёвым кэшем.
#    Раздельная dirty-инвалидация: трансформ ≠ геометрия ≠ материал.
# ─────────────────────────────────────────────────────────────────────────────

def _shadow_flags(node, cast_shadows=True, receive_shadows=True):
    """Флаги теней узла (АРХ_СВЕТ_КАМЕРЫ §3) — сахар `add_*`: отбрасывает / принимает тень."""
    node.cast_shadows = bool(cast_shadows)
    node.receive_shadows = bool(receive_shadows)
    return node


#: ключи узла, которые принимают add_* генераторов и контейнеров (поза и флаги теней)
_NODE_KEYS = ("translation", "rotation", "scale", "cast_shadows", "receive_shadows")


def _node_kw(kw):
    """Ключи узла из `add_*` (**kw): только поза и флаги теней; чужой ключ — отказ (опечатка не
    должна молча пропадать). Одно место для генераторов (`factory`) и контейнеров (`multi`)."""
    bad = [k for k in kw if k not in _NODE_KEYS]
    if bad:
        raise MalformedError("add_*: unknown keys %s (node: %s)" % (", ".join(sorted(bad)),
                                                                        ", ".join(_NODE_KEYS)))
    return kw


class Node:
    """Узел сценографа: имя, поза (translation/rotation/scale через `Scene.set_transform`), родитель
    и дети, полезная нагрузка `payload` (геометрия, камера, свет, CAD-тело…), материал, флаги теней,
    соль палитры (`color_salt` — цвет и имена разметки). Создаёт и правит его только `Scene`."""
    __slots__ = ("id", "name", "_t", "_r", "_s",
                 "_local", "_local_dirty", "_local_version",
                 "_world", "_world_src", "_world_version",
                 "_geom_dirty", "parent", "children", "_payload", "material",
                 "_scene", "_constraint", "cast_shadows", "receive_shadows", "color_salt")

    def __init__(self, scene, node_id, name, payload=None,
                 translation=None, rotation=None, scale=None):
        self._scene = scene
        self.id = node_id
        self.color_salt = 0          # соль палитры (ТЗ_ДИАГНОСТИКА Д4) — выдаёт сцена, не меняется
        self.name = name
        self._t = translation if translation is not None else Vec3(0.0, 0.0, 0.0)
        self._r = rotation if rotation is not None else Quat.identity()
        self._s = scale if scale is not None else Vec3(1.0, 1.0, 1.0)
        self._local = None
        self._local_dirty = True
        self._local_version = 0
        self._world = None
        self._world_src = None
        self._world_version = 0
        self._geom_dirty = True        # для EvaluatableSource (позже); Mesh = no-op
        self.parent = None
        self.children = []
        self.payload = payload
        self.material = None
        self._constraint = None        # решатель ориентации (TD-4.6), None = нет
        self.cast_shadows = True       # отбрасывает тень (АРХ_СВЕТ_КАМЕРЫ §3)
        self.receive_shadows = True    # принимает тень

    @property
    def payload(self):
        return self._payload

    @payload.setter
    def payload(self, obj):
        """Начинка узла. Любая замена (стек модификаторов, операции, загрузка) сообщает объекту оси сцены
        (`on_axes`, АРХ_ОСИ §4.1) — одно место вместо каждой операции."""
        hook = getattr(obj, "on_axes", None)
        sc = self._scene
        if hook is not None and sc is not None and getattr(sc, "_axes", None) is not None:
            hook(sc._axes)
        if self.parent is not None and sc is not None:
            old = getattr(self._payload, "_residency", None)
            new = getattr(obj, "_residency", None)
            if old is not new:
                with sc._process() as h, h.transaction():
                    if new is not None:
                        new.link(sc, h, 1)
                    if old is not None:
                        old.link(sc, h, -1)
        self._payload = obj

    # ——— трансформ (внутреннее; правки идут через Scene API) ———————————————————

    def _touch_local(self):
        self._local_dirty = True
        self._local_version += 1       # версия растёт → дети заметят и пересчитают

    def world_matrix(self):
        """Ленивая мировая матрица с версионным кэшем (итеративно, без рекурсии)."""
        sc = self._scene
        # Констрейнты раскрываются рекурсивно (target.world_matrix()); чтобы счётчик
        # глубины §15 был ОБЩИМ для всей рекурсии (иначе кольцо рушит питон-стек до
        # выгорания), вне процесса открываем свой — вложенные вызовы подхватят его
        # существо через _active_h (процесс реентрантен).
        if sc._active_h is None:
            with sc._process():
                return self.world_matrix()
        h = sc._active_h
        chain = []
        nd = self
        while nd is not None:
            # заряд ВНУТРИ климба (§20 самовооружение): если в parent-указателях
            # кольцо (в норме ловит set_parent, но полагаться нельзя) — климб не
            # висит, а жжёт серотонин пол-в-единицу и дохнет EffortExhausted.
            # Экспоненту НЕ берём: честный риг глубиной ~100 нормален, 2^100 убил бы
            # честное; линейный пол корректен — кольцо сжигает запас, глубина копеечна.
            h.stress()
            chain.append(nd)
            nd = nd.parent
        for nd in reversed(chain):     # от корня к self
            if nd._local_dirty or nd._local is None:
                nd._local = Mat4.from_trs(nd._t, nd._r, nd._s)
                nd._local_dirty = False
            if nd.parent is None:
                pw = Mat4.identity(); pv = 0
            else:
                pw = nd.parent._world; pv = nd.parent._world_version
            # КОНСТРЕЙНТ (TD-4.6): подмешать решённую ориентацию. Констрейнт зависит
            # от ЧУЖИХ узлов (цели) → его результат нельзя кэшировать по локальной
            # версии; пересобираем локаль каждый раз, когда констрейнт активен.
            # Кольцо констрейнтов (A→B, B→A) раскрывается через target.world_matrix()
            # → та же рекурсия. Ловим её §15: заряд ЭКСПОНЕНТОЙ глубины ДО раскрытия —
            # кольцо углубляет счётчик и сгорает на экспоненте, а не виснет питон-стеком.
            con = nd._constraint
            if con is not None:
                with h.descend():                  # §15: экспонента глубины констрейнт-рекурсии
                    rot = con.solve_rotation(nd, pw)
                if rot is not None:
                    local = Mat4.from_trs(nd._t, rot, nd._s)
                else:
                    local = nd._local
                nd._world = pw @ local
                nd._world_version += 1
                nd._world_src = None       # constrained: кэш недействителен
                h.stress()
                h.stress_amount(1)
                continue
            src = (nd._local_version, pv)
            if nd._world is None or nd._world_src != src:
                nd._world = pw @ nd._local
                nd._world_version += 1
                nd._world_src = src
                h.stress()
                h.stress_amount(1)
        return self._world

    @property
    def translation(self):
        return self._t

    @property
    def rotation(self):
        return self._r

    @property
    def scale(self):
        return self._s

    def __repr__(self):
        return "Node(#%d %r, payload=%r, kids=%d)" % (
            self.id, self.name, self.payload, len(self.children))


# ─────────────────────────────────────────────────────────────────────────────
# 7. SCENE — корень + ЕДИНЫЙ API ПРАВОК + существо вегетатики.
#    Через этот API ходят И декодер, И внешний пользователь: каждая правка =
#    вход от недоверенного, душится серотонином/кортизолом. Декодер = просто
#    «доверенный редактор», который мы написали, но учёт один на оба пути.
# ─────────────────────────────────────────────────────────────────────────────

# грубая оценка памяти одного узла (объект Node + служебное) для учёта кортизолом
_NODE_BYTES = 256


def _scene_op(method):
    """Декоратор публичной операции Scene = ПРОЦЕСС (§8). Если процесс уже открыт
    (сессия правок / рендер / декод) — переиспользуем его существо; иначе заводим
    разовое существо (микро-процесс) и хороним на выходе. Существо подхватывает
    живую память сцены (§16). НЕ для генераторов (см. iter_nodes)."""
    def wrapper(self, *a, **kw):
        own = self._active_h is None
        if own:
            self._active_h = self._new_creature()
        try:
            return method(self, *a, **kw)
        finally:
            if own:
                self._active_h = None
    wrapper.__name__ = getattr(method, "__name__", "op")
    wrapper.__doc__ = method.__doc__
    wrapper.__wrapped__ = method       # сигнатура операции — у `inspect` (документ возможностей)
    return wrapper


def _proc_fn(fn):
    """Обёртка модульной функции, первый аргумент которой — scene. Открывает
    процесс (§8) с существом, подхватывающим живую память сцены; хоронит на выходе.
    Реентрантно (вложенный вызов переиспользует существо внешнего процесса)."""
    def wrapper(scene, *a, **kw):
        with scene._process():
            return fn(scene, *a, **kw)
    wrapper.__name__ = getattr(fn, "__name__", "fn")
    wrapper.__doc__ = fn.__doc__
    wrapper.__wrapped__ = fn           # сигнатура функции — у `inspect` (документ возможностей)
    return wrapper


def _op_replace_payload(self, node, newobj):
    """Заменить начинку узла произвольным объектом (не обязательно мешем)."""
    if not is_geometry(newobj):
        raise MalformedError("the payload must provide triangles")
    node.payload = newobj
    return node


def is_geometry(obj):
    """
    Умеет ли объект отдать ТРЕУГОЛЬНИКИ (меш, примитив-генератор, CAD).
    Публичная замена `isinstance(payload, Mesh)`: в объектной модели начинкой узла
    может быть что угодно, лишь бы оно реализовало provide("triangles").
    """
    # All MeshFacade objects provide triangles. Asking for their full channel
    # list would run the stack before the caller can supply its process budget.
    return isinstance(obj, SceneObject) and (isinstance(obj, MeshFacade) or "triangles" in obj.provides())


def histories(obj, h):
    """Owners of construction histories, including modifier bases and grouped bodies."""
    if hasattr(obj, "stack_report"):
        yield obj
        base = getattr(obj, "base", None)
        if isinstance(base, MeshFacade):
            with h.descend():
                yield from histories(base, h)
    for child in getattr(obj, "bodies", ()):
        with h.descend():
            yield from histories(child, h)


def _geom_nodes(scene, node=None):
    """
    Узлы поддерева, чьи объекты умеют отдать ТРЕУГОЛЬНИКИ (объектная модель TD-4).
    Это меш, примитив-генератор, CAD — кто угодно, кто реализует provide("triangles").
    Заменяет прежнее `isinstance(payload, Mesh)`: рендереры/экспортёры не знают,
    кто перед ними.
    """
    return [nd for nd in scene.iter_nodes(node)
            if is_geometry(nd.payload)]
