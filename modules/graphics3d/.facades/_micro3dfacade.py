# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Фасад 3D под CadQuery, trimesh и Blender (bpy) — поверх micro3d.

**Под что маскируется** (ресерч + замер на qwen3.8-27b и gemma-4-31b):

    cq / cadquery   деталь: эскиз → выдавливание → отверстия → фаски → булеан
    trimesh         меш, форматы, луч, починка, быстрая картинка
    bpy (+ bmesh, mathutils)   сцена, поли-правка, модификаторы, материалы, свет,
                    камеры, рендер, композитор
    m3d             родной цикл агента micro3d: отчёт, проверка, разметка, виды, текст

**Один фасад, одна сцена на прогон.** Язык не передаёт объект одного фасада другому: будь
маски тремя фасадами, деталь CadQuery нельзя было бы отрендерить через bpy, а имя грани с
картинки — применить в другой маске. Поэтому все входы — точки ОДНОГО фасада, и все они
работают с одной сценой micro3d (ключ — `milieu.serotonin`, см. `_мир`).

**Оси.** Мир сцены — система масок: Z вверх (так у CadQuery, Blender и trimesh). micro3d
сам — Y вверх: его генераторы стоят по Y, виды и glTF — Y вверх. Поэтому:

    генератор micro3d под маской   поворот узла +90° вокруг X (ось Y генератора → Z);
                                   масштаб переставляется (sx, sz, sy) — см. `_Поза`
    рендер, виды, glTF, 3MF        контейнер всех узлов масок поворачивается −90° вокруг X
                                   на время вызова (`_в_осях_micro3d`): Z маски → Y micro3d
    текст, меры, STL/OBJ/PLY/DXF   как есть — мир и есть система масок

**Отчёт — по-английски.** Либа собирает текст отчёта перекрываемыми классами
(`ChangesText`, `ReportText`): фасад даёт английских наследников, коды стека и находки
проверки переводит таблицами. Имена граней, узлов и материалов — как их дал пользователь.

**Чего нет — не перечисляем** (правило программы): в описаниях только то, что есть. При
обращении к отсутствующему — отказ в духе оригинала с рецептом.

**Язык** (пробы этапа 0): нет `import`, нет `[]` и `for` у объектов фасада, нет `lambda`,
`try`, `with`. Коллекции Blender — объекты с `.get/.new/.values`; словари (`inputs`) —
настоящие словари.
"""

_ИМЕНА_КИТА = ("Facade", "FacadeRefusal", "Group", "typhon_type", "typhon_visible",
               "typhon_constructor", "typhon_getitem", "typhon_setitem", "typhon_delitem",
               "typhon_len", "typhon_iter", "typhon_next", "typhon_contains", "typhon_operator",
               "typhon_unary", "typhon_compare", "typhon_repr", "typhon_str", "typhon_exclude",
               "typhon_release", "NOT_MINE", "STOP", "is_script_file", "script_file_read",
               "script_file_write", "script_file_name", "ScriptFileToken")
try:
    from typhon_heavy import facade_kit as _кит
    from typhon_heavy.errors import TyphonError as _ОшибкаТайфона
except ImportError:                                            # голый Python
    import facade_kit as _кит
    _ОшибкаТайфона = None
(Facade, FacadeRefusal, Group, typhon_type, typhon_visible, typhon_constructor, typhon_getitem,
 typhon_setitem, typhon_delitem, typhon_len, typhon_iter, typhon_next, typhon_contains,
 typhon_operator, typhon_unary, typhon_compare, typhon_repr, typhon_str, typhon_exclude,
 typhon_release, NOT_MINE, STOP, is_script_file, script_file_read, script_file_write,
 script_file_name, ScriptFileToken) = (getattr(_кит, _и) for _и in _ИМЕНА_КИТА)


def _усыновить(сам, готовый):
    """Конструктор типа (0.11): объект уже создан языком; состояние собранного кодом
    фасада объекта переносится в него."""
    for к, з in готовый.__dict__.items():
        if к not in ("milieu", "_typhon_handle"):
            сам.__dict__[к] = з

import math
from copy import copy

from contextlib import ExitStack, contextmanager
import warnings
import weakref
from typing import Union

# ⚠ Возврат «одно из» — только union-ом из typing: строка "Any" или `object` механика сверяет
# по имени класса и роняет вызов («объявил возврат Any, а вернул Material»), а union она
# не углубляет (проверка возврата поверхностная).
_ЭЛЕМЕНТ_BPY = Union["Object", "Material", "Mesh", "Modifier", "Node",
                     "Image", "World", "Light", "Camera", "Constraint",
                     "Collection", "NodeLink", "NodeSocket", "ColorRampElement", "Scene", None]
_ЗНАЧЕНИЕ = Union[float, int, str, bool, tuple, None]

import array as _array

# ⚠ Либа — статическим импортом под её собственным именем `micro3d` (так линтер системы
# узнаёт либы модуля: папка `lib/micro3d/` с LIB.toml). Подключатель модуля кладёт `lib/` в
# путь воркера и ставит дверь в `micro3d.core.host` до загрузки фасада; в голом Python
# `micro3d` просто лежит в пути.
import micro3d as _m
from micro3d.cad import select as _выбор_либы
from micro3d.cad import datums as _датумы_либы
from micro3d.brep import query as _запрос_brep
from micro3d.render import views as _виды_либы
from micro3d.render.cutout import check_render_seed as _проверить_зерно
from micro3d.render.scene_post import (
    MAX_SCENE_POST_EFFECTS as _МАКС_ЭФФЕКТОВ_СЦЕНЫ,
    SCENE_POST_EFFECTS as _ПОСТ_СЦЕНЫ,
    scene_post_spec as _настройки_эффекта,
)
from micro3d.core import host as _дверь_либы
from micro3d.core.persist import persist_args_of as _поля_записи
from micro3d.materials.graph import Node as _УзелГрафа
from micro3d.mesh.geometry import _KernelGeometry
from micro3d.scene.factory import _op_replace as _заменить_меш
from micro3d.scene.modify import mesh_boolean_result as _результат_мешей
from micro3d.core.linalg import _mat4_inverse
from micro3d.core.persist import persist_args_of as _сохраняемые_аргументы
from micro3d.io.m3d import _selection as _точная_выборка
from micro3d.image import png as _png_либы
from micro3d.image import exr as _exr_либы
from micro3d.image import hdr as _hdr_либы

# Общая либа масок (оси, позы, виды, английский отчёт) — та же, что у тулов модуля.
import micro3d_masks as _маски
from micro3d_masks import report as _отчёт_масок
from micro3d_masks import files as _файлы_масок
from micro3d_masks import blender as _блендер
from micro3d_masks import visibility as _охват


# ═════════════════════════ пороги по методу §10 канона ═════════════════════════
#
# Сторона кадра в пикселях. В жизни сотни-тысячи; ×10 от 8K — 17 бит.
БИТ_СТОРОНЫ = 17
# Сэмплы рендера на сторону пикселя. В жизни 1–16; ×10 от 64 — 10 бит.
БИТ_СЭМПЛОВ = 10
# Число видов, сегментов, копий в массиве. В жизни единицы-сотни; ×10 от 10 000 — 17 бит.
БИТ_СЧЁТА = 17

# Вид по умолчанию для своих картинок и разметки.
РАЗМЕР_ВИДА = 256

# Отчёт помещается в один кадр печати Typhon (64 КиБ) и оставляет место в ответе
# run_python (20 000 символов по умолчанию) для прогресса и имён файлов.
БАЙТ_СВОДКИ = 16 * 1024


# ═════════════════════════ отказы ═════════════════════════

def _отказ(текст):
    raise FacadeRefusal("value", текст)


def _не_тот_тип(текст):
    raise FacadeRefusal("type", текст)


def _число(значение, что):
    if isinstance(значение, bool) or not isinstance(значение, (int, float)):
        _не_тот_тип("%s must be a number" % что)
    x = float(значение)
    if x != x or x in (float("inf"), float("-inf")):
        _отказ("%s must be a finite number" % что)
    return x


def _целое(значение, что):
    if isinstance(значение, bool) or not isinstance(значение, int):
        if isinstance(значение, float) and значение.is_integer():
            return int(значение)
        _не_тот_тип("%s must be a whole number" % что)
    return значение


def _зерно_выборок(значение):
    try:
        return _проверить_зерно(значение)
    except _m.MalformedError as error:
        _отказ(str(error))


def _флаг(значение, что):
    if not isinstance(значение, bool):
        _не_тот_тип("%s must be True or False" % что)
    return значение


def _строка(значение, что):
    if not isinstance(значение, str):
        _не_тот_тип("%s must be text" % что)
    return значение


def _вектор(значение, что, n=3):
    """Кортеж из n чисел. Принимает список, кортеж и объект с `to_tuple` (Vector)."""
    if hasattr(значение, "_кортеж"):
        значение = значение._кортеж()
    if not isinstance(значение, (list, tuple)) or len(значение) != n:
        _не_тот_тип("%s must be %d numbers, such as %s" % (
            что, n, "(0, 0, 1)" if n == 3 else "(0, 0)" if n == 2 else "(1, 1, 1, 1)"))
    return tuple(_число(x, что) for x in значение)


def _вектор_или_число(значение, что):
    """Масштаб: одно число на все оси или три."""
    if isinstance(значение, (int, float)) and not isinstance(значение, bool):
        x = _число(значение, что)
        return (x, x, x)
    return _вектор(значение, что)


# ═════════════════════════ состояние прогона ═════════════════════════
#
# ⚠ Ключ — `milieu.serotonin`: `Milieu` со `__slots__` и без слабых ссылок, а его счётчик
# серотонина — один объект на прогон и слабую ссылку даёт (TyphonHeavy 0.7.1 и 0.8.0).
#
# ⚠ Организм в состоянии НЕ хранится: Organism держит тот же Serotonin, и значение
# слабого словаря держало бы свой ключ вечно — сцена жила бы после прогона. Организм
# подставляется на время вызова (`_войти` / `_выйти`).

_МИРЫ = weakref.WeakKeyDictionary()


class _Учёт:
    """Связь существ micro3d с организмом прогона.

    Серотонин: каждая капля существа уходит организму как есть. Кортизол: заряд и отпуск
    существ — насквозь, а после вызова фасада у организма остаётся память снимков и сцены
    (`Scene._live_bytes`, честный размер геометрии). Без этой сверки буферы рендера
    висели бы вечно: существо процесса умирает, не отпустив их (замер этапа 0)."""

    __slots__ = ("организм", "держим", "глубина", "архив", "снимки")

    def __init__(self):
        self.организм = None
        self.держим = 0
        self.глубина = 0
        self.архив = 0
        self.снимки = {}

    def сохранить(self, владелец, размер):
        """Старые версии доступны до исчезновения последнего указателя."""
        def забыть(ключ):
            self.архив -= self.снимки.pop(ключ, 0)
        ключ = weakref.ref(владелец, забыть)
        self.снимки[ключ] = self.снимки.get(ключ, 0) + размер
        self.архив += размер

    def стресс(self, капля):
        о = self.организм
        if о is not None and капля > 0:
            о.stress(капля)

    def заряд(self, n):
        о = self.организм
        if о is None or n <= 0:
            return
        о.charge(n)
        self.держим += n

    def отпуск(self, n):
        о = self.организм
        if о is None or n <= 0:
            return
        отпустить = n if n < self.держим else self.держим
        if отпустить > 0:
            о.release(отпустить)
            self.держим -= отпустить

    def свести(self, живая):
        """Удержать память сцены и доступных версий между вызовами."""
        живая += self.архив
        if self.держим > живая:
            лишнее = self.держим - живая
            self.отпуск(лишнее)
        elif self.держим < живая:
            недостача = живая - self.держим
            self.заряд(недостача)


class _Мост(_m.Homeostasis):
    """Существо micro3d, чьи гормоны текут в организм прогона.

    ⚠ Серотонин в `Homeostasis` списывается прямой записью `self._sero -= …` в десятке
    мест (пол, упорство, величина, разрядность, страх величины). Переопределить методы мало:
    мост — СВОЙСТВО `_sero` поверх слота базы. Запас постоянный и большой, каждая запись
    ниже запаса — капля организму. Проверки базы (`if self._sero <= 0`) не срабатывают:
    выгорание — дело организма, он остановит прогон сам.

    ⚠ Кортизол — так же свойством `_cortisol_live`: база двигает его и методами, и прямой
    записью."""

    __slots__ = ("_учёт", "_живая")

    ЗАПАС = 10 ** 15
    interruption_errors = () if _ОшибкаТайфона is None else (_ОшибкаТайфона,)

    def __init__(self, limits):
        object.__setattr__(self, "_учёт", None)
        object.__setattr__(self, "_живая", 0)
        super().__init__(limits)

    @property
    def _sero(self):
        return self.ЗАПАС

    @_sero.setter
    def _sero(self, значение):
        учёт = self._учёт
        if учёт is not None and значение < self.ЗАПАС:
            капля = self.ЗАПАС - значение
            учёт.стресс(капля)

    @property
    def _cortisol_live(self):
        return self._живая

    @_cortisol_live.setter
    def _cortisol_live(self, значение):
        было = self._живая
        учёт = self._учёт
        if учёт is not None:
            if значение > было:
                учёт.заряд(значение - было)
            elif значение < было:
                учёт.отпуск(было - значение)
        self._живая = значение


class _Сцена(_m.Scene):
    """Сцена прогона: существа рождаются мостами."""

    __slots__ = ("_учёт_фасада",)

    def __init__(self, учёт, **кв):
        object.__setattr__(self, "_учёт_фасада", учёт)
        super().__init__(**кв)

    def _new_creature(self, log_px=None):
        h = _Мост(self._limits)
        if log_px is not None:
            h.bits_cost(log_px, 30)
        # Стартовая занятость — без заряда: живую память сцены уже держит организм.
        h._живая = self._live_bytes
        h._учёт = self._учёт_фасада
        return h


class _Мир:
    """Всё, что живёт один прогон: сцена, контейнер узлов масок, журнал отчёта, состояние
    масок. Создаётся лениво, при первом обращении к любой маске."""

    def __init__(self):
        self.учёт = _Учёт()
        self.съёмка = False
        self.сцена = _Сцена(self.учёт)
        self.сцена.check.on_render = False          # проверку перед кадром даём сами — по-английски
        # контейнер масок — общей либой: в нём таблица осей сцены (умолчание процесса)
        self.контейнер = _маски.container(self.сцена)
        self.оси = _маски.prepare(self.сцена)
        self.важное = {}
        self.журнал = []              # тексты отчётов с прошлого m3d.report()
        self.единицы = None           # кто первым открыл сцену: "cq" → мм, "bpy" → м
        self.объекты = {}             # id узла → _Поза (трансформ маски, поправка осей)
        self.имена = {}               # имя узла → счётчик (Cube, Cube.001…)
        self.bpy = None               # состояние маски bpy (лениво)
        self.cq_номер = 0
        self.trimesh_номер = 0
        self.знаки = {}               # служебные данные масок по узлу (id → dict)

    # ── имена узлов ──

    def имя(self, основа):
        """Уникальное имя узла в духе Blender: Cube, Cube.001, Cube.002."""
        основа = основа or "object"
        занятые = {nd.name for nd in self.сцена.iter_nodes(self.контейнер)}
        if основа not in занятые:
            return основа
        k = 1
        while True:
            кандидат = "%s.%03d" % (основа, k)
            if кандидат not in занятые:
                return кандидат
            k += 1

    def единицы_от(self, маска):
        if self.единицы is None:
            self.единицы = маска
            _маски.set_units(self.сцена, маска)

    # ── узлы масок ──

    def узлы(self):
        """Узлы масок (дети контейнера, всё поддерево) — без самого контейнера."""
        return [nd for nd in self.сцена.iter_nodes(self.контейнер) if nd is not self.контейнер]


def _мир(milieu):
    ключ = milieu.serotonin
    мир = _МИРЫ.get(ключ)
    if мир is None:
        мир = _Мир()
        _МИРЫ[ключ] = мир
    # таблица осей — этой сцены (micro3d_masks: свойство сцены, действует контекстом)
    _маски.activate(мир.оси)
    return мир


# ═════════════════════════ поза узла маски — из общей либы масок ═════════════════════════
#
# Оси, поправка генератора, Эйлер и кватернионы живут в `micro3d_masks` (одна таблица осей на
# фасад и тулы модуля). Здесь — короткие имена, которыми пользуется код масок.

_БЕЗ_ПОВОРОТА = _маски.IDENTITY
_кватернион_из_эйлера = _маски.euler_to_quat
_умн = _маски.quat_mul
_эйлер_из_кватерниона = _маски.quat_to_euler
_кватернион_из_осей = _маски.quat_from_axes
_в_мир = _маски.to_lib
_из_мира = _маски.from_lib


class _Поза(_маски.Pose):
    """Поза маски общей либы под русскими именами кода масок."""

    узел = property(lambda self: self.node)
    фикс = property(lambda self: self.fix, lambda self, v: setattr(self, "fix", bool(v)))
    loc = property(lambda self: self.location,
                   lambda self, v: setattr(self, "location", tuple(v)))
    rot = property(lambda self: self.rotation,
                   lambda self, v: setattr(self, "rotation", tuple(v)))

    def поворот_маски(self):
        return self.mask_rotation()

    def применить(self, сцена):
        self.apply(сцена)


def _поза(мир, узел):
    п = мир.объекты.get(узел.id)
    if п is None:
        п = мир.объекты[узел.id] = _Поза.read(узел)
    return п


def _осадить_фиксы(мир):
    """Генераторы, ставшие мешами, — поправку осей в вершины (см. micro3d_masks.settle_fix)."""
    for nid, п in list(мир.объекты.items()):
        if п.fix and not _маски.needs_fix(п.node.payload):
            with мир.сцена.edit():
                _маски.settle_fix(мир.сцена, п.node, п)


# ═════════════════════════ вход и выход вызова ═════════════════════════

def _войти(milieu):
    мир = _мир(milieu)
    мир.учёт.организм = milieu.organism
    мир.учёт.глубина += 1
    return мир


def _выйти(мир):
    мир.учёт.глубина = max(0, мир.учёт.глубина - 1)
    if мир.учёт.глубина > 0:
        return
    try:
        мир.учёт.свести(мир.сцена._live_bytes)
    finally:
        мир.учёт.организм = None


@contextmanager
def _процесс(milieu):
    """Подключить организм и для работы вне действия, например для копии аргумента."""
    мир = _войти(milieu)
    try:
        with мир.сцена._process() as h:
            yield h
    finally:
        _выйти(мир)


def _копия(milieu, объект):
    with _процесс(milieu):
        return _без_чужих_слов(_файлы_масок.copy_object, _мир(milieu).сцена, объект)


def _меры(milieu, узел):
    """Меры тела узла в мире (micro3d `Scene.measure`, 11.11): замкнутость, объём, площадь."""
    мир = _мир(milieu)
    return _делать(milieu, lambda: мир.сцена.measure(узел), менять=False)


def _меры_объекта(milieu, узел):
    if узел is None:
        _отказ("provide one object or its name")
    if isinstance(узел.payload, _m.MultiObject) and len(узел.payload.bodies)>1:
        return _меры_слитого(milieu, узел)
    return _меры(milieu, узел)


def _значения_мер(м):
    """Единицы сцены. Дельты квадратуры не являются границами погрешности."""
    if м.box is None:
        _отказ("measurements need a geometry object with faces")
    return {"volume": м.volume, "area": float(м.area), "closed": bool(м.closed),
            "construction_ok": bool(м.construction_ok), "method": м.method,
            "by_mesh": bool(м.by_mesh), "unit": float(м.unit),
            "integration_delta": list(м.integration_delta) if м.integration_delta is not None else None}


_СПРАВКА_МЕР = (
    "One measurement in scene units. Returns volume (None if unavailable), area, closed, "
    "construction_ok, unit (metres per scene unit), by_mesh and method: formula (profile), "
    "boundary (B-rep integrals), integration (adaptive quadrature) or mesh (triangle approximation). "
    "integration_delta is [volume, area] convergence change or None, not an error bound.")


def _масса_треугольников(вершины, треугольники):
    """Объём (со знаком) и центр масс замкнутой сетки — суммой тетраэдров от начала."""
    V = 0.0
    c = [0.0, 0.0, 0.0]
    for a, b, d in треугольники:
        p, q, r = вершины[a], вершины[b], вершины[d]
        v = (p[0] * (q[1] * r[2] - q[2] * r[1]) - p[1] * (q[0] * r[2] - q[2] * r[0])
             + p[2] * (q[0] * r[1] - q[1] * r[0])) / 6.0
        V += v
        for i in range(3):
            c[i] += v * (p[i] + q[i] + r[i]) / 4.0
    if abs(V) < 1e-300:
        return 0.0, [0.0, 0.0, 0.0]
    return V, [x / V for x in c]


def _делать(milieu, работа, *арг, менять=True, **кв):
    """Единственная дверь в библиотеку.

    `менять=True` — действие над сценой: внутри `scene.track()`, отчёт уходит в журнал
    прогона (его выдаёт `m3d.report()`). Предупреждения либы ловятся всегда: правило либы —
    хост доводит их до агента, иначе Python покажет их раз и в stderr, которого агент не
    видит."""
    мир = _войти(milieu)
    try:
        with warnings.catch_warnings(record=True) as пойманные:
            warnings.simplefilter("always", _m.Micro3DWarning)
            if менять:
                rep = None
                try:
                    with мир.сцена.track() as rep:
                        итог = _без_чужих_слов(работа, *арг, **кв)
                        _осадить_фиксы(мир)
                finally:
                    if rep is not None and rep.error is not None:
                        мир.важное["error"] = "Action failed: %s" % str(rep.error)[:384]
                        мир.журнал.append(мир.важное["error"])
                    elif rep is not None and (rep.events or rep.warnings or rep.findings or rep.skipped
                                              or rep.cleared or rep.removed):
                        with мир.сцена._process() as h:
                            мир.журнал.append(_ОтчётТекстом().format(rep, h))
                        if rep.skipped:
                            мир.важное["check"] = "Checks skipped: " + ", ".join(rep.skipped)
                        for event in rep.events:
                            if event.get("kind") == "collapsed":
                                мир.важное["type"] = "%s → PolyMesh (generator parameters lost)" % event.get("node")
                            if event.get("code") == "RELATIONS_SKIPPED":
                                мир.важное["check"] = "RELATIONS_SKIPPED: batch size exceeds the per-object limit"
            else:
                итог = _без_чужих_слов(работа, *арг, **кв)
                свои = [w for w in пойманные if issubclass(w.category, _m.Micro3DWarning)
                        and not issubclass(w.category, _m.CheckWarning)]
                if свои:
                    мир.журнал.append("warnings (%d):\n%s" % (len(свои), "\n".join(
                        "  ! %s" % _предупреждение(w.category.__name__, str(w.message))
                        for w in свои)))
        return итог
    finally:
        _выйти(мир)


# ═════════════════════════ перевод — из общей либы масок ═════════════════════════

ЦВЕТА = _отчёт_масок.ЦВЕТА
_цвет = _отчёт_масок._цвет
_стек_строка = _отчёт_масок._стек_строка
_в_кавычках = _отчёт_масок._в_кавычках
_числа = _отчёт_масок._числа
_находка = _отчёт_масок._находка
_предупреждение = _отчёт_масок._предупреждение
_ИзмененияТекстом = _отчёт_масок._ИзмененияТекстом
_ОтчётТекстом = _отчёт_масок._ОтчётТекстом


# Ошибки ядра геометрии (имена либы с 04.11).
_ПРОБЕЛ_ЯДРА = _m.CoreGapError
_ОШИБКА_ЯДРА = _m.GeometryCoreError


def _без_чужих_слов(функция, *арг, **кв):
    """Вызов библиотеки с переводом её отказов: тексты либы — по-русски и с внутренними
    понятиями, к скрипту они не идут. Выгорание организма — не ошибка либы, оно проходит
    насквозь."""
    try:
        return функция(*арг, **кв)
    except FacadeRefusal:
        raise
    except _m.Micro3DError as e:
        # те же слова, что у тулов модуля (micro3d_masks.blender.refusal_text)
        текст = _блендер.refusal_text(e)
        if isinstance(e, _m.StackError) and текст is None:
            raise
        if текст is not None and текст.startswith("a face, edge or vertex name"):
            текст = ("a face, edge or vertex name was not found on this object; read the "
                     "names from m3d.report() or the markup picture")
        _отказ(текст or "the 3D operation could not be completed with these arguments")


# ═════════════════════════ файлы — только через шлюз среды ═════════════════════════

def _прочитать_файл(milieu, путь, *, оставить_заряд=False):
    _строка(путь, "file name")
    try:
        данные = bytes(milieu.sfs.read_bytes(путь))
        if not оставить_заряд:
            milieu.organism.release(len(данные))
        return данные
    except FileNotFoundError:
        _отказ("no such file: %r" % путь)
    except IsADirectoryError:
        _отказ("%r is a folder, not a file" % путь)
    except PermissionError:
        _отказ("file access to %r is restricted here" % путь)
    except OSError:
        _отказ("the file %r could not be read" % путь)


def _записать_файл(milieu, путь, данные):
    _строка(путь, "file name")
    milieu.organism.stress(len(данные))
    try:
        milieu.sfs.write_bytes(путь, bytes(данные))
    except IsADirectoryError:
        _отказ("%r is a folder, not a file" % путь)
    except PermissionError:
        _отказ("writing to %r is restricted here" % путь)
    except FileNotFoundError:
        _отказ("the folder for %r does not exist" % путь)
    except OSError:
        _отказ("the file %r could not be written" % путь)


def _папка(путь):
    i = max(путь.rfind("/"), путь.rfind("\\"))
    return путь[:i + 1] if i >= 0 else ""


def _расширение(путь):
    i = путь.rfind(".")
    j = max(путь.rfind("/"), путь.rfind("\\"))
    return путь[i:].lower() if i > j else ""


def _ресурсы(milieu, главный):
    """Ресурсы многофайлового формата (mtl, bin, текстуры) — дверью из папки главного файла,
    не выше неё."""
    папка = _папка(главный)

    def достать(отн):
        if not isinstance(отн, str) or отн.startswith(("/", "\\")) or ".." in отн.replace("\\", "/").split("/"):
            raise _m.MalformedError("resource outside the folder")
        return _прочитать_файл(milieu, папка + отн)
    return достать


# ═════════════════════════ картинки ═════════════════════════

def _png(milieu, кадр):
    """Кадр (Framebuffer, ElementBuffer или коллаж) → PNG байтами."""
    with _процесс(milieu) as запас, запас.scope():
        # RGBA8 и его копия, выход zlib и сборка PNG. Строки с фильтром учитывает кодек.
        размер = кадр.width * кадр.height * 4
        запас.stress_amount(размер / 8192)
        # Выход deflate может быть чуть длиннее несжатых строк. Уровень 6,
        # стандартные окно и таблица zlib требуют ещё около 256 КиБ состояния.
        строки = размер + кадр.height
        предел = строки + (строки >> 12) + (строки >> 14) + (строки >> 25) + 13
        запас.charge(2 * размер + 2 * предел + 272 * 1024)
        rgba = кадр.to_rgba8()
        return bytes(_png_либы.encode_png(кадр.width, кадр.height, 4, rgba, запас))


def _линейный_цвет(кадр, формат):
    """Плоскость RGBA самого кадра или его готового элемента color, без перехода через PNG."""
    if isinstance(кадр, _m.Framebuffer):
        return кадр.color
    if isinstance(кадр, _m.ElementBuffer):
        э = кадр.element
        if э.name == "color" and э.typecode == "f" and э.comps == 4:
            return кадр.data
    _отказ("this picture has no linear colour to save as %s; save it as PNG" % формат)


def _exr(milieu, кадр):
    """Линейный кадр → .exr (half, zip)."""
    w, h = кадр.width, кадр.height
    цвет = _линейный_цвет(кадр, "EXR")
    with _процесс(milieu) as запас, запас.scope():
        запас.stress_amount(w * h / 512)
        запас.charge(16 * w * h)
        каналы = {"R": цвет[0::4], "G": цвет[1::4], "B": цвет[2::4], "A": цвет[3::4]}
        return bytes(_exr_либы.encode_exr(w, h, каналы, запас))


def _hdr(milieu, кадр):
    w, h = кадр.width, кадр.height
    цвет = _линейный_цвет(кадр, "HDR")
    with _процесс(milieu) as запас, запас.scope():
        return bytes(_hdr_либы.encode_hdr(w, h, 4, цвет, запас))


def _сохранить_кадр(milieu, кадр, путь, формат=None):
    """Кадр в файл по расширению: .png, .exr, .hdr. Без пути — PNG байтами."""
    if путь is None:
        return _png(milieu, кадр)
    расш = (формат or _расширение(путь)).lower().lstrip(".")
    if расш in ("png", ""):
        данные = _png(milieu, кадр)
    elif расш in ("exr", "open_exr"):
        данные = _exr(milieu, кадр)
    elif расш in ("hdr", "radiance_hdr"):
        данные = _hdr(milieu, кадр)
    else:
        _отказ("pictures are saved as .png, .exr or .hdr here")
    _записать_файл(milieu, путь, данные)
    return данные


# ═════════════════════════ оси micro3d на время рендера и экспорта ═════════════════════════

def _в_осях_micro3d(мир):
    """Контейнер масок в осях либы на время рендера, видов, glTF и 3MF (общая либа)."""
    return _маски.in_lib_axes(мир.сцена, мир.контейнер)


# ═════════════════════════ виды ═════════════════════════

ВИДЫ = _маски.VIEWS


_РЕНДЕРЕРЫ = {
    "projection": "projection", "gpu": "gpu", "raycast": "raycast", "raytrace": "raytrace",
    "pathtrace": "pathtrace",
}


def _рендерер(имя):
    if имя not in _РЕНДЕРЕРЫ:
        _отказ("renderer is 'projection', 'gpu', 'raycast', 'raytrace' or 'pathtrace'")
    return {"projection": _m.ProjectionRenderer, "gpu": _m.FastNativeAcceleratedRenderer,
            "raycast": _m.RaycastRenderer, "raytrace": _m.RaytraceRenderer,
            "pathtrace": _m.PathtraceRenderer}[имя]()


def _манифест(ман):
    """Манифест коллажа → {короткое имя: {name, object, views: {вид: пикселей}}}."""
    out = {}
    for короткое, з in ман.items():
        out[str(короткое)] = {"name": з.get("name"), "object": з.get("node"),
                              "views": dict(з.get("views", {}))}
    return out


# ═════════════════════════ общее для входа m3d и масок ═════════════════════════



def _узел(мир, obj, что="object"):
    """Объект любой маски или имя → узел сцены."""
    if obj is None:
        return None
    if isinstance(obj, str):
        try:
            nd = _маски.select_named(мир.сцена, мир.контейнер, obj)
        except _m.MalformedError as error:
            _отказ(str(error))
        if nd is not None:
            return nd
        _отказ('no object named "%s"; objects: %s' % (
            obj, ", ".join('"%s"' % n.name for n in мир.узлы()[:20]) or "none yet"))
    узел_маски = getattr(obj, "_m3d_узел", None)
    if узел_маски is None:
        _не_тот_тип("%s must be a 3D object (a CadQuery result, a mesh, a Blender object) "
                    "or its name" % что)
    return узел_маски()


def _камера_вида(мир, имя_вида, w, h, projection="ortho", focus=None):
    """Временная камера (вне графа сцены), кадрирующая сцену с вида маски. Зовётся внутри
    `_в_осях_micro3d`."""
    if имя_вида not in ВИДЫ:
        _отказ("unknown view %r; views: %s. Omit view to use the active scene camera."
               % (имя_вида, ", ".join(ВИДЫ)))
    return _маски.view_camera(мир.сцена, имя_вида, w / float(h), projection, focus)


def _активная_камера(мир):
    try:
        return мир.сцена.active_camera()
    except _m.Micro3DError:
        return None


def _выбрать_камеру(мир, view, camera, w, h, projection):
    """Камера сцены, стандартный вид или резервный изометрический ракурс."""
    if isinstance(camera, _m.Node):
        return camera
    if view is not None and camera is not None:
        _отказ("choose a single camera= or view=, e.g. camera='Cam' or view='front'")
    if camera is None:
        if view is None or view == "active":
            return _активная_камера(мир) or _камера_вида(мир, "iso", w, h, projection)
        view = _строка(view, "view")
        if view in ВИДЫ:
            return _камера_вида(мир, view, w, h, projection)
        camera = view.removeprefix("camera:")
    camera = _строка(camera, "camera")
    камеры = мир.сцена.cameras()
    for узел in камеры:
        if узел.name == camera:
            return узел
    _отказ("unknown %s %r; cameras: %s. Use camera='Cam', view='camera:Cam' or view='front'; "
           "omit both for the active camera" %
           ("view" if view is not None else "camera", view if view is not None else camera,
            ", ".join(sorted(узел.name for узел in камеры)[:20]) or "none"))


@contextmanager
def _камера_кадра(мир, view, camera, w, h, projection):
    """Камера bpy под аспект кадра (sensor_fit AUTO), с восстановлением исходной оптики."""
    узел = _выбрать_камеру(мир, view, camera, w, h, projection)
    if мир.bpy is not None:
        с = мир.bpy
        имя_д = getattr(с, "знаки_камер", {}).get(узел.id)
        if имя_д in с.камеры:
            исходная = узел.payload
            узел.payload = с.камеры[имя_д].камера(w / float(h))
            try:
                yield узел
            finally:
                узел.payload = исходная
            return
    yield узел


def _есть_свет(мир):
    for nd in мир.узлы():
        if isinstance(nd.payload, _m.Light):
            return True
    return мир.сцена.environment is not None


def _размер(size, что="size"):
    if isinstance(size, (int, float)) and not isinstance(size, bool):
        w = h = _целое(size, что)
    else:
        if not isinstance(size, (list, tuple)) or len(size) != 2:
            _не_тот_тип("%s is a number or (width, height)" % что)
        w, h = (_целое(size[0], что), _целое(size[1], что))
    if w < 1 or h < 1:
        _отказ("%s must be at least 1 pixel" % что)
    return w, h


# ── постпроцесс: звенья по имени ──

_ПОСТ = {
    "denoise": "Denoise", "fireflies": "Fireflies", "ssao": "SSAO", "apply_ao": "ApplyAO",
    "bloom": "Bloom", "glare": "Glare", "fog": "Fog", "white_balance": "WhiteBalance",
    "auto_exposure": "AutoExposure", "vignette": "Vignette", "curves": "Curves",
    "levels": "Levels", "saturation": "Saturation", "contrast": "Contrast", "lut": "LUT",
    "chromatic_aberration": "ChromaticAberration", "grain": "Grain", "sharpen": "Sharpen",
    "resample": "Resample",
}


def _пост(milieu, post, *, сохраняется=False):
    """post=[{"effect": "bloom", "threshold": 1.0}, "denoise", …] → звенья цепочки либы."""
    if post is None:
        return None
    if isinstance(post, (str, dict)):
        post = [post]
    if not isinstance(post, (list, tuple)):
        _не_тот_тип("post is a list of effects, such as ['denoise', {'effect': 'bloom'}]")
    if сохраняется and len(post) > _МАКС_ЭФФЕКТОВ_СЦЕНЫ:
        _отказ("the saved postprocessing chain supports up to %d effects" % _МАКС_ЭФФЕКТОВ_СЦЕНЫ)
    звенья = []
    свои = tuple(getattr(_m, к) for к in set(_ПОСТ.values()))
    for p in post:
        if isinstance(p, свои):
            звенья.append(p)          # звено, собранное фасадом (композитор bpy)
            continue
        if isinstance(p, str):
            имя, пар = p, {}
        elif isinstance(p, dict):
            пар = dict(p)
            имя = пар.pop("effect", None) or пар.pop("name", None)
        else:
            _не_тот_тип("an effect is a name or a dict with 'effect'")
        if сохраняется and имя not in _ПОСТ_СЦЕНЫ:
            _отказ("effect %r cannot be saved with the scene; saved effects: %s"
                   % (имя, ", ".join(_ПОСТ_СЦЕНЫ)))
        if имя == "fxaa":
            звенья.append("fxaa")
            continue
        if имя not in _ПОСТ:
            _отказ("unknown effect %r; effects: %s" % (имя, ", ".join(sorted(_ПОСТ) + ["fxaa"])))
        if имя == "lut" and "path" in пар:
            пар["text"] = _прочитать_файл(milieu, пар.pop("path")).decode("utf-8", "replace")
        класс = getattr(_m, _ПОСТ[имя])
        try:
            звенья.append(класс(**пар))
        except TypeError:
            _отказ("wrong parameters for effect %r" % имя)
    return звенья


# ── ход рендера для хозяина (не для скрипта) ──
#
# Либа с 04.11 зовёт наблюдатель `on_progress(доля, ход)` по ходу кадра. Скрипту агента он
# не нужен (язык не передаёт функций в фасад, а ждать кадр ему некогда). Нужен ОКНУ модуля:
# процент, рамки тайлов, промежуточная картинка. Поэтому ручка — у двери хоста micro3d, которую
# ставит подключатель модуля (`micro3d.core.host.set_host`). Необязательные методы двери:
#
#   render_progress(событие)        событие — словарь: call, renderer, width, height, fraction
#                                   (0…1 или None), done, total, unit ("tiles" | "passes" |
#                                   "views" | "stages"), pass_index, tiles, new_tiles, active
#                                   ([(x0, y0, x1, y1)] в пикселях кадра), png (bytes или None)
#   render_progress_options()       → {"every": 0.05 | N, "frame": None | "frame" | "brackets"}
#                                   every — как progress_every либы (доля или каждые N единиц);
#                                   frame: None — только координаты (окно рисует само),
#                                   "frame" — PNG промежуточного кадра, "brackets" — PNG с
#                                   уголками вокруг тайлов в работе
#
# Нет метода — наблюдатель не ставится: путь либы прежний, копий кадра нет. Исключение из
# render_progress останавливает рендер (так задумано либой); агент получает отказ «the render
# was stopped», без подробностей хозяина.

_ВЫЗОВ_РЕНДЕРА = ["m3d.render"]


def вызов_рендера():
    return _ВЫЗОВ_РЕНДЕРА[-1]


class _ВызовРендера:
    """Чьё это событие хода: m3d.render, bpy.ops.render.render, trimesh save_image."""

    def __init__(self, имя):
        self.имя = имя

    def __enter__(self):
        _ВЫЗОВ_РЕНДЕРА.append(self.имя)

    def __exit__(self, *_):
        _ВЫЗОВ_РЕНДЕРА.pop()
        return False


class _СтопРендера(Exception):
    """Хозяин остановил рендер из наблюдателя."""


def _наблюдатель(milieu, вызов, рендерер, w, h):
    дверь = _дверь_либы
    if not дверь.host_has("render_progress"):
        return None, None
    опции = дверь.host_call("render_progress_options", default=None) or {}
    каждые = опции.get("every", 0.05)
    картинка = опции.get("frame")

    def on_progress(доля, ход):
        png = None
        if картинка in ("frame", "brackets"):
            кадр = ход.frame(brackets=(картинка == "brackets"))
            if кадр is not None:
                главный = getattr(кадр, "main", None) or "color"
                эл = кадр[главный] if главный in кадр else кадр["color"]
                png = _png(milieu, эл)
        событие = {
            "call": вызов, "renderer": рендерер, "width": w, "height": h,
            "fraction": доля, "done": ход.done, "total": ход.total, "unit": ход.unit,
            "pass_index": ход.pass_index, "tiles": list(ход.tiles or ()),
            "new_tiles": list(ход.new_tiles or ()), "active": list(ход.active or ()),
            "png": png}
        try:
            дверь.host_call("render_progress", событие)
        except Exception as e:
            raise _СтопРендера() from e
    return on_progress, каждые


def _кадр_сцены(milieu, мир, renderer="projection", view=None, camera=None, size=(640, 480),
                mode=None, samples=None, post=None, shadows=None, lighting=None, glass=None,
                background=None, max_depth=None, seconds=None, passes=None, elements=None, seed=None,
                use_scene_exposure=True, use_scene_postprocess=None):
    """Один кадр сцены любым рендерером. → (кадр с to_rgba8, словарь элементов или None)."""
    w, h = _размер(size)
    if w.bit_length() > БИТ_СТОРОНЫ or h.bit_length() > БИТ_СТОРОНЫ:
        _отказ("the picture is too large")
    if renderer == "progressive":
        if passes is None and seconds is None:
            _отказ("progressive rendering needs passes= or seconds= (or both), "
                   "e.g. m3d.render(renderer='progressive', passes=4, samples=1)")
        if passes is not None:
            passes = _целое(passes, "passes")
            if passes < 1:
                _отказ("passes must be at least 1")
        if seconds is not None:
            seconds = _число(seconds, "seconds")
            if seconds < 0:
                _отказ("seconds must be non-negative")
            if not _дверь_либы.host_has("monotonic"):
                _отказ("seconds needs a host clock, which is unavailable in this ThreeD session. "
                       "Use passes= instead, e.g. m3d.render(renderer='progressive', passes=4, samples=1)")
    кв = {"scene_exposure": use_scene_exposure and (mode is None or mode.name == "shaded")}
    if use_scene_postprocess is not None:
        кв["scene_postprocess"] = use_scene_postprocess
    if seed is not None:
        seed = _зерно_выборок(seed)
    if seed:
        if renderer not in ("raytrace", "pathtrace", "progressive"):
            _отказ("seed requires 'raytrace', 'pathtrace' or 'progressive'")
        кв["seed"] = seed
    if samples is not None:
        s = _целое(samples, "samples")
        if s < 1 or s.bit_length() > БИТ_СЭМПЛОВ:
            _отказ("samples is the number of samples per pixel side, 1 or more")
        кв["samples"] = s
    звенья = _пост(milieu, post)
    fxaa = звенья is not None and "fxaa" in звенья
    if звенья:
        звенья = [z for z in звенья if z != "fxaa"]
        if звенья:
            кв["post"] = звенья
    if shadows is not None:
        кв["shadows"] = shadows
    if lighting is not None:
        кв["lighting"] = lighting
    elif not _есть_свет(мир):
        кв["lighting"] = "default"
    if glass is not None:
        кв["glass"] = glass
    if background is not None:
        кв["background"] = _m.Background(_вектор(background, "background", 4))
    if mode is not None:
        кв["mode"] = mode
    if elements:
        кв["elements"] = list(elements)
    наблюдатель, каждые = _наблюдатель(milieu, вызов_рендера(), renderer, w, h)
    if наблюдатель is not None:
        кв["on_progress"] = наблюдатель
        if каждые is not None:
            кв["progress_every"] = каждые

    def снять():
        with _в_осях_micro3d(мир), _камера_кадра(мир, view, camera, w, h, "persp") as кам:
            if (mode is None or mode.name == "shaded") and кв.get("lighting") != "default":
                with мир.сцена._process() as бюджет, бюджет.scope():
                    охват = _охват.LightCoverage(мир.сцена, бюджет)
                    if охват.lights:
                        границы = _охват.geometry_boxes(мир.сцена)
                        _, цели = _охват.camera_coverage(границы, кам, w / h, бюджет)
                        мир.журнал.extend(охват.warnings(цели))
            if renderer == "progressive":
                рр = _m.PathtraceRenderer(max_depth=max_depth or 8)
            else:
                if renderer in ("raytrace", "pathtrace") and max_depth is not None:
                    класс = {"raytrace": _m.RaytraceRenderer,
                             "pathtrace": _m.PathtraceRenderer}[renderer]
                    рр = класс(max_depth=_целое(max_depth, "max_depth"))
                else:
                    рр = _рендерер(renderer)
                if "elements" not in кв and mode is None:
                    кв["elements"] = ["color"]
            выбранность = ""
            if renderer in ("raytrace", "pathtrace", "progressive"):
                с = кв.get("samples", рр.default_samples)
                единица = "rays" if renderer == "raytrace" else "paths"
                выбранность = ", %d samples per pixel side (%d initial %s per pixel%s)" % (
                    с, с * с, единица, " per pass" if renderer == "progressive" else "")
            try:
                if renderer == "progressive":
                    res = _m.render_progressive(мир.сцена, кам, w, h, renderer=рр, passes=passes,
                                                seconds=seconds,
                                                elements=tuple(кв.pop("elements", ("color",))), **кв)
                else:
                    res = рр.render(мир.сцена, кам, w, h, **кв)
            except _m.EffortExhaustedError:
                _отказ("%s %dx%d%s: render work budget exceeded. Reduce samples or passes first "
                       "if they are above 1, then consider a smaller frame." % (renderer, w, h, выбранность))
            except _m.MemoryExceededError:
                _отказ("%s %dx%d%s: render memory budget exceeded. Try a smaller frame, "
                       "simpler geometry or smaller textures." % (renderer, w, h, выбранность))
            except _m.WorkerLostError as error:
                _отказ("%s %dx%d: render process lost (%s)" % (renderer, w, h, error))
            ход = ", %d completed passes" % res.passes if renderer == "progressive" else ""
            зерно = ", seed %d" % seed if seed else ""
            мир.журнал.append("render: %s via %s, %dx%d, %s%s%s%s" %
                              (renderer, res.render_engine or рр.name, w, h, кам.name, выбранность, ход, зерно))
            return res
    try:
        res = _делать(milieu, снять, менять=False)
    except _СтопРендера:
        _отказ("the render was stopped")
    # главный выход режима (у разметки — "markup"), иначе цвет
    главный = getattr(res, "main", None) or getattr(mode, "main", None) or "color"
    кадр = res[главный] if главный in res else res["color"]
    if fxaa:
        кадр = _fxaa(кадр)
    return кадр, res


def _fxaa(кадр):
    """FXAA над готовым кадром: элемент → Framebuffer по его RGBA8 нельзя без потерь, поэтому
    FXAA просится у либы на Framebuffer; у элемента его нет — кадр как есть."""
    if isinstance(кадр, _m.Framebuffer):
        return _m.apply_fxaa(кадр)
    return кадр


# ═════════════════════════ вход m3d ═════════════════════════

def _сводка_журнала(записи, предел, важное=None):
    """Последние записи отчёта в пределах UTF-8, без сборки полного журнала."""
    if предел == 0:
        return "\n\n".join(записи)
    куски = []
    осталось = предел
    for запись in reversed(записи):
        хвост = запись[-предел:].encode("utf-8", "replace")
        цена = len(хвост) + (2 if куски else 0)
        if len(запись) > предел or цена > осталось:
            метка = b"[Earlier report text omitted]\n"
            if важное:
                for ключ in ("error", "type", "check"):
                    if ключ in важное:
                        метка += (важное[ключ][:384] + "\n").encode("utf-8", "replace")
            ширина = предел - len(метка)
            if ширина <= 0:
                return метка[:предел].decode("utf-8", "ignore")
            куски.append(хвост)
            текст = b"\n\n".join(reversed(куски))[-ширина:]
            return (метка + текст).decode("utf-8", "ignore")
        куски.append(хвост)
        осталось -= цена
    return b"\n\n".join(reversed(куски)).decode("utf-8")


@typhon_type
class M3dModule:
    """Родной цикл агента micro3d: отчёт, проверка, разметка, виды, текст сцены."""

    TYPHON_MODULE = "m3d"

    TYPHON_DESCRIPTION = (
        "m3d — the agent loop for 3D work, beside cadquery, bpy and trimesh (no import "
        "needed). Use m3d.measure(obj) for volume, area and measurement method. "
        "Build with any of them, then: "
        "m3d.report() — a summary of recent changes to faces (born, gone, changed, with names and "
        "colours), materials, lights and stack; m3d.check() — mechanical problems (floating, "
        "intersecting, inside out, open, off frame, tiny); m3d.views() — one picture from 9 "
        "sides where every face is a colour with its name written on it, for your vision; "
        "then edit by those names (cq .faces('7'), bpy faces=['7'], trimesh extrude_faces(['7'], d)) and "
        "repeat. Face names are the same in the report, the text, the picture and every "
        "edit call.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    def _мир(self):
        return _мир(self.milieu)

    # ── цикл ──

    @typhon_visible(
        "What changed since the last report, as text: objects and faces born (+), gone (−), "
        "changed (~), split (÷), with the face name, colour, surface kind, feature tags and "
        "neighbours; materials assigned; warnings of the modifier stack; check findings. "
        "By default shows the latest report text in at most 16 KiB of UTF-8. "
        "Set max_bytes=0 for the full log. reset=False keeps the log for the next call.")
    def report(self, reset: bool = True, max_bytes: int = БАЙТ_СВОДКИ) -> str:
        self.milieu.organism.stress(1)
        мир = self._мир()
        _флаг(reset, "reset")
        предел = _целое(max_bytes, "max_bytes")
        if предел < 0:
            _отказ("max_bytes must be non-negative (0 for the full log)")
        текст = _сводка_журнала(мир.журнал or ("no changes",), предел, мир.важное)
        if reset:
            мир.важное.clear()
            мир.журнал = []
        return текст

    @typhon_visible(
        "Check the scene mechanically now and return the findings as text, one per line: "
        "FLOATING (a part of a group touches nothing), INTERPENETRATION (parts grown into each "
        "other), INSIDE_OUT, OPEN (holes in a closed mesh), OFF_FRAME (outside the active "
        "camera), TINY (a scale typo). 'no problems found' when clean.")
    def check(self) -> str:
        self.milieu.organism.stress(1)
        находки = self._находки()
        важные = [f for f in находки if f.severity == "warning"]
        строки = [_находка(f) for f in важные]
        пропущены = self._мир().сцена.check.omissions()
        if пропущены:
            строки.insert(0, "Checks skipped: " + ", ".join(пропущены))
        return "\n".join(строки) or "no problems found"

    def _находки(self):
        мир = self._мир()

        def проверить():
            with _в_осях_micro3d(мир):
                return list(мир.сцена.check_scene(camera=_активная_камера(мир)))
        return _делать(self.milieu, проверить, менять=False)

    @typhon_visible(
        "check::The findings of m3d.check() as data: a list of dicts with code, objects, "
        "value, text and severity.")
    def check_findings(self) -> list:
        self.milieu.organism.stress(1)
        return [{"code": f.code, "objects": list(f.nodes), "value": f.value,
                 "text": _находка(f), "severity": f.severity} for f in self._находки()]

    @typhon_visible(
        "check::Settings of the mechanical check. No arguments — the current settings as "
        "text. enabled=False switches the check off (also in every report); rule='OPEN', "
        "rule_enabled=False switches one rule off; ignore=(object, 'FLOATING') silences one "
        "rule for one object, unignore does the opposite.")
    def check_settings(self, enabled: bool = None, rule: str = None,
                       rule_enabled: bool = None, ignore: tuple = None,
                       unignore: tuple = None) -> str:
        self.milieu.organism.stress(1)
        мир = self._мир()
        ч = мир.сцена.check
        if enabled is not None:
            ч.enabled = _флаг(enabled, "enabled")
        if rule is not None:
            if rule not in _m.CHECK_RULES:
                _отказ("rules: %s" % ", ".join(_m.CHECK_RULES))
            if rule_enabled is not None:
                ч.rule(rule).enabled = _флаг(rule_enabled, "rule_enabled")
        for пара, вкл in ((ignore, True), (unignore, False)):
            if пара is None:
                continue
            if not isinstance(пара, (list, tuple)) or len(пара) != 2:
                _не_тот_тип("give (object, rule), such as (part, 'FLOATING')")
            узел = _узел(мир, пара[0])
            if пара[1] not in _m.CHECK_RULES:
                _отказ("rules: %s" % ", ".join(_m.CHECK_RULES))
            (ч.ignore if вкл else ч.unignore)(узел, пара[1])
        д = ч.as_dict()
        строки = ["enabled: %s" % д.get("enabled")]
        for код, правило in sorted((д.get("rules") or {}).items()):
            строки.append("%s: %s" % (код, ", ".join("%s=%s" % (k, v) for k, v in
                                                     sorted(правило.items()))))
        return "\n".join(строки)

    @typhon_visible(
        "THE PICTURE FOR YOUR EYES. Render the scene from several sides into one collage, "
        "every view labelled. mode='faces' (default): every face filled with its own colour "
        "and its short name written on it — the same names as in the report; "
        "mode='materials': colour and short name per material; mode='faces+materials': both "
        "pictures; mode='shaded': a normal render. n=9 views by default (6 sides + 3 corners: "
        "front-right-top, back-left-top, front-left-bottom), n=6, 14, 4, 3 or 1, or "
        "views=['front', 'iso', ...]. To mix views and scene cameras use camera='Cam' and "
        "views=['quad'], or views=['front', 'camera:Cam']. layout='frames' adds a frames "
        "dict (name to PNG bytes) while keeping the collage. level='surface' (default), 'polygon' (every polygon) or "
        "'object'. Returns a dict: png (bytes), path, manifest (face name → object → pixels "
        "per view) and, for both modes, materials_png and materials_path. Give path to save "
        "the PNG.")
    def views(self, n: int = None, mode: str = "faces", renderer: str = "raycast",
              size: int = РАЗМЕР_ВИДА, columns: int = None, level: str = "surface",
              path: str = None, views: object = None, projection: str = "ortho",
              objects: list = None, camera: str = None, layout: str = "collage") -> dict:
        self.milieu.organism.stress(1)
        мир = self._мир()
        w, h = _размер(size)
        if layout not in ("collage", "frames"):
            _отказ("layout is 'collage' or 'frames'")
        if projection not in ("ortho", "persp"):
            _отказ("projection is 'ortho' or 'persp'")
        ракурсы = None
        if camera is not None or views is not None:
            if views is not None and (not isinstance(views, (list, tuple, str)) or not views):
                _не_тот_тип("views is a nonempty list or a comma-separated string")
            try:
                ракурсы = _маски.select_shots(мир.сцена, camera, views or (), ("iso",), active=False)
            except (ValueError, TypeError) as error:
                _отказ(str(error))
        if level not in ("surface", "polygon", "object", "node"):
            _отказ("level is 'surface', 'polygon' or 'object'")
        ур = "node" if level == "object" else level
        режимы = {"faces": [("faces", _m.face_markup(level=ур))],
                  "materials": [("materials", _m.material_markup())],
                  "faces+materials": [("faces", _m.face_markup(level=ур)),
                                      ("materials", _m.material_markup())],
                  "shaded": [("shaded", None)]}
        if mode not in режимы:
            _отказ("mode is 'faces', 'materials', 'faces+materials' or 'shaded'")
        if columns is not None:
            columns = _целое(columns, "columns")
        фокус = None
        if objects is not None:
            if not isinstance(objects, (list, tuple)):
                objects = [objects]
            фокус = [_узел(мир, o) for o in objects]
            фокус = фокус[0] if len(фокус) == 1 else фокус
        if renderer not in _РЕНДЕРЕРЫ:
            _отказ("renderer is 'projection', 'gpu', 'raycast', 'raytrace' or 'pathtrace'")
        итог = {"size": [w, h]}
        for k, (имя, режим) in enumerate(режимы[mode]):
            def снять():
                кв = {}
                if режим is None and not _есть_свет(мир):
                    кв["lighting"] = "default"
                with _в_осях_micro3d(мир), ExitStack() as оптика:
                    if ракурсы is not None:
                        for вид, камера in ракурсы:
                            if вид == "camera":
                                оптика.enter_context(_камера_кадра(мир, None, камера, w, h, projection))
                        набор = _маски.shot_view_set(ракурсы, projection)
                    else:
                        число = 9 if n is None else _целое(n, "n")
                        try:
                            набор = _маски.view_set(n=число, projection=projection)
                        except ValueError as error:
                            _отказ(str(error))
                    return _m.render_views(мир.сцена, views=набор, mode=режим, width=w,
                                           height=h, renderer=_рендерер(renderer), focus=фокус,
                                           columns=columns, **кв)
            res = _делать(self.milieu, снять, менять=False)
            итог["views"] = list(res.order)
            if layout == "frames":
                ключ = "materials_frames" if k > 0 else "frames"
                итог[ключ] = {вид: _png(self.milieu, res.frames[вид][res.main]) for вид in res.order}
            png = _png(self.milieu, res.collage)
            путь_файла = path
            if path is not None and k > 0:
                точка = path.rfind(".")
                путь_файла = (path[:точка] if точка > 0 else path) + "_materials.png"
            if путь_файла is not None:
                _записать_файл(self.milieu, путь_файла, png)
            if имя == "materials" and mode == "faces+materials":
                итог["materials_png"] = png
                итог["materials_path"] = путь_файла
                итог["materials_manifest"] = _манифест(res.manifest)
            else:
                итог["png"] = png
                итог["path"] = путь_файла
                итог["manifest"] = _манифест(res.manifest)
        return итог

    @typhon_visible("Pass a 3D object or its name. " + _СПРАВКА_МЕР)
    def measure(self, obj: object) -> dict:
        self.milieu.organism.stress(1)
        if isinstance(obj, Shape):
            return obj.measurements()
        if isinstance(obj, Trimesh):
            return _значения_мер(obj._меры())
        узел = _узел(self._мир(), obj)
        return _значения_мер(_меры_объекта(self.milieu, узел))

    @typhon_visible(
        "The scene as compact text: objects with type, material, position and size; with "
        "faces=True every surface under its object with the same short name and colour as "
        "the report and the picture. obj limits it to one object.")
    def text(self, obj: object = None, faces: bool = True) -> str:
        self.milieu.organism.stress(1)
        мир = self._мир()
        _флаг(faces, "faces")
        узел = _узел(мир, obj) if obj is not None else мир.контейнер

        def описать():
            return _маски.scene_text(мир.сцена, node=узел, faces=faces)
        return _делать(self.milieu, описать, менять=False)

    @typhon_visible(
        "Face names of an object, as a list of dicts: name (the short name on the picture), "
        "colour, surface kind (plane, cylinder…), tags (feature names such as plate.end) and "
        "the polygons of that surface.")
    def faces(self, obj: object) -> list:
        self.milieu.organism.stress(1)
        мир = self._мир()
        узел = _узел(мир, obj)

        def собрать():
            with мир.сцена.edit():
                return мир.сцена.names.surfaces(узел, мир.сцена.surfaces.angle_for(узел),
                                                мир.сцена.h)
        поверхности = _делать(self.milieu, собрать, менять=False)
        return [{"name": s["name"], "colour": _цвет(s["color_name"]),
                 "surface": s["surface"], "tags": list(s["tags"]),
                 "polygons": [f for f in s["faces"] if f]} for s in поверхности]

    @typhon_visible(
        "The modifier stack of an object, bottom to top, one line per step: kind, name, "
        "state (ok, converted, skipped with the reason, off). CAD features (Sketch, Extrude, "
        "Hole, Chamfer…) and mesh modifiers (Bend, Twist, Taper, Bevel…) share one stack, as "
        "in 3ds Max.")
    def stack(self, obj: object) -> str:
        self.milieu.organism.stress(1)
        мир = self._мир()
        узел = _узел(мир, obj)
        начинка = узел.payload
        if not hasattr(начинка, "stack_report"):
            return "%s: no stack (a plain mesh or shape)" % узел.name

        def отчёт():
            return list(начинка.stack_report())
        записи = _делать(self.milieu, отчёт, менять=False)
        база = getattr(начинка, "base", None)
        строки = []
        if база is not None and not type(база).__name__.startswith("_"):
            строки.append("base: %s" % _описание_базы(база))
        строки += ["%d. %s" % (i, _стек_строка(d)) for i, d in enumerate(записи)]
        return "\n".join(строки) if строки else "%s: the stack is empty" % узел.name

    # ── картинки ──

    @typhon_visible(
        "render::One frame of the scene with any renderer: renderer='projection' (fast "
        "scanline), 'gpu' (on the video card: shadows, reflections, fast at large sizes), "
        "'raycast', 'raytrace' (Whitted: exact mirrors and glass, no noise), "
        "'pathtrace' (global illumination, noisy at low samples) or 'progressive' (path "
        "tracing pass after pass for passes=, or seconds= if the host supplies a clock). "
        "Use camera='Cam', view='front', or "
        "omit both for the active camera (iso if absent). size=(w, h); samples per pixel side "
        "(N*N paths/rays per pixel, per pass in progressive); m3d.report() shows the actual "
        "renderer. seed=0…2147483647 selects the sample sequence for 'pathtrace', 'raytrace' or "
        "'progressive'. The default 0 retains the original sequence. mode='faces' or "
        "'materials' for markup; post=[...] effects: denoise, fireflies, ssao, apply_ao, "
        "bloom, glare, fog, white_balance, auto_exposure, vignette, curves, levels, "
        "saturation, contrast, lut, chromatic_aberration, grain, sharpen, resample, fxaa — "
        "each a name or a dict with 'effect' and its parameters. path ending in .png, .exr "
        "or .hdr saves it. Returns PNG bytes.")
    def render(self, renderer: str = "projection", view: str = None, size: tuple = (640, 480),
               samples: int = None, mode: str = None, post: list = None, path: str = None,
               shadows: object = None, lighting: str = None, glass: str = None,
               background: tuple = None, max_depth: int = None, seconds: float = None,
               passes: int = None, camera: str = None, seed: int = None) -> bytes:
        self.milieu.organism.stress(1)
        мир = self._мир()
        if renderer not in ("projection", "gpu", "raycast", "raytrace", "pathtrace",
                            "progressive"):
            _отказ("renderer is 'projection', 'gpu', 'raycast', 'raytrace', 'pathtrace' or "
                   "'progressive'")
        режим = None
        if mode is not None:
            режим = {"faces": _m.face_markup(), "materials": _m.material_markup(),
                     "shaded": None}.get(mode, "?")
            if режим == "?":
                _отказ("mode is 'faces', 'materials' or 'shaded'")
        if режим is None:
            _освежить_материалы(self.milieu)
            _сохранить_композитор(self.milieu, мир)
        кадр, _ = _кадр_сцены(self.milieu, мир, renderer, view, camera, size, режим, samples,
                              post, shadows, lighting, glass, background, max_depth,
                              seconds, passes, seed=seed)
        return _сохранить_кадр(self.milieu, кадр, path)

    @typhon_visible(
        "render::Draw the scene as SVG line art and return it as text. Use edges='feature' (default), "
        "'hard', 'silhouette' or 'all'. hidden_line=True (default) removes occluded parts of selected edges. "
        "False draws the selected edges through the geometry. SVG supports lines only, with no face fills "
        "or dashed hidden-edge layer. Use camera='Cam', view='front', or omit both for the active camera. "
        "path saves the .svg.")
    def svg(self, view: str = None, size: tuple = (800, 600), edges: str = "feature",
            hidden_line: bool = True, stroke: str = "#000000", stroke_width: float = 1.0,
            path: str = None, camera: str = None) -> str:
        self.milieu.organism.stress(1)
        мир = self._мир()
        w, h = _размер(size)
        if edges not in ("feature", "hard", "silhouette", "all"):
            _отказ("edges is 'feature', 'hard', 'silhouette' or 'all'")

        def снять():
            with _в_осях_micro3d(мир), _камера_кадра(мир, view, camera, w, h, "ortho") as кам:
                return _m.render_svg(мир.сцена, кам, w, h, edges=edges, hidden_line=hidden_line,
                                     stroke=_строка(stroke, "stroke"),
                                     stroke_width=_число(stroke_width, "stroke_width"))
        текст = _делать(self.milieu, снять, менять=False)
        if path is not None:
            _записать_файл(self.milieu, path, текст.encode("utf-8"))
        return текст

    @typhon_visible(
        "render::The scene as ASCII art for a model without vision: cols × rows characters, "
        "use camera='Cam', view='front', or omit both for the active camera; "
        "style='brightness' (default), 'block', "
        "'block5' or 'block3'.")
    def ascii(self, view: str = None, cols: int = 90, rows: int = 40, style: str = "brightness",
              invert: bool = False, camera: str = None) -> str:
        self.milieu.organism.stress(1)
        мир = self._мир()
        c, r = _целое(cols, "cols"), _целое(rows, "rows")
        if c < 4 or r < 2 or c.bit_length() > 12 or r.bit_length() > 12:
            _отказ("cols and rows: from 4×2 to a few thousand")
        if style not in ("brightness", "block", "block5", "block3"):
            _отказ("style is 'brightness', 'block', 'block5' or 'block3'")

        def снять():
            with _в_осях_micro3d(мир), _камера_кадра(мир, view, camera, c, r * 2, "persp") as кам:
                кв = {}
                if not _есть_свет(мир):
                    кв["lighting"] = "default"
                return _m.render_ascii(мир.сцена, кам, cols=c, rows=r, mode=style,
                                       invert=_флаг(invert, "invert"),
                                       renderer=_m.ProjectionRenderer(), **кв)
        return _делать(self.milieu, снять, менять=False)

    # ── сохранение ──

    @typhon_visible("Read the portable postprocessing chain saved with this scene. "
                    "m3d.set_postprocess replaces it. render_scene uses it for scene-lit frames.")
    def postprocess(self) -> list:
        self.milieu.organism.stress(1)
        мир = self._мир()
        _сохранить_композитор(self.milieu, мир)
        return [_настройки_эффекта(звено) for звено in мир.сцена.postprocess]

    @typhon_visible("Replace the portable scene postprocessing chain with effect names or dictionaries. "
                    "For example, [{'effect': 'saturation', 's': 0.8}]. Set [] to clear it. "
                    "Available: bloom, chromatic_aberration, contrast, denoise, glare, grain, levels, "
                    "saturation, sharpen, white_balance. Engine, output size and samples belong to the render call.")
    def set_postprocess(self, post: list) -> None:
        self.milieu.organism.stress(1)
        мир = self._мир()
        цепь = _пост(self.milieu, post, сохраняется=True)
        _делать(self.milieu, мир.сцена.set_postprocess, цепь, менять=False)
        if мир.bpy is not None:
            мир.bpy.композитор = None
            мир.bpy.рендер["use_nodes"] = False

    @typhon_visible(
        "Save the whole scene losslessly to a .m3d file: objects, modifier stacks and CAD "
        "features with live parameters, materials, lights, cameras, face names, check "
        "settings and portable scene postprocessing. text=True writes readable JSON.")
    def save(self, path: str, text: bool = False) -> int:
        self.milieu.organism.stress(1)
        данные = self.snapshot(_флаг(text, "text"))
        _записать_файл(self.milieu, path, данные)
        return len(данные)

    @typhon_visible(
        "Load a .m3d file. Use replace=True to resume a saved scene with its units, environment, "
        "camera and face names. The default (replace=False) adds objects to the current scene "
        "and uses its settings and face-name registry. Check m3d.report() for counts, scale and renames.")
    def load(self, path: str, replace: bool = False) -> list:
        self.milieu.organism.stress(1)
        replace = _флаг(replace, "replace")
        имена = self.restore(_прочитать_файл(self.milieu, path), replace=replace)
        self._мир().журнал.append("source: %s" % path)
        return имена

    @typhon_visible(
        "The whole scene as .m3d bytes for m3d.restore(bytes). For a local preview use "
        "print(bpy.context.scene). To send an attachment use publish_result(bpy.context.scene)."
        " Pass objects directly. Containers and formatted strings print as text.")
    def snapshot(self, text: bool = False) -> bytes:
        self.milieu.organism.stress(1)
        мир = self._мир()
        if мир.bpy is not None:
            # материалы и мир Blender, изменённые после назначения, — в сцену до записи
            # (как перед рендером): файл читают и тулы модуля
            _освежить_материалы(self.milieu)
            _сохранить_композитор(self.milieu, мир)

        def снять():
            return _m.encode_m3d(мир.сцена, text=_флаг(text, "text"))
        return bytes(_делать(self.milieu, снять, менять=False))

    @typhon_visible(
        "Undo to a snapshot: replace=True (default) puts the whole scene back as it was, "
        "with the same face names; objects you hold from before the snapshot are replaced — "
        "get them again by name. replace=False appends, retaining destination units without rescaling. "
        "Returns root names. Read m3d.report() for changes to cameras, lights and object names.")
    def restore(self, data: bytes, replace: bool = True) -> list:
        self.milieu.organism.stress(1)
        мир = self._мир()
        replace = _флаг(replace, "replace")
        if not isinstance(data, (bytes, bytearray)):
            _не_тот_тип("data is the bytes from m3d.snapshot() or a .m3d file")

        def заменить():
            было = _маски.scene_inventory(мир.сцена, мир.контейнер)
            новая = _m.decode_m3d(bytes(data),
                                  scene_factory=lambda limits: _Сцена(мир.учёт, limits=limits)).scene
            контейнер = _маски.container(новая)
            оси = _маски.prepare(новая)
            камера = новая.active_camera()
            состояние_bpy = _СостояниеBpy()
            состояние_bpy.стартовая = True
            состояние_bpy.камера_сцены = камера.id if камера is not None else None
            позы = {nd.id: _Поза.read(nd) for nd in _маски.mask_nodes(новая, контейнер)}
            сводка = _маски.assembly_text("replace (source settings restored)", было,
                                         _маски.scene_inventory(новая, контейнер))
            мир.сцена = новая
            мир.контейнер = контейнер
            мир.оси = оси
            мир.единицы = "m3d"     # значение scene.unit взято из файла
            мир.bpy = состояние_bpy
            мир.объекты = позы
            мир.знаки.clear()
            мир.имена.clear()
            мир.журнал.append(сводка)
            _маски.activate(оси)
            return [nd.name for nd in контейнер.children]

        def добавить():
            было = _маски.scene_inventory(мир.сцена, мир.контейнер)
            узлы, имена, отчёт = _маски.append_m3d(мир.сцена, мир.контейнер, bytes(data))
            сводка = _маски.assembly_text("append (destination settings kept)", было,
                                         _маски.scene_inventory(мир.сцена, мир.контейнер), имена, отчёт)
            позы = {nd.id: _Поза.read(nd) for корень in узлы for nd in мир.сцена.iter_nodes(корень)}
            return [nd.name for nd in узлы], сводка, позы

        if replace:
            return _делать(self.milieu, заменить, менять=False)
        with мир.сцена.appending(мир.контейнер):
            имена, сводка, позы = _делать(self.milieu, добавить)
        мир.объекты.update(позы)
        мир.журнал.append(сводка)
        return имена

    @typhon_visible(
        "files::Save objects in any supported format by the extension: .glb, .gltf, .obj (+ "
        ".mtl and maps), .stl, .ply, .3mf, .dxf (outlines), .sat (SAT 7.0 solids in millimetres), "
        ".m3d (editable scene). obj limits it to one object. Returns a report including skipped bodies. "
        "OBJ smoothing='number' or 'mask' (32-bit). PLY binary=True, triangles=False preserves polygons. "
        "3MF unit e.g. 'millimeter'. OBJ and glTF bake_size in pixels.")
    def export(self, path: str, obj: object = None, *, smoothing: str = None, binary: bool = None,
               triangles: bool = None, unit: str = None, bake_size: int = None) -> str:
        self.milieu.organism.stress(1)
        мир = self._мир()
        узел = _узел(мир, obj) if obj is not None else None
        if мир.bpy is not None:
            _освежить_материалы(self.milieu)
        путь = _строка(path, "path")
        options = dict(smoothing=smoothing, binary=binary, triangles=triangles, unit=unit, bake_size=bake_size)
        return _экспорт(self.milieu, мир, путь, узел, **_опции_файла(
            путь, {k: v for k, v in options.items() if v is not None}))

    @typhon_visible(
        "files::Load a file into the scene by its extension: .glb, .gltf, .obj (with .mtl and "
        "maps next to it), .stl, .ply, .3mf, .3ds, .dxf, .sat, .m3d. SAT 7.0 imports supported solids "
        "as editable CAD bases. For OBJ use smoothing='number' (default, numbers or labels) or 'mask' "
        "(32-bit masks). Returns new object names. See m3d.report() for the codec report.")
    def import_file(self, path: str, up: str = None, *, smoothing: str = None) -> list:
        self.milieu.organism.stress(1)
        мир = self._мир()
        узлы = _импорт(self.milieu, мир, _строка(path, "path"), up=up, smoothing=smoothing)
        return [nd.name for nd in узлы]

    @typhon_visible(
        "files::Formats: which file extensions can be read and which written.")
    def formats(self) -> dict:
        self.milieu.organism.stress(1)
        return {"read": sorted(ЧТЕНИЕ), "write": sorted(ЗАПИСЬ)}

    @typhon_visible(
        "check::How faces are grouped into surfaces when an object has no smoothing groups: "
        "angle in degrees between neighbours, enabled=False — every polygon on its own. With "
        "obj — for that object only. Returns the current setting.")
    def surfaces(self, obj: object = None, angle: float = None, enabled: bool = None) -> dict:
        self.milieu.organism.stress(1)
        мир = self._мир()
        н = мир.сцена.surfaces
        if obj is not None:
            узел = _узел(мир, obj)
            кв = {}
            if angle is not None:
                кв["angle"] = _число(angle, "angle")
            if enabled is not None:
                кв["enabled"] = _флаг(enabled, "enabled")
            if кв:
                н.set(узел, **кв)
            return {"object": узел.name, "angle": н.angle_for(узел)}
        if angle is not None:
            н.angle = _число(angle, "angle")
        if enabled is not None:
            н.enabled = _флаг(enabled, "enabled")
        return {"angle": н.angle, "enabled": н.enabled}


def _описание_базы(база):
    имя = type(база).__name__
    пар = []
    for k in getattr(база, "persist", ()) or ():
        v = getattr(база, k, None)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            пар.append("%s=%.4g" % (k, v))
    return "%s(%s)" % (имя, ", ".join(пар))


def _после_загрузки(мир):
    """Позы узлов из файла — общей либой: поправка осей по начинке (micro3d_masks.Pose.read)."""
    for nd in мир.узлы():
        _поза(мир, nd)


# ═════════════════════════ форматы файлов ═════════════════════════
#
# Реестр либы (`FORMATS`, проверено): чтение — m3d, glTF/glb, OBJ(+MTL), STL, PLY, 3MF, 3DS,
# DXF, SAT; запись — всё, кроме 3DS. Оси: мир сцены — Z вверх; glTF и 3MF по спецификации свои
# (glTF — Y вверх, 3MF либа переводит сама) → на время записи контейнер повёрнут, при чтении
# — обёртка +90° вокруг X. STL, PLY, OBJ, DXF, 3DS — как есть, как пишут и читают trimesh и
# CadQuery.

# Форматы, оси файлов и рецепты «чего нет» — в общей либе (micro3d_masks.files).
ЧТЕНИЕ = {"." + f for f in _маски.READ_FORMATS}
ЗАПИСЬ = {"." + f for f in _маски.WRITE_FORMATS}
_Y_ВВЕРХ = {"." + f for f in _маски.Y_UP_FORMATS}
_НЕТ_ФОРМАТА = {"." + f: текст for f, текст in _маски.MISSING_FORMATS.items()}

_отчёт_кодека = _отчёт_масок._отчёт_кодека


def _проверить_формат(путь, набор, *, mesh_only=False):
    расш = _расширение(путь)
    if mesh_only and расш == ".dxf":
        _отказ("DXF needs 2D outlines. Use m3d.export with an outline or choose a mesh format.")
    if mesh_only and расш == ".sat":
        _отказ("Use m3d.import_file(path) or m3d.export(path) for SAT solids and the codec report.")
    if расш in _НЕТ_ФОРМАТА:
        _отказ(_НЕТ_ФОРМАТА[расш])
    if расш not in набор:
        _отказ("unknown file type %r; %s" % (расш or путь, ", ".join(sorted(набор))))
    return расш


def _имя_без_расширения(путь):
    j = max(путь.rfind("/"), путь.rfind("\\"))
    имя = путь[j + 1:]
    i = имя.rfind(".")
    return имя[:i] if i > 0 else имя


def _опции_файла(путь, опции):
    fmt = _расширение(путь)[1:]
    allowed = _маски.EXPORT_OPTIONS.get(fmt, ())
    options = {}
    for key, value in опции.items():
        if key not in allowed:
            _отказ("%s: unsupported export option %r. Available: %s" %
                   (fmt, key, ", ".join(allowed) or "none"))
        if key in ("binary", "triangles"):
            options[key] = _флаг(value, key)
        elif key == "bake_size":
            options[key] = _целое(value, key)
            if not 16 <= options[key] <= 8192:
                _отказ("bake_size: from 16 to 8192 pixels")
        else:
            options[key] = _строка(value, key)
    return options


# ═════════════════════ выдача значения скрипта ═════════════════════

def _снимок_кадра(изображение, serotonin):
    serotonin.stress(1)
    milieu = изображение.milieu
    с = _мир(milieu).bpy
    к = изображение._к
    if (с is None or к is None or к.кадр is None or с.картинки.get("Render Result") is not к
            or к.кадр is not с.последний_кадр):
        _отказ("Use bpy.data.images['Render Result'] after a successful bpy.ops.render.render(). "
               "For a loaded image publish its original bytes explicitly.")
    return _png(milieu, к.кадр), "image/png", "png"


def _целое_cq(объект):
    т = объект._т
    if т is None or т.узел is None:
        _отказ("No solid is available. Build one with box(), extrude() or revolve() before publishing.")
    if not объект._целое:
        _отказ("This step selects elements or holds an unfinished sketch. Complete it first. "
               "For the entire parent solid use part.findSolid() explicitly.")
    if объект._версия != т.версия:
        # В архиве фич нет позы, родителя и материала на момент сохранения.
        _отказ("This is an earlier CadQuery version. Publish it before editing, or keep "
               "m3d.snapshot() at that step and restore it explicitly.")
    тело = т.узел.payload
    if isinstance(тело, _m.MultiObject):
        if len(тело.bodies) != 1:
            _отказ("This part contains several bodies. Publish the assembly or bpy.context.scene.")
        тело = тело.bodies[0]
    if т.тело is not None and т.тело is not тело:
        _отказ("The scene object no longer holds this CAD solid. Publish its current bpy object "
               "or rebuild the solid.")
    return т.узел


def _узел_сетки(меш):
    # _тм_узел_живой восстанавливает использованный операнд. При чтении это недопустимо.
    узел = меш._узел
    if узел is None:
        _отказ("Publish the mesh before using it as an operand, or keep a separate mesh.copy().")
    if меш._cq is not None and _целое_cq(меш._cq) is not узел:
        _отказ("This mesh no longer refers to its original solid. Publish the current mesh.")
    return узел


def _состав_снимка(obj, сцена, h):
    """None — весь мир. Иначе только явно выбранные узлы, даже у родителя с детьми."""
    if isinstance(obj, Scene):
        if obj._исходная() is not сцена:
            _отказ("The scene was replaced. Use the current bpy.context.scene.")
        return None
    if isinstance(obj, (Workplane, Shape)):
        return [_целое_cq(obj)]
    if isinstance(obj, Object):
        return [obj._узел]
    if isinstance(obj, Assembly):
        корень = obj._узел
        if корень is None or not корень.children:
            _отказ("Add parts to a live cq.Assembly before publishing it.")
        if корень._scene is not сцена or корень.parent is None:
            _отказ("This assembly was removed. Use a current assembly after deletion or restore.")
        ветка = list(сцена.iter_nodes(корень))
        if not any(n.payload is not None and not isinstance(n.payload, _m.Empty) for n in ветка):
            _отказ("Add parts to the assembly. It only contains empty groups.")
        return ветка
    if isinstance(obj, Trimesh):
        return [_узел_сетки(obj)]
    if isinstance(obj, TrimeshScene):
        if not obj._меши:
            _отказ("Use add_geometry(mesh) before publishing a trimesh.Scene.")
        h.stress_amount(len(obj._меши))
        h.charge(96 * len(obj._меши))
        выбор = [_узел_сетки(m) for m in obj._меши.values()]
        if len(set(выбор)) != len(выбор):
            _отказ("Several geometry entries refer to one node. Use mesh.copy() for distinct instances.")
        return выбор
    raise TypeError("unknown ThreeD snapshot type")


def _проверить_состояние(с, узел):
    if с is None:
        return
    if с.режим == "EDIT" and (узел.id == с.активный or узел.id in с.выделенные):
        _отказ("Finish the mesh edit explicitly with bpy.ops.object.mode_set(mode='OBJECT') "
               "before publishing.")
    if с.доп_моды.get(узел.id):
        _отказ("This object has pending modifiers outside the saved stack. Apply or remove "
               "them explicitly before publishing.")


def _материалы_снимка(milieu, с, сцена, узел, кэш, h):
    if с is None or not с.dirty or с.назначения.get(узел.id) is not узел.material:
        return
    слоты = с.слоты.get(узел.id, ())
    h.stress_amount(len(слоты))
    if not any(имя in с.dirty for имя in слоты if имя):
        return
    h.charge(64 * len(слоты))
    for имя in слоты:
        if имя and имя not in кэш:
            h.stress()
            h.charge(1024)
            кэш[имя] = _собрать_материал(milieu, имя, запомнить=False)
    _блендер.assign_materials(сцена, узел, [кэш.get(имя) for имя in слоты])


def _связь_снимка(связь, копии):
    if связь is None:
        return None
    if not isinstance(связь, _m.LookAtConstraint):
        _отказ("Use an explicit scene export for this constraint.")
    if связь.target not in копии or (связь.up_node is not None and связь.up_node not in копии):
        _отказ("A constraint needs another object. Publish the containing assembly or bpy.context.scene.")
    return _m.LookAtConstraint(копии[связь.target], up=связь.up, up_node=копии.get(связь.up_node))


def _резерв_кодека(сцена, h):
    """Резерв одной промежуточной копии array.tobytes() до входа в кодек.

    Сам кодек учитывает накопительный буфер и контейнер. Копии исходных массивов
    появляются по одной. У генераторов записываются параметры, без кэш-меша.
    Обходим разделяемый граф материалов по тем же полям, что M3D, без запекания.
    За тот же проход собираем используемые семейства шрифтов во вложенных телах.
    """
    видели = set()
    максимум = 0

    def учесть(v):
        nonlocal максимум
        if isinstance(v, _array.array):
            максимум = max(максимум, len(v) * v.itemsize)
            return
        if not isinstance(v, (_m.Material, _m.Texture, _m.Environment, _УзелГрафа,
                              _m.Image, dict, list, tuple)) or id(v) in видели:
            return
        h.stress()
        h.charge(128)
        видели.add(id(v))
        with h.descend():
            if isinstance(v, (dict, list, tuple)):
                поля = v.values() if isinstance(v, dict) else v
                h.stress_amount(len(v) / 64)
                for поле in поля:
                    учесть(поле)
            else:
                аргументы, настройки = _поля_записи(v)
                for поле in аргументы.values():
                    учесть(поле)
                for поле in настройки.values():
                    учесть(поле)

    учесть(сцена.environment)
    семейства = set()
    for узел in сцена.iter_nodes():
        h.stress()
        учесть(узел.material)
        стек = [узел.payload]
        while стек:
            h.stress()
            тело = стек.pop()
            if isinstance(тело, _m.ModifiedObject):
                стек.append(тело.base)
            elif isinstance(тело, _m.MultiObject):
                h.charge(8 * len(тело.bodies))
                стек.extend(тело.bodies)
            elif isinstance(тело, _m.Text) and тело.fonts is сцена._fonts:
                семейства.add(тело.family)
            elif isinstance(тело, _KernelGeometry):
                for буфер in тело._kernel_buffers():
                    учесть(буфер)
    h.charge(максимум)
    return семейства


class _СценаСнимка(_m.Scene):
    """Проекция только для чтения кодеком. У неё свой граф, камера и реестр имён.

    Геометрия остаётся общей на время синхронного чтения. Не присоединяем её как
    новую деталь через add: это запустило бы on_added, on_axes и учёт резидентности.
    """

    __slots__ = ("_шрифты_выдачи",)

    @property
    def fonts(self):
        # Кодек узнаёт ссылки на общую библиотеку по _fonts, а явные ресурсы
        # получает через fonts. В частичном снимке нужны только используемые.
        return self._шрифты_выдачи

    def _шрифты(self, нужные, все, h):
        шрифты = self._fonts
        self._шрифты_выдачи = шрифты
        if not шрифты._sources:
            return
        h.stress_amount(len(шрифты._sources))
        h.charge(256 * len(шрифты._sources))
        if not все:
            self._шрифты_выдачи = copy(шрифты)
            self._шрифты_выдачи._sources = {k: v for k, v in шрифты._sources.items() if k in нужные}
        for вид, источник, номер in self.fonts._sources.values():
            if вид != "bytes":
                _отказ("Embed the font with bpy.data.fonts.load() before publishing.")
            h.charge(len(источник))
            h.stress_amount(len(источник) / 4096)

    def записать(self, milieu, мир, узлы, рамки, все, h):
        источник = мир.сцена
        с = мир.bpy
        self._active_camera = источник._active_camera
        self._шрифты_выдачи = self._fonts = источник.fonts
        if все:
            self._check, self._surfaces = источник.check, источник.surfaces
            self.auto_exposure = источник.auto_exposure
            self.exposure_compensation = источник.exposure_compensation
            self.environment = источник.environment
            self.set_postprocess(источник.postprocess)
            if с is not None:
                _освежить_мир(milieu, self)
                _сохранить_композитор(milieu, мир, self)
        копии = {источник.root: self.root}
        имена, кэш = {}, {}
        try:
            for nd in узлы:
                h.stress()
                h.charge(2048 + 8 * len(nd.name))
                новый = copy(nd)
                новый._scene = self
                новый.parent = копии[nd.parent]
                новый.children = []
                новый.parent.children.append(новый)
                копии[nd] = новый
                if nd in рамки:
                    новый._payload = _m.Empty(nd.name)
                    новый.material = None
                else:
                    _проверить_состояние(с, nd)
                    _материалы_снимка(milieu, с, self, новый, кэш, h)
                    состояние = источник._names._nodes.get(nd.id)
                    if состояние is not None and состояние.names:
                        h.charge(64 * len(состояние.names))
                        h.stress_amount(len(состояние.names) / 64)
                        имена[новый] = источник._names.node_names(nd)
            self.node_count = len(копии)
            # Пустая рамка предка сохраняет позу, но не может быть получателем
            # света вместо исходной геометрии. Кодек проверяет только наличие ID.
            доступны = {nd.id for nd in узлы if nd not in рамки}
            for nd in узлы:
                h.stress()
                копии[nd]._constraint = _связь_снимка(nd._constraint, копии)
                тело = копии[nd].payload
                for поле in getattr(type(тело), "persist_node_ids", ()):
                    ссылки = getattr(тело, поле) or ()
                    h.stress_amount(len(ссылки))
                    h.charge(32 * len(ссылки))
                    if any(i not in доступны for i in ссылки):
                        _отказ("A reference needs another object. Publish the shared bpy.context.scene "
                               "with all targets or update the links first.")
            семейства = _резерв_кодека(self, h)
            self._шрифты(семейства, все, h)
            if все:
                n = len(источник._names._materials)
                h.stress_amount(n / 64)
                h.charge(96 * n)
            метки = источник._names.material_shorts() if все else {}
            self._names.restore(источник._names.counter, метки, имена, h)
            отчёт = _m.Report()
            данные = _m.encode_m3d(self, report=отчёт)
            if отчёт.skipped:
                _отказ("A reference would be lost. Publish all related objects together "
                       "or use an explicit export and inspect its report.")
            return данные
        finally:
            # Ни циклы временных узлов, ни реестр не удерживают заимствованные тела.
            for копия in копии.values():
                копия.children.clear()
                копия.parent = копия._scene = копия._constraint = None


def _снимок_модели(obj, serotonin):
    serotonin.stress(1)
    milieu = obj.milieu
    мир = _мир(milieu)
    сцена = мир.сцена
    with _процесс(milieu) as h, h.scope():
        h.stress_amount(сцена.node_count)
        h.charge(4096 + 256 * сцена.node_count)
        выбор = _состав_снимка(obj, сцена, h)
        узлы = [nd for nd in сцена.iter_nodes() if nd is not сцена.root]
        рамки = set()
        if выбор is not None:
            try:
                узлы, рамки = _точная_выборка(сцена, узлы, выбор, h)
            except _m.MalformedError:
                _отказ("The object is no longer in this scene. Fetch it again after deletion or restore.")
        снимок = _СценаСнимка(unit=сцена.unit, up=сцена.up, _h=h)
        with снимок._process(shared=h):
            мир.съёмка = True
            try:
                данные = снимок.записать(milieu, мир, узлы, рамки, выбор is None, h)
            finally:
                мир.съёмка = False
        return данные, "model/x-m3d", "m3d"


@contextmanager
def _область_экспорта(мир, выбор):
    """Массив — точный выбор, один узел — поддерево, None — весь мир.
    Рабочая сцена остаётся неизменной даже при прерывании кодера."""
    if not isinstance(выбор, list):
        yield мир.сцена, мир.контейнер, выбор
        return
    with мир.сцена._process() as h, h.scope():
        данные = _m.encode_m3d(мир.сцена, selection=выбор)
        копия = _m.Scene(_h=h)
        with копия._process(shared=h):
            _m.decode_m3d(данные, scene_factory=lambda limits: копия)
            yield копия, _маски.container(копия), None


def _экспорт(milieu, мир, путь, узел=None, *, mesh_only=False, **параметры):
    """Сцена (или объект) → файл по расширению. → текст отчёта кодека."""
    расш = _проверить_формат(путь, ЗАПИСЬ, mesh_only=mesh_only)
    имя = _имя_без_расширения(путь)

    def записать():
        отчёт = _m.Report()
        with _область_экспорта(мир, узел) as (сцена, контейнер, ветка):
            out = _маски.export_file(сцена, расш, node=ветка, name=имя, report=отчёт,
                                     container=контейнер, **параметры)
        if isinstance(out, (bytes, bytearray)):
            return {путь: bytes(out)}, отчёт
        return {(путь if n == out.main else _папка(путь) + n): d
                for n, d in out.files.items()}, out.report or отчёт
    файлы, отчёт = _делать(milieu, записать, менять=False)
    for п, данные in файлы.items():
        _записать_файл(milieu, п, данные)
    return _отчёт_кодека(отчёт, "written", путь)


def _данные_экспорта(milieu, мир, расш, узел=None, **параметры):
    """Формат в байты, без файла (trimesh `export(file_type=)`)."""
    def записать():
        _проверить_формат(расш, ЗАПИСЬ, mesh_only=True)
        if расш == ".gltf":
            _отказ("glTF as text needs its .bin next to it; use file_type='glb' for bytes")
        options = _опции_файла(расш, параметры)
        отчёт = _m.Report()
        with _область_экспорта(мир, узел) as (сцена, контейнер, ветка):
            if расш == ".obj":
                data = _m.encode_obj(сцена, node=ветка or контейнер, report=отчёт, **options)
            else:
                data = _маски.export_file(сцена, расш, node=ветка, container=контейнер, report=отчёт, **options)
        if отчёт.skipped:
            мир.журнал.append(_отчёт_кодека(отчёт, "written", расш))
        return data
    return bytes(_делать(milieu, записать, менять=False))


def _путь_файла_скрипта(f, file_type=None):
    """Имя для формата у файла, открытого скриптом: file_type или расширение имени."""
    имя = script_file_name(f) or ""
    if file_type is not None:
        return "file." + _строка(file_type, "file_type").lower().lstrip(".")
    if "." not in имя.rsplit("/", 1)[-1]:
        _отказ("give file_type= for a file opened by the script, e.g. file_type='stl'")
    return имя


def _прочитать_файл_скрипта(milieu, f):
    """Файл, открытый скриптом в 'rb': целиком, сразу, кусками — жетон живёт только во время
    вызова."""
    куски = []
    всего = 0
    while True:
        кусок = script_file_read(f, 1 << 20)
        if not кусок:
            break
        куски.append(кусок)
        всего += len(кусок)
        milieu.organism.stress(1 + len(кусок) // 65536)
    if isinstance(f, ScriptFileToken):
        milieu.organism.release(всего)
    return b"".join(куски)


def _импорт(milieu, мир, путь, данные=None, up=None, имя_узла=None, smoothing=None):
    """Файл (или байты с расширением) → новые узлы под контейнером. → список узлов."""
    расш = _проверить_формат(путь, ЧТЕНИЕ)
    if smoothing is not None and (расш != ".obj" or smoothing not in ("number", "mask")):
        _отказ("smoothing applies only to OBJ: number (default) or mask")
    if данные is None:
        данные = _прочитать_файл(milieu, путь)
    if up is None:
        up = "y" if расш in _Y_ВВЕРХ else "z"
    if up not in ("y", "z", "Y", "Z"):
        _отказ("up is 'z' (as is) or 'y' (the file is Y-up: turn it Z-up)")
    имя = имя_узла or _имя_без_расширения(путь)
    многофайл = _m.FORMATS[расш.lstrip(".")].multi

    def прочитать():
        корень, отчёт = _маски.import_file(
            мир.сцена, данные, расш, resources=_ресурсы(milieu, путь) if многофайл else None,
            name=имя, up=up.lower(), container=мир.контейнер, smoothing=smoothing)
        return ([] if корень is None else [корень]), отчёт
    узлы, отчёт = _делать(milieu, прочитать)
    if отчёт is not None and (отчёт.read or отчёт.skipped):
        мир.журнал.append(_отчёт_кодека(отчёт, "read", путь))
    for nd in мир.узлы():
        _поза(мир, nd)
    return узлы


# ═════════════════════════ CadQuery: геометрия тела и селекторы ═════════════════════════
#
# Цепочка CadQuery = стек фич `CADBody` micro3d, один к одному. Селекторы CadQuery
# переводятся в СОХРАНЁННЫЕ запросы либы (`faces(at_max=…)`, `edges(parallel=…)`), где это
# выражается один к одному: тогда стек живой — поменял глубину, отверстие нашло новый верх.
# Где не выражается (`#Z`, `not`, индекс `[n]`), запрос собирается из точек найденных граней
# (`faces(contains=…)`) — тоже сохраняется в .m3d, но к правке задним числом не привязан.

_центр_грани = _выбор_либы._face_center
_нормаль_грани = _выбор_либы._face_normal
_вид_грани = _выбор_либы._surface_kind

_ОСИ = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}
_ДОПУСК = 1e-6


def _v3(p):
    return (p.x, p.y, p.z) if hasattr(p, "x") else tuple(float(c) for c in p)


def _скал(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _вект(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _сумма(a, b, k=1.0):
    return (a[0] + b[0] * k, a[1] + b[1] * k, a[2] + b[2] * k)


def _разн(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _длина(a):
    return math.sqrt(_скал(a, a))


def _норм(a):
    L = _длина(a)
    if L < 1e-15:
        _отказ("a direction must not be zero")
    return (a[0] / L, a[1] / L, a[2] / L)


def _ядро(тело):
    """CADBody → вычисленное ядро (CadBody с brep и тегами)."""
    return тело.body()


def _грани_тела(ядро):
    return [f for f in ядро.brep.faces() if f.surface is not None]


def _рёбра_тела(ядро, без_швов=True):
    out = []
    for e in ядро.brep.all_edges():
        if без_швов:
            грани = {id(ce.loop.face) for ce in getattr(e, "coedges", ()) if ce.loop is not None}
            if len(грани) == 1 and len(getattr(e, "coedges", ())) >= 2:
                continue                      # шов круглой грани
        out.append(e)
    return out


def _точка_ребра(e):
    """Точка, лежащая НА ребре (середина) — для запроса edges(contains=…)."""
    cu = getattr(e, "curve", None)
    if cu is not None and type(cu).__name__ != "Line" and getattr(e, "t0", None) is not None \
            and hasattr(cu, "point"):
        t = (float(e.t0) + float(e.t1)) * 0.5
        return _v3(cu.point(t))
    a = _v3(e.v_start.point)
    b = _v3(e.v_end.point)
    return ((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5, (a[2] + b[2]) * 0.5)


def _центр_ребра(e):
    c = getattr(getattr(e, "curve", None), "center", None)
    return _v3(c) if c is not None else _точка_ребра(e)


def _направление_ребра(e):
    if type(getattr(e, "curve", None)).__name__ != "Line":
        return None
    d = _разн(_v3(e.v_end.point), _v3(e.v_start.point))
    L = _длина(d)
    return None if L < 1e-12 else (d[0] / L, d[1] / L, d[2] / L)


def _вершины_граней(грани):
    out = []
    seen = set()
    for f in грани:
        for l in f.loops:
            for ce in l.coedges:
                v = ce.start_vertex()
                if id(v) in seen:
                    continue
                seen.add(id(v))
                out.append(_v3(v.point))
    return out


def _точка_на_грани(f):
    """Точка внутри грани — для запроса faces(contains=…): центр, если он на грани."""
    c = _v3(_центр_грани(f))
    return c


# ── грамматика селекторов CadQuery ──
#
#   >Z <Z +Z -Z |Z #Z, вектором >(1,0,0); индекс >Z[1] >Z[-2]; %PLANE %CYLINDER %CONE
#   %SPHERE %CIRCLE %LINE; and or not, скобки; ПЛЮС имя: строка без символов грамматики —
#   короткое имя грани с картинки ("7") или тег фичи ("plate.end").

# ⚠ Без `re`: селектор пишет агент, а текст агента по правилам системы разбирается только
# TyphonRegex. Грамматика маленькая — разбор ручной, за один проход, линейный.

_ЗНАКИ_ЧИСЛА = frozenset("+-0123456789.eE")


def _пропустить_пробелы(текст, i):
    while i < len(текст) and текст[i].isspace():
        i += 1
    return i


def _ось_селектора(текст, i):
    """Ось после оператора: X|Y|Z или (a, b, c). → (направление, имя оси, новый i)."""
    i = _пропустить_пробелы(текст, i)
    if i < len(текст) and текст[i].upper() in _ОСИ:
        return _ОСИ[текст[i].upper()], текст[i].lower(), i + 1
    if i < len(текст) and текст[i] == "(":
        j = текст.find(")", i)
        if j < 0:
            _отказ("cannot read the selector %r: a vector needs a closing bracket" % текст)
        части = текст[i + 1:j].split(",")
        if len(части) != 3 or not all(ч.strip() and set(ч.strip()) <= _ЗНАКИ_ЧИСЛА
                                       for ч in части):
            _отказ("cannot read the selector %r: a vector is (x, y, z)" % текст)
        try:
            d = tuple(float(ч) for ч in части)
        except ValueError:
            _отказ("cannot read the selector %r: a vector is (x, y, z)" % текст)
        return _норм(d), None, j + 1
    _отказ("cannot read the selector %r near %r" % (текст, текст[i:i + 8]))


def _индекс_селектора(текст, i):
    """Необязательный [n] после направления. → (n или None, новый i)."""
    k = _пропустить_пробелы(текст, i)
    if k >= len(текст) or текст[k] != "[":
        return None, i
    j = текст.find("]", k)
    if j < 0:
        _отказ("cannot read the selector %r: an index needs ']'" % текст)
    тело = текст[k + 1:j].strip()
    цифры = тело[1:] if тело.startswith("-") else тело
    if not цифры.isdigit():
        _отказ("cannot read the selector %r: an index is a whole number, such as [0]" % текст)
    return int(тело), j + 1


def _разобрать_селектор(текст):
    токены = []
    i = 0
    n = len(текст)
    while True:
        i = _пропустить_пробелы(текст, i)
        if i >= n:
            break
        c = текст[i]
        if c in "><+-|#":
            d, имя_оси, i = _ось_селектора(текст, i + 1)
            индекс, i = _индекс_селектора(текст, i)
            токены.append(("dir", c, d, имя_оси, индекс))
            continue
        if c == "%":
            j = i + 1
            while j < n and текст[j].isalpha():
                j += 1
            if j == i + 1:
                _отказ("cannot read the selector %r: a type follows %%, such as %%PLANE" % текст)
            токены.append(("type", текст[i + 1:j].upper()))
            i = j
            continue
        if c in "()":
            токены.append(("par", c))
            i += 1
            continue
        j = i
        while j < n and not текст[j].isspace() and текст[j] not in "()":
            j += 1
        слово = текст[i:j]
        токены.append(("kw", слово) if слово in ("and", "or", "not") else ("name", слово))
        i = j
    return токены


class _Выбор:
    """Найденные элементы + сохраняемый запрос либы (или None, если не выражается)."""
    __slots__ = ("что", "элементы", "запрос")

    def __init__(self, что, элементы, запрос):
        self.что = что
        self.элементы = элементы
        self.запрос = запрос


def _ид(x):
    return id(x)


class _Селектор:
    """Разбор и вычисление строкового селектора над ядром тела."""

    def __init__(self, что, ядро, все, имена_грани=None):
        self.что = что                      # faces | edges | vertices
        self.ядро = ядро
        self.все = все                      # кандидаты (грани, рёбра, вершины-точки)
        self.имена_грани = имена_грани      # функция: короткое имя → теги (или None)

    # ── атомы ──

    def атом(self, т):
        вид = т[0]
        if вид == "type":
            return self._тип(т[1])
        if вид == "name":
            return self._имя(т[1])
        if вид == "dir":
            return self._направление(*т[1:])
        _отказ("cannot read the selector")

    def _тип(self, тип):
        if self.что == "faces":
            карта = {"PLANE": "plane", "CYLINDER": "cylinder", "CONE": "cone",
                     "SPHERE": "sphere"}
            if тип not in карта:
                return _Выбор("faces", [], None) if тип in ("TORUS", "BSPLINE", "BEZIER",
                                                             "REVOLUTION", "OFFSET",
                                                             "EXTRUSION") else \
                    _отказ("face types: %PLANE, %CYLINDER, %CONE, %SPHERE")
            q = _m.faces(surface=карта[тип])
            return _Выбор("faces", q.all(self.ядро), q)
        if self.что == "edges":
            if тип == "LINE":
                q = _m.edges(line=True)
            elif тип in ("CIRCLE", "ELLIPSE"):
                q = _m.edges(circle=True)
            else:
                _отказ("edge types: %LINE, %CIRCLE")
            return _Выбор("edges", [e for e in q.all(self.ядро) if e in self.все], q)
        _отказ("vertices have no type selector")

    def _имя(self, имя):
        if self.что != "faces":
            _отказ('a name selects a face here: .faces("7"); an edge between two faces is '
                   '.edges(("7", "8"))')
        теги = [имя]
        if self.имена_грани is not None:
            по_имени = self.имена_грани(имя)
            if по_имени is not None:
                теги = по_имени
        найдено = []
        for тег in теги:
            for f in _m.faces(name=тег).all(self.ядро):
                if f not in найдено:
                    найдено.append(f)
        if not найдено:
            _отказ('no face named "%s" on this part; names are in m3d.report() and on the '
                   'm3d.views() picture' % имя)
        if len(теги) == 1 and len(найдено) >= 1:
            return _Выбор("faces", найдено, _m.faces(name=теги[0]))
        return _Выбор("faces", найдено, None)

    def _направление(self, оп, d, имя_оси, индекс):
        if self.что == "faces":
            return self._грани_по_направлению(оп, d, имя_оси, индекс)
        if self.что == "edges":
            return self._рёбра_по_направлению(оп, d, имя_оси, индекс)
        return self._вершины_по_направлению(оп, d, индекс)

    def _центр(self, x):
        if self.что == "faces":
            return _v3(_центр_грани(x))
        if self.что == "edges":
            return _центр_ребра(x)
        return x

    def _по_удалению(self, кандидаты, d, макс, индекс):
        if not кандидаты:
            return []
        пары = [(_скал(self._центр(x), d), x) for x in кандидаты]
        пары.sort(key=lambda p: -p[0] if макс else p[0])
        группы = []
        for знач, x in пары:
            if группы and abs(группы[-1][0] - знач) <= 1e-6 * max(1.0, abs(знач)):
                группы[-1][1].append(x)
            else:
                группы.append([знач, [x]])
        k = 0 if индекс is None else индекс
        if k >= len(группы) or k < -len(группы):
            return []
        return группы[k][1]

    def _грани_по_направлению(self, оп, d, имя_оси, индекс):
        все = self.все
        if оп in "><":
            if индекс is None and имя_оси is not None:
                q = _m.faces(at_max=имя_оси) if оп == ">" else _m.faces(at_min=имя_оси)
                return _Выбор("faces", q.all(self.ядро), q)
            return _Выбор("faces", self._по_удалению(все, d, оп == ">", индекс), None)
        плоские = [(f, _нормаль_грани(f)) for f in все]
        плоские = [(f, _v3(n)) for f, n in плоские if n is not None]
        if оп in "+-":
            w = d if оп == "+" else (-d[0], -d[1], -d[2])
            найдено = [f for f, n in плоские if _скал(n, w) > 0.999]
            return _Выбор("faces", найдено, _m.faces(normal=w) if индекс is None else None)
        if оп == "|":
            найдено = [f for f, n in плоские if abs(_скал(n, d)) > 0.999]
            q = _m.faces(normal=d) | _m.faces(normal=(-d[0], -d[1], -d[2]))
            return _Выбор("faces", найдено, q)
        найдено = [f for f, n in плоские if abs(_скал(n, d)) < 1e-3]
        return _Выбор("faces", найдено, None)

    def _рёбра_по_направлению(self, оп, d, имя_оси, индекс):
        все = self.все
        if оп in "><":
            # как в CadQuery — по центру ребра (у либы at_max для прямого ребра берёт его
            # начальную точку, и вертикальные рёбра попадают в «верхние»); запрос либы
            # сохраняем, только если он выбрал ровно то же
            найдено = self._по_удалению(все, d, оп == ">", индекс)
            q = None
            if индекс is None and имя_оси is not None:
                кандидат = _m.edges(at_max=имя_оси) if оп == ">" else _m.edges(at_min=имя_оси)
                if {id(e) for e in кандидат.all(self.ядро)} == {id(e) for e in найдено}:
                    q = кандидат
            return _Выбор("edges", найдено, q)
        прямые = [(e, _направление_ребра(e)) for e in все]
        прямые = [(e, n) for e, n in прямые if n is not None]
        if оп == "|":
            найдено = [e for e, n in прямые if abs(_скал(n, d)) > 0.999]
            return _Выбор("edges", найдено, _m.edges(parallel=d, line=True))
        if оп == "#":
            найдено = [e for e, n in прямые if abs(_скал(n, d)) < 1e-3]
            return _Выбор("edges", найдено, None)
        w = d if оп == "+" else (-d[0], -d[1], -d[2])
        найдено = [e for e, n in прямые if _скал(n, w) > 0.999]
        return _Выбор("edges", найдено, None)

    def _вершины_по_направлению(self, оп, d, индекс):
        if оп in "><":
            return _Выбор("vertices", self._по_удалению(self.все, d, оп == ">", индекс), None)
        _отказ("vertices are selected with > or <, such as .vertices('>Z')")

    # ── выражение: or > and > not > атом ──

    def вычислить(self, текст):
        токены = _разобрать_селектор(текст)
        if not токены:
            _отказ("the selector is empty")
        self.т = токены
        self.i = 0
        итог = self._или()
        if self.i != len(self.т):
            _отказ("cannot read the selector %r" % текст)
        return итог

    def _взять(self):
        т = self.т[self.i] if self.i < len(self.т) else None
        return т

    def _или(self):
        л = self._и()
        while self._взять() == ("kw", "or"):
            self.i += 1
            п = self._и()
            л = self._объединить(л, п, "or")
        return л

    def _и(self):
        л = self._не()
        while self._взять() == ("kw", "and"):
            self.i += 1
            п = self._не()
            л = self._объединить(л, п, "and")
        return л

    def _не(self):
        if self._взять() == ("kw", "not"):
            self.i += 1
            п = self._не()
            ид = {_ид(x) for x in п.элементы}
            return _Выбор(self.что, [x for x in self.все if _ид(x) not in ид], None)
        return self._атом()

    def _атом(self):
        т = self._взять()
        if т is None:
            _отказ("the selector ends too early")
        if т == ("par", "("):
            self.i += 1
            в = self._или()
            if self._взять() != ("par", ")"):
                _отказ("a bracket in the selector is not closed")
            self.i += 1
            return в
        self.i += 1
        return self.атом(т)

    def _объединить(self, л, п, как):
        if как == "and":
            ид = {_ид(x) for x in п.элементы}
            элементы = [x for x in л.элементы if _ид(x) in ид]
            запрос = (л.запрос & п.запрос) if (л.запрос is not None and п.запрос is not None) \
                else None
        else:
            элементы = list(л.элементы)
            ид = {_ид(x) for x in элементы}
            элементы += [x for x in п.элементы if _ид(x) not in ид]
            запрос = (л.запрос | п.запрос) if (л.запрос is not None and п.запрос is not None) \
                else None
        return _Выбор(self.что, элементы, запрос)


def _запрос_по_точкам(что, элементы):
    """Сохраняемый запрос из точек найденных элементов: faces(contains=…) | …"""
    q = None
    for x in элементы:
        if что == "faces":
            э = _m.faces(contains=_точка_на_грани(x))
        else:
            э = _m.edges(contains=_точка_ребра(x))
        q = э if q is None else (q | э)
    return q


def _запрос_одного(что, x):
    if что == "faces":
        return _m.faces(contains=_точка_на_грани(x))
    return _m.edges(contains=_точка_ребра(x))


# ═════════════════════════ CadQuery: помощники операций ═════════════════════════

def _cq_сдвиг(w, сдвиг):
    """Временная копия указателя с плоскостью, сдвинутой по нормали (для box, both=True)."""
    if abs(сдвиг) < 1e-15:
        return w
    к = w._новый(пл=w._пл.сдвиг(сдвиг))
    if w._грань is not None:
        к._грань = (w._грань[0], w._грань[1] + сдвиг)
    return к


def _режим(т, combine):
    if combine in ("cut", "s", "subtract"):
        return _m.MODE_CUT
    if combine in ("intersect", "i"):
        return _m.MODE_INTERSECT
    if т is None or т.тело is None or not т.тело.stack:
        return _m.MODE_NEW
    return _m.MODE_ADD if combine in (True, "a", "add") else _m.MODE_NEW


def _выдавить(w, т, контуры, глубина, режим, имя, сдвиг=0.0, направление=1, насквозь=False):
    """Фичи эскиза и выдавливания для контуров в координатах CadQuery."""
    источник = _cq_сдвиг(w, сдвиг)
    фичи, _ = источник._эскиз_фичи(т, имя, контуры)
    фичи.append(_m.Extrude(depth=глубина, mode=режим, direction=направление, name=имя,
                           through=насквозь))
    return фичи


def _на_грани(w):
    """Плоскость указателя лежит прямо на грани (без смещения) → (запрос, перевод)."""
    if w._грань is None or abs(w._грань[1]) > 1e-12:
        return None


def _поли_узел(w, начинка, имя, мир, поза_точка=None, ось=None):
    """Полигональное тело CadQuery (сфера, тор, текст) — свой узел. → _ТелоCQ."""
    т = _ТелоCQ()
    т.poly = True
    with мир.сцена.edit():
        т.узел = мир.сцена.add(начинка, parent=мир.контейнер, name=мир.имя(имя))
    return т


def _поза_из_плоскости(мир, узел, пл, точка, фикс):
    """Поставить узел полигонального тела на точку плоскости CadQuery (оси плоскости)."""
    o = пл.в_мир(*точка)
    x, y, n = пл.x, пл.y, пл.n
    q = _кватернион_из_осей(x, y, n)
    п = _Поза(узел, фикс)
    п.loc = o
    п.quat = q
    мир.объекты[узел.id] = п
    п.применить(мир.сцена)



def _в_одной_позе(мир, а, б):
    def поза(т):
        return (т.узел or мир.контейнер).world_matrix().m
    return поза(а) == поза(б)


def _подготовить_операнды(мир, подготовка, узлы, основа=None):
    """Проверить непересечение поддеревьев до изменения любого операнда."""
    h = мир.сцена.h
    h.stress()
    h.charge(96 * len(узлы))
    корни = set(узлы)
    снятие = []
    for узел in узлы:
        if узел._scene is not мир.сцена or узел.parent is None:
            _отказ("Boolean operands must still be in the scene")
        ветка = подготовка.enter_context(мир.сцена._prepare_node_removal(узел))
        h.stress_amount(len(ветка) / 16)
        if any(у is основа or (у is not узел and у in корни) for у in ветка):
            _отказ("a Boolean needs independent operands outside the tool subtrees")
        снятие.append(ветка)
    return снятие


def _меш_в_мире(мир, узел, цель):
    """Полигональный меш узла с позой, запечённой в координаты узла `цель`."""
    p = узел.payload
    pm = None
    if isinstance(p, _m.PolyMesh):
        pm = p
    elif isinstance(getattr(type(p), "mesh", None), property):
        pm = p.mesh
    if not isinstance(pm, _m.PolyMesh):
        мир.сцена.to_poly(узел)
        pm = узел.payload
    M = узел.world_matrix()
    поз = pm.positions
    новые = []
    for i in range(pm.vertex_count):
        x, y, z = M.transform_point(поз[3 * i], поз[3 * i + 1], поз[3 * i + 2])
        новые.extend((x, y, z))
    _ = цель                                  # узлы деталей CadQuery стоят без позы
    return pm.with_positions(новые)


def _меры_слитого(milieu, узел):
    """Ранее сохранённая составная деталь может содержать перекрывающиеся части.
    Объём их объединения измеряется без создания узлов в сцене пользователя."""
    мир = _мир(milieu)

    def мерить():
        with мир.сцена._process() as h, h.scope():
            h.stress()
            части = iter(узел.payload.bodies)
            слитое = next(части).to_mesh(h)
            for часть in части:
                h.stress()
                слитое = _m.boolean_union(слитое, часть.to_mesh(h), h)
            врем = _m.Scene(unit=мир.сцена.unit, _h=h)
            with врем._process(shared=h):
                return врем.measure(врем.add(слитое))
    return _делать(milieu, мерить, менять=False)


def _найти_узел_по_id(мир, nid):
    for nd in мир.сцена.iter_nodes():
        if nd.id == nid:
            return nd
    return None


def _фича(т, step):
    if т is None or т.тело is None:
        _отказ("this part has no CAD history (it is a mesh or empty)")
    стек = т.тело.stack
    if isinstance(step, int) and not isinstance(step, bool):
        if not -len(стек) <= step < len(стек):
            _отказ("the history has steps 0..%d" % (len(стек) - 1))
        return стек[step]
    if isinstance(step, str):
        for ф in стек:
            if getattr(ф, "name", None) == step:
                return ф
        _отказ("no step named %r; names: %s" % (step, ", ".join(
            str(getattr(ф, "name", "")) for ф in стек if getattr(ф, "name", None))))
    _не_тот_тип("step is a number from history() or a step name")


def _параметры_фичи(ф):
    пар = []
    for k in getattr(ф, "persist", ()):
        if k in ("name", "face", "edge", "other", "sketch", "contours", "entities", "plane",
                 "three_points", "from_face", "points", "tol_sketch", "mode"):
            continue
        v = getattr(ф, k, None)
        if v is None or v is False:
            continue
        if isinstance(v, float):
            пар.append("%s=%.4g" % (k, v))
        elif isinstance(v, (int, str, bool, tuple)):
            пар.append("%s=%s" % (k, v))
    if getattr(ф, "enabled", True) is False:
        пар.append("OFF")
    return " ".join(пар)


def _модификатор(kind, angle, axis, amount, direction):
    if axis not in ("x", "y", "z"):
        _отказ("axis is 'x', 'y' or 'z'")
    a = None if angle is None else _число(angle, "angle")
    k = (kind or "").lower()
    if k == "bend":
        return _m.Bend(angle=a or 0.0, axis=axis, direction=_число(direction, "direction"))
    if k == "twist":
        return _m.Twist(angle=a or 0.0, axis=axis, direction=_число(direction, "direction"))
    if k == "taper":
        return _m.Taper(amount=_число(amount or 0.0, "amount"), axis=axis,
                        direction=_число(direction, "direction"))
    if k == "bevel":
        return _m.BevelModifier(amount=_число(amount if amount is not None else 0.1, "amount"),
                                angle=a if a is not None else 30.0)
    if k in ("auto_smooth", "autosmooth", "smooth"):
        return _m.AutoSmooth(angle=a if a is not None else 45.0)
    _отказ("modifier kinds: bend, twist, taper, bevel, auto_smooth")


# ═════════════════════════ CadQuery: тело, плоскость, эскиз ═════════════════════════

_ПлоскостьЛибы = _датумы_либы.WorkPlane
_на_грани = _запрос_brep._point_in_trimmed_face


def _точка_внутри_грани(f):
    """Точка, лежащая НА грани: центр, а если он в дыре (верх с отверстием) — ближе к краю."""
    c = _центр_грани(f)
    if _на_грани(c, f, 1e-5):
        return _v3(c)
    lp = f.outer_loop()
    for доля in (0.02, 0.1, 0.25, 0.5):
        for ce in (lp.coedges if lp is not None else ()):
            v = ce.start_vertex().point
            p = v + (c - v) * доля
            if _на_грани(p, f, 1e-5):
                return _v3(p)
    return _v3(c)


_точка_на_грани = _точка_внутри_грани       # noqa: F811  (уточнение из части геометрии)


class _ПлCQ:
    """Рабочая плоскость CadQuery: начало, xDir, нормаль (yDir = нормаль × xDir)."""
    __slots__ = ("o", "x", "n")

    def __init__(self, o, x, n):
        self.o = tuple(o)
        n = _норм(n)
        x = _разн(x, tuple(c * _скал(x, n) for c in n))
        self.x = _норм(x)
        self.n = n

    @property
    def y(self):
        return _вект(self.n, self.x)

    def в_мир(self, u, v):
        return _сумма(_сумма(self.o, self.x, u), self.y, v)

    def в_плоскость(self, p):
        d = _разн(p, self.o)
        return (_скал(d, self.x), _скал(d, self.y))

    def сдвиг(self, d):
        return _ПлCQ(_сумма(self.o, self.n, d), self.x, self.n)

    def три_точки(self):
        return (self.o, _сумма(self.o, self.x), _сумма(self.o, self.y))


ПЛОСКОСТИ = {
    "XY": ((1, 0, 0), (0, 0, 1)), "YZ": ((0, 1, 0), (1, 0, 0)), "ZX": ((0, 0, 1), (0, 1, 0)),
    "XZ": ((1, 0, 0), (0, -1, 0)), "YX": ((0, 1, 0), (0, 0, -1)), "ZY": ((0, 0, 1), (-1, 0, 0)),
    "front": ((1, 0, 0), (0, 0, 1)), "back": ((-1, 0, 0), (0, 0, -1)),
    "left": ((0, 0, 1), (-1, 0, 0)), "right": ((0, 0, -1), (1, 0, 0)),
    "top": ((1, 0, 0), (0, 1, 0)), "bottom": ((1, 0, 0), (0, -1, 0)),
}


def _xdir_cq(n):
    """xDir рабочей плоскости на грани, как в CadQuery: Z × нормаль, у горизонтальной — X."""
    xd = _вект((0.0, 0.0, 1.0), n)
    if _длина(xd) < 1e-9:
        return (1.0, 0.0, 0.0)
    return _норм(xd)


class _ТелоCQ:
    """Одно тело CadQuery: стек фич (`CADBody`) или полигональное тело (сфера, тор, текст,
    булеан под поворотом) — и его узел в сцене.

    ⚠ **Версии и ветки.** Объект CadQuery неизменяем: каждый вызов даёт новый, старый
    остаётся годным. Здесь каждый указатель помнит версию тела. Продолжение от СВЕЖЕГО
    указателя меняет тело на месте (линейная цепочка — одно тело, один узел). Продолжение
    от СТАРОГО — ветка: тело восстанавливается из снимка той версии (`dump_object`) в новый
    узел, и ветки не делят объекты фич (проба этапа 0: префикс стека их делил)."""

    __slots__ = ("тело", "узел", "версия", "снимки", "poly", "счёт", "имя_узла", "__weakref__")

    def __init__(self):
        self.тело = None          # CADBody
        self.узел = None
        self.версия = 0
        self.снимки = {}          # версия → байты dump_object (CADBody или полигональная начинка)
        self.poly = False         # тело полигональное: CAD-операции дальше недоступны
        self.счёт = {}            # имена фич: hole, hole2…
        self.имя_узла = None

    def имя_фичи(self, основа):
        k = self.счёт.get(основа, 0) + 1
        self.счёт[основа] = k
        return основа if k == 1 else "%s%d" % (основа, k)

    def снимок(self, h):
        """(вид, байты): «начинка» — узел целиком (меш, контейнер), «тело» — стек фич."""
        if self.poly:
            return ("начинка", _m.dump_object(self.узел.payload, h=h)) if self.узел is not None \
                else None
        if self.узел is not None and isinstance(self.узел.payload, _m.MultiObject):
            return ("начинка", _m.dump_object(self.узел.payload, h=h))
        return ("тело", _m.dump_object(self.тело, h=h)) if self.тело is not None else None


def _сущность_в_либу(спец, перевод):
    """Сущность эскиза в координатах плоскости CadQuery → сущность либы в координатах её
    плоскости. `перевод(u, v)` → (u', v'), `поворот` — угол между осями X (радианы)."""
    вид = спец[0]
    if вид == "seg":
        return _m.Seg2(перевод(*спец[1]), перевод(*спец[2]))
    if вид == "circle":
        return _m.Circle2(перевод(*спец[1]), спец[2])
    if вид == "arc3":
        return _m.Arc2.three_points(перевод(*спец[1]), перевод(*спец[2]), перевод(*спец[3]))
    _отказ("this sketch element cannot be used here")


def _перевод_плоскостей(пл_cq, пл_либы):
    """Функция (u, v) плоскости CadQuery → (u', v') плоскости либы (обе в одной плоскости)."""
    def перевод(u, v):
        p = пл_cq.в_мир(u, v)
        d = _разн(p, _v3(пл_либы.origin))
        x = _v3(пл_либы.xdir)
        y = _v3(пл_либы.ydir())
        return (_скал(d, x), _скал(d, y))
    return перевод


# ── перенос и поворот тела — перепись фич (тело остаётся CAD, булеан идёт в одной позе) ──

def _вращение(ось, угол):
    """Матрица 3×3 поворота вокруг единичной оси (радианы)."""
    x, y, z = _норм(ось)
    c, s = math.cos(угол), math.sin(угол)
    C = 1 - c
    return ((c + x * x * C, x * y * C - z * s, x * z * C + y * s),
            (y * x * C + z * s, c + y * y * C, y * z * C - x * s),
            (z * x * C - y * s, z * y * C + x * s, c + z * z * C))


def _на_матрицу(M, v):
    return (M[0][0] * v[0] + M[0][1] * v[1] + M[0][2] * v[2],
            M[1][0] * v[0] + M[1][1] * v[1] + M[1][2] * v[2],
            M[2][0] * v[0] + M[2][1] * v[1] + M[2][2] * v[2])


class _Движение:
    """Жёсткое движение p → M·(p − c) + c + t."""

    def __init__(self, M=None, центр=(0.0, 0.0, 0.0), сдвиг=(0.0, 0.0, 0.0)):
        self.M = M or ((1, 0, 0), (0, 1, 0), (0, 0, 1))
        self.c = центр
        self.t = сдвиг

    def точка(self, p):
        p = _v3(p)
        return _сумма(_сумма(_на_матрицу(self.M, _разн(p, self.c)), self.c), self.t)

    def вектор(self, v):
        return _на_матрицу(self.M, _v3(v))

    def ось(self, имя):
        """Куда уходит ось («z») — имя оси со знаком или None (поворот не на 90°)."""
        v = self.вектор(_ОСИ[имя.upper()])
        for k, (n, e) in enumerate(_ОСИ.items()):
            if abs(abs(_скал(v, e)) - 1.0) < 1e-9:
                return n.lower(), _скал(v, e) > 0
        return None


def _двинуть_запрос(q, д, ядро=None, что="faces"):
    """Перенести сохранённый запрос под движение тела."""
    if q is None:
        return None
    крит = dict(q.crit)
    нов = {}
    for k, v in крит.items():
        if k == "contains":
            нов[k] = д.точка(v)
        elif k in ("normal", "parallel"):
            нов[k] = д.вектор(v)
        elif k in ("at_max", "at_min"):
            куда = д.ось(v)
            if куда is None:
                return None                       # поворот не на 90° — по точкам
            ось, плюс = куда
            нов["at_max" if (k == "at_max") == плюс else "at_min"] = ось
        elif k == "on_face":
            нов[k] = _двинуть_запрос(v, д, ядро, "faces")
            if нов[k] is None:
                return None
        else:
            нов[k] = v
    итог = type(q)(**нов)
    for вид, другой in q._ops:
        д2 = _двинуть_запрос(другой, д, ядро, что)
        if д2 is None:
            return None
        итог = (итог & д2) if вид == "and" else (итог | д2)
    return итог


def _двинуть_тело(тело, д, ядро=None):
    """Переписать фичи CADBody под движение (на месте). Запрос, не переводимый поворотом,
    закрепляется точками найденного на теле ДО движения и двигается как точки."""
    if ядро is None:
        ядро = _ядро(тело)
    for ф in тело.stack:
        имя = type(ф).__name__
        if имя == "PlaneFeature":
            if getattr(ф, "three_points", None) is not None:
                ф.three_points = tuple(д.точка(p) for p in ф.three_points)
            elif getattr(ф, "from_face", None) is not None:
                ф.from_face = _закрепить(ядро, ф.from_face, д, "faces")
        elif имя == "SketchFeature":
            if ф.face is not None:
                ф.face = _закрепить(ядро, ф.face, д, "faces")
        elif имя == "Hole":
            ф.face = _закрепить(ядро, ф.face, д, "faces")
        elif имя == "Chamfer":
            ф.edge = _закрепить(ядро, ф.edge, д, "edges")
        elif имя == "Boolean":
            if isinstance(ф.other, _m.CADBody):
                _двинуть_тело(ф.other, д)
    тело.invalidate()


def _закрепить(ядро, q, д, что):
    нов = _двинуть_запрос(q, д, None, что)
    if нов is not None:
        return нов
    if что == "faces":
        найдено = q.all(ядро)
        точки = [д.точка(_точка_внутри_грани(f)) for f in найдено]
        итог = None
        for p in точки:
            э = _m.faces(contains=p)
            итог = э if итог is None else (итог | э)
        return итог or q
    найдено = q.all(ядро)
    итог = None
    for e in найдено:
        э = _m.edges(contains=д.точка(_точка_ребра(e)))
        итог = э if итог is None else (итог | э)
    return итог or q


# ═════════════════════════ CadQuery: Workplane ═════════════════════════

_ЦВЕТА_CQ = {
    "red": (1, 0, 0), "green": (0, 0.5, 0), "blue": (0, 0, 1), "yellow": (1, 1, 0),
    "orange": (1, 0.5, 0), "purple": (0.5, 0, 0.5), "violet": (0.93, 0.51, 0.93),
    "pink": (1, 0.75, 0.8), "cyan": (0, 1, 1), "magenta": (1, 0, 1), "white": (1, 1, 1),
    "black": (0, 0, 0), "gray": (0.5, 0.5, 0.5), "grey": (0.5, 0.5, 0.5),
    "lightgray": (0.83, 0.83, 0.83), "darkgray": (0.33, 0.33, 0.33),
    "brown": (0.6, 0.3, 0.1), "gold": (1, 0.84, 0), "silver": (0.75, 0.75, 0.75),
    "steelblue": (0.27, 0.51, 0.71), "navy": (0, 0, 0.5), "teal": (0, 0.5, 0.5),
    "lime": (0, 1, 0), "olive": (0.5, 0.5, 0), "maroon": (0.5, 0, 0), "tan": (0.82, 0.71, 0.55),
    "beige": (0.96, 0.96, 0.86), "skyblue": (0.53, 0.81, 0.92), "darkgreen": (0, 0.39, 0),
}


_ЗНАКИ_ИМЕНИ = frozenset("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ")


def _цвет_cq(c):
    """Цвет CadQuery: имя, кортеж (r, g, b[, a]) в 0..1 (или 0..255), объект Color."""
    if hasattr(c, "_rgba"):
        return c._rgba
    if isinstance(c, str):
        ключ = c.lower().replace(" ", "").replace("_", "")
        ключ = ключ.rstrip("0123456789")
        if ключ not in _ЦВЕТА_CQ:
            _отказ("unknown colour %r; use a name such as 'red' or (r, g, b) from 0 to 1" % c)
        r, g, b = _ЦВЕТА_CQ[ключ]
        return (float(r), float(g), float(b), 1.0)
    if isinstance(c, (list, tuple)) and len(c) in (3, 4):
        вс = [_число(x, "colour") for x in c]
        if max(вс[:3]) > 1.0:
            вс = [x / 255.0 for x in вс[:3]] + вс[3:]
        if len(вс) == 3:
            вс.append(1.0)
        return tuple(вс)
    _не_тот_тип("a colour is a name such as 'red', a tuple (r, g, b) or cq.Color(...)")


def _лин(c):
    """sRGB 0..1 → линейный (материал либы — линейный)."""
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _материал_цвета(rgba, имя="color"):
    r, g, b, a = rgba
    return _m.StandardMaterial(имя, base_color=(_лин(r), _лин(g), _лин(b), a) if a < 1.0
                               else (_лин(r), _лин(g), _лин(b)))


def _точки_cq(значение, что="points"):
    """Список точек CadQuery: (x, y), (x, y, z), Vector, Location."""
    if not isinstance(значение, (list, tuple)):
        _не_тот_тип("%s is a list of (x, y) points" % что)
    out = []
    for p in значение:
        if hasattr(p, "_кортеж"):
            p = p._кортеж()
        if hasattr(p, "_сдвиг"):
            p = p._сдвиг
        if not isinstance(p, (list, tuple)) or len(p) not in (2, 3):
            _не_тот_тип("%s is a list of (x, y) points" % что)
        out.append((_число(p[0], что), _число(p[1], что)))
    return out


@typhon_type
class Workplane:
    """Объект CadQuery: тело + рабочая плоскость + выбор + ожидающий эскиз."""

    TYPHON_QUALNAME = "cadquery.cq.Workplane"
    TYPHON_RETURNABLE = staticmethod(_снимок_модели)
    TYPHON_DESCRIPTION = (
        "publish_result(part) sends one current complete solid as M3D. Finish sketches first. "
        "For the parent of a selection use part.findSolid(). Publish before the next edit to "
        "keep an earlier version. "
        "cadquery.Workplane: chain calls — cq.Workplane('XY').box(80, 60, "
        "10).faces('>Z').workplane().hole(5).edges('|Z').chamfer(1). Every call returns a "
        "new object; obj cannot bind an existing scene node. The part is in the scene at once, so m3d.report() lists its faces "
        "and m3d.views() draws them. Selectors: >Z <Z +Z -Z |Z #Z, [n], %PLANE %CYLINDER "
        "%LINE %CIRCLE, and/or/not — and a face name from the picture or report, "
        ".faces('7'), or a feature tag, .faces('hole.wall'); .edges(('7', '8')) is the edge "
        "between two faces. hole() takes a DIAMETER, circle() a RADIUS.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._т = None                # _ТелоCQ
        self._версия = 0
        self._целое = False          # результат шага, отдельно от ссылки на родительское тело
        self._пл = _ПлCQ((0, 0, 0), (1, 0, 0), (0, 0, 1))
        self._грань = None            # (запрос грани, смещение по нормали) — плоскость на грани
        self._точки = None            # стек точек в координатах плоскости
        self._допуск_эскиза = None
        self._эскиз = []              # ожидающие контуры: списки спецификаций сущностей
        self._цепь = None             # открытая ломаная: {"start", "cur", "items"}
        self._построение = []         # вершины вспомогательных фигур (forConstruction)
        self._выбор = None            # _Выбор (faces/edges/vertices)
        self._родитель = None
        self._метки = None            # общий словарь меток цепочки

    @typhon_constructor
    def _создать(self, inPlane: object = "XY", origin: tuple = (0, 0, 0),
                 obj: object = None) -> None:
        _усыновить(self, CadqueryModule(self.milieu)._Workplane(inPlane, origin, obj))

    # ── копия ──

    def _новый(self, **поля):
        w = Workplane(self.milieu)
        w._т = self._т
        # Только шаг построения или явный выбор тела возвращает деталь.
        # Перенос метки без смены стека сохраняет выбор.
        w._целое = self._целое if not поля else False
        w._версия = self._версия
        w._пл = self._пл
        w._грань = self._грань
        w._точки = self._точки
        w._эскиз = list(self._эскиз)
        w._допуск_эскиза = self._допуск_эскиза if поля.get("эскиз", w._эскиз) else None
        w._цепь = None if self._цепь is None else dict(self._цепь, items=list(self._цепь["items"]))
        w._построение = list(self._построение)
        w._выбор = self._выбор
        w._родитель = self
        w._метки = self._метки if self._метки is not None else {}
        if self._метки is None:
            self._метки = w._метки
        for k, v in поля.items():
            setattr(w, "_" + k, v)
        return w

    def _мир(self):
        return _мир(self.milieu)

    def _m3d_узел(self):
        """Узел детали в сцене (указатель на старую версию — ветка в свой узел)."""
        т = self._свежее_тело()
        if т is None or т.узел is None:
            _отказ("this object has no solid yet: make one with box(), extrude() or revolve()")
        return т.узел

    # ── тело и ветки ──

    def _свежее_тело(self):
        """Тело этой версии: свежий указатель — то же тело; старый — ветка из снимка."""
        т = self._т
        if т is None or т.версия == self._версия:
            return т
        снимок = т.снимки.get(self._версия)
        if снимок is None:
            return т
        мир = self._мир()
        нов = _ТелоCQ()
        нов.счёт = dict(т.счёт)
        нов.poly = снимок[0] == "начинка" and т.poly
        старое_имя = т.узел.name if т.узел is not None else "part"

        def ветка():
            вид, байты = снимок
            with мир.сцена._process() as h:
                начинка = _m.load_object(байты, h=h)
            if вид == "начинка":
                нов.узел = мир.сцена.add(начинка, parent=мир.контейнер,
                                         name=мир.имя(старое_имя.split(".")[0]))
                if isinstance(начинка, _m.MultiObject):
                    for тело in начинка.bodies:
                        if isinstance(тело, _m.CADBody):
                            нов.тело = тело
                            break
            else:
                нов.тело = начинка
                нов.узел = мир.сцена.add_body(нов.тело, parent=мир.контейнер,
                                              name=мир.имя(старое_имя.split(".")[0]))
        _делать(self.milieu, ветка)
        мир.журнал.append('branch: "%s" is a copy of "%s" as it was before later calls '
                          '(an older CadQuery object was continued)' % (нов.узел.name,
                                                                        старое_имя))
        self._т = нов
        self._версия = нов.версия
        return нов

    def _изменить(self, работа, имя_узла="part"):
        """Изменение тела: на месте (свежий указатель) или в ветке. `работа(т)` правит тело.
        → новый Workplane на новую версию; выбор и эскиз сброшены."""
        мир = self._мир()
        мир.единицы_от("cq")
        т = self._свежее_тело()
        if т is None:
            т = _ТелоCQ()

        def сделать():
            работа(т)
            if т.узел is None and (т.тело is not None):
                т.узел = мир.сцена.add_body(т.тело, parent=мир.контейнер,
                                            name=мир.имя(т.имя_узла or имя_узла))
        with _процесс(self.milieu) as h:
            снимок = _без_чужих_слов(т.снимок, h)
            счёт = dict(т.счёт)
            try:
                _делать(self.milieu, сделать)
            except BaseException:
                т.счёт = счёт
                raise
            if снимок is not None:
                т.снимки[т.версия] = снимок
                мир.учёт.сохранить(т, len(снимок[1]))
        т.версия += 1
        w = self._новый(т=т, версия=т.версия, целое=True, эскиз=[], цепь=None, построение=[],
                        выбор=None, точки=None)
        return w

    def _добавить(self, т, фичи):
        """Положить фичи наверх стека; если хоть одна не сработала — снять их и отказать,
        как падает операция CadQuery (тело остаётся прежним)."""
        if т.poly:
            _отказ("this part is a mesh now (after a sphere, torus, text or an explicit mesh Boolean of "
                   "parts): CAD operations on it are not possible; build the CAD part first "
                   "and add the mesh shapes last")
        тело = т.тело if т.тело is not None else _m.CADBody()
        with self._мир().сцена._process() as h:
            try:
                тело.apply_features(фичи, h=h)
            except _m.UnsupportedError as ошибка:
                подсказка = ошибка.hint or ""
                if ошибка.code == "EXTRUDE_BOOLEAN_REFUSED":
                    if "into the material" in подсказка:
                        подсказка = "build outward or use cutBlind(-depth) for a pocket"
                    elif "out into the air" in подсказка:
                        подсказка = "use cutBlind(-depth) to cut into the material"
                код = (ошибка.code or "CAD") + ": "
                сообщение = str(ошибка)
                if not сообщение.startswith(код):
                    сообщение = код + сообщение
                _отказ(сообщение + (". " + подсказка if подсказка else ""))
        т.тело = тело
        if т.узел is not None and isinstance(т.узел.payload, _m.MultiObject):
            т.узел.payload.invalidate()

    def _ядро(self):
        т = self._свежее_тело()
        if т is None or т.тело is None:
            if т is not None and т.poly:
                _отказ("this part is a mesh now: faces and edges are selected by name with "
                       "m3d tools, not by CadQuery selectors")
            _отказ("there is no solid yet: make one with box(), extrude() or revolve()")
        return _ядро(т.тело)

    # ── плоскость и точки ──

    def _точки_плоскости(self):
        return list(self._точки) if self._точки else [(0.0, 0.0)]

    def _плоскость_эскиза(self, т, имя):
        """Фича плоскости для эскиза и перевод координат CadQuery → координаты либы."""
        if self._грань is not None:
            запрос, сдвиг = self._грань
            ядро = _ядро(т.тело)
            f = запрос.one(ядро) if hasattr(запрос, "one") else запрос
            пл_либы = _ПлоскостьЛибы.from_face("x", f)
            if abs(сдвиг) > 1e-12:
                пл_либы = _ПлоскостьЛибы.offset("x", пл_либы, сдвиг)
                фича_пл = _m.PlaneFeature(имя + ".plane", from_face=запрос, d=сдвиг)
                return ("plane", фича_пл), _перевод_плоскостей(self._пл, пл_либы)
            return ("face", запрос), _перевод_плоскостей(self._пл, пл_либы)
        фича_пл = _m.PlaneFeature(имя + ".plane", three_points=self._пл.три_точки())
        return ("plane", фича_пл), (lambda u, v: (u, v))

    def _эскиз_фичи(self, т, имя, спец_списки):
        """Фичи: [PlaneFeature?, SketchFeature] для контуров в координатах CadQuery."""
        (вид, опора), перевод = self._плоскость_эскиза(т, имя)
        сущности = []
        for спец in спец_списки:
            for s in спец:
                сущности.append(_сущность_в_либу(s, перевод))
        if вид == "face":
            return [_m.SketchFeature(имя + ".sketch", face=опора, entities=сущности,
                                     tol_sketch=self._допуск_эскиза)], перевод
        return [опора, _m.SketchFeature(имя + ".sketch", plane=опора.name,
                                        entities=сущности, tol_sketch=self._допуск_эскиза)], перевод

    def _ожидающие(self, что="extrude"):
        контуры = list(self._эскиз)
        if self._цепь is not None and self._цепь["items"]:
            _отказ("the outline is still open: finish it with close() before %s()" % что)
        if not контуры:
            _отказ("nothing to %s: draw a closed outline first (rect, circle, polygon, "
                   "polyline(...).close())" % что)
        return контуры

    # ═══════ создание ═══════

    def _с_точками(self, точки):
        return self._новый(точки=точки)

    # ── 2D ──

    def _добавить_контуры(self, контуры, построение=False):
        if построение:
            вершины = []
            for к in контуры:
                for s in к:
                    if s[0] == "seg":
                        вершины.append(s[1])
            return self._новый(построение=self._построение + вершины)
        return self._новый(эскиз=self._эскиз + контуры)

    @typhon_visible(
        "Rectangle centred on each point (centered=False: the point is the lower-left "
        "corner), as CadQuery's rect. forConstruction=True makes only its corners, for "
        ".vertices().hole(...).")
    def rect(self, xLen: float, yLen: float, centered: object = True,
             forConstruction: bool = False) -> "Workplane":
        self.milieu.organism.stress(1)
        w, h = _число(xLen, "xLen"), _число(yLen, "yLen")
        if w <= 0 or h <= 0:
            _отказ("rect sizes must be positive")
        cx, cy = (centered, centered) if isinstance(centered, bool) else tuple(centered)[:2]
        контуры = []
        for (x, y) in self._точки_плоскости():
            x0 = x - w / 2 if cx else x
            y0 = y - h / 2 if cy else y
            a, b, c, d = (x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)
            контуры.append([("seg", a, b), ("seg", b, c), ("seg", c, d), ("seg", d, a)])
        return self._добавить_контуры(контуры, _флаг(forConstruction, "forConstruction"))

    @typhon_visible("Circle of the given RADIUS on each point, as CadQuery's circle.")
    def circle(self, radius: float, forConstruction: bool = False) -> "Workplane":
        self.milieu.organism.stress(1)
        r = _число(radius, "radius")
        if r <= 0:
            _отказ("radius must be positive")
        if forConstruction:
            return self
        return self._добавить_контуры([[("circle", p, r)] for p in self._точки_плоскости()])

    @typhon_visible(
        "Regular polygon with nSides inscribed in a circle of the given DIAMETER on each "
        "point (circumscribed=True: the circle is inside it), as CadQuery's polygon.")
    def polygon(self, nSides: int, diameter: float, forConstruction: bool = False,
                circumscribed: bool = False) -> "Workplane":
        self.milieu.organism.stress(1)
        n = _целое(nSides, "nSides")
        if n < 3 or n.bit_length() > БИТ_СЧЁТА:
            _отказ("a polygon has 3 or more sides")
        r = _число(diameter, "diameter") / 2.0
        if circumscribed:
            r = r / math.cos(math.pi / n)
        контуры = []
        for (x, y) in self._точки_плоскости():
            вер = [(x + r * math.cos(2 * math.pi * i / n), y + r * math.sin(2 * math.pi * i / n))
                   for i in range(n)]
            контуры.append([("seg", вер[i], вер[(i + 1) % n]) for i in range(n)])
        return self._добавить_контуры(контуры, _флаг(forConstruction, "forConstruction"))

    @typhon_visible(
        "Slot (stadium) of overall length and width diameter on each point, turned by "
        "angle degrees, as CadQuery's slot2D.")
    def slot2D(self, length: float, diameter: float, angle: float = 0) -> "Workplane":
        self.milieu.organism.stress(1)
        L, d = _число(length, "length"), _число(diameter, "diameter")
        if d <= 0 or L <= d:
            _отказ("slot2D: length must be larger than diameter, both positive")
        a = math.radians(_число(angle, "angle"))
        r = d / 2
        h = (L - d) / 2
        ux, uy = math.cos(a), math.sin(a)
        nx, ny = -uy, ux
        контуры = []
        for (x, y) in self._точки_плоскости():
            p1 = (x - ux * h, y - uy * h)
            p2 = (x + ux * h, y + uy * h)
            a1, b1 = (p1[0] - nx * r, p1[1] - ny * r), (p2[0] - nx * r, p2[1] - ny * r)
            a2, b2 = (p2[0] + nx * r, p2[1] + ny * r), (p1[0] + nx * r, p1[1] + ny * r)
            контуры.append([("seg", a1, b1), ("arc3", b1, (p2[0] + ux * r, p2[1] + uy * r), a2),
                            ("seg", a2, b2), ("arc3", b2, (p1[0] - ux * r, p1[1] - uy * r),
                                              a1)])
        return self._добавить_контуры(контуры)

    @typhon_visible("rare::Ellipses cannot be drawn in a sketch here; use polygon or polyline.")
    def ellipse(self, x_radius: float, y_radius: float) -> "Workplane":
        self.milieu.organism.stress(1)
        _отказ("an ellipse cannot be drawn in a sketch here; approximate it with "
               "polyline([...]).close() or use circle")

    # ── ломаная ──

    def _цепь_или_новая(self):
        if self._цепь is not None:
            return dict(self._цепь, items=list(self._цепь["items"]))
        старт = self._точки_плоскости()[0] if self._точки else (0.0, 0.0)
        return {"start": старт, "cur": старт, "items": []}

    def _к(self, точка, вид="seg", промежуточная=None):
        ц = self._цепь_или_новая()
        if вид == "seg":
            if math.dist(ц["cur"], точка) > 1e-12:
                ц["items"].append(("seg", ц["cur"], точка))
        else:
            ц["items"].append(("arc3", ц["cur"], промежуточная, точка))
        ц["cur"] = точка
        return self._новый(цепь=ц)

    @typhon_visible("Start a new outline at (x, y), as CadQuery's moveTo.")
    def moveTo(self, x: float = 0, y: float = 0) -> "Workplane":
        self.milieu.organism.stress(1)
        p = (_число(x, "x"), _число(y, "y"))
        return self._новый(цепь={"start": p, "cur": p, "items": []}, точки=[p])

    @typhon_visible("Move the start of the outline by (xDist, yDist), as CadQuery's move.")
    def move(self, xDist: float = 0, yDist: float = 0) -> "Workplane":
        self.milieu.organism.stress(1)
        ц = self._цепь_или_новая()
        p = (ц["cur"][0] + _число(xDist, "xDist"), ц["cur"][1] + _число(yDist, "yDist"))
        return self._новый(цепь={"start": p, "cur": p, "items": []}, точки=[p])

    @typhon_visible("Line to the point (x, y), as CadQuery's lineTo.")
    def lineTo(self, x: float, y: float, forConstruction: bool = False) -> "Workplane":
        self.milieu.organism.stress(1)
        return self._к((_число(x, "x"), _число(y, "y")))

    @typhon_visible("Line by (xDist, yDist) from the current point, as CadQuery's line.")
    def line(self, xDist: float, yDist: float, forConstruction: bool = False) -> "Workplane":
        self.milieu.organism.stress(1)
        ц = self._цепь_или_новая()
        return self._к((ц["cur"][0] + _число(xDist, "xDist"),
                        ц["cur"][1] + _число(yDist, "yDist")))

    @typhon_visible("Horizontal line of the given length, as CadQuery's hLine.")
    def hLine(self, distance: float, forConstruction: bool = False) -> "Workplane":
        self.milieu.organism.stress(1)
        ц = self._цепь_или_новая()
        return self._к((ц["cur"][0] + _число(distance, "distance"), ц["cur"][1]))

    @typhon_visible("Vertical line of the given length, as CadQuery's vLine.")
    def vLine(self, distance: float, forConstruction: bool = False) -> "Workplane":
        self.milieu.organism.stress(1)
        ц = self._цепь_или_новая()
        return self._к((ц["cur"][0], ц["cur"][1] + _число(distance, "distance")))

    @typhon_visible("Horizontal line to x, as CadQuery's hLineTo.")
    def hLineTo(self, xCoord: float, forConstruction: bool = False) -> "Workplane":
        self.milieu.organism.stress(1)
        ц = self._цепь_или_новая()
        return self._к((_число(xCoord, "xCoord"), ц["cur"][1]))

    @typhon_visible("Vertical line to y, as CadQuery's vLineTo.")
    def vLineTo(self, yCoord: float, forConstruction: bool = False) -> "Workplane":
        self.milieu.organism.stress(1)
        ц = self._цепь_или_новая()
        return self._к((ц["cur"][0], _число(yCoord, "yCoord")))

    @typhon_visible("Line of the given length at angle degrees, as CadQuery's polarLine.")
    def polarLine(self, distance: float, angle: float,
                  forConstruction: bool = False) -> "Workplane":
        self.milieu.organism.stress(1)
        ц = self._цепь_или_новая()
        d, a = _число(distance, "distance"), math.radians(_число(angle, "angle"))
        return self._к((ц["cur"][0] + d * math.cos(a), ц["cur"][1] + d * math.sin(a)))

    @typhon_visible("Line to the point at distance and angle from the origin, as "
                    "CadQuery's polarLineTo.")
    def polarLineTo(self, distance: float, angle: float,
                    forConstruction: bool = False) -> "Workplane":
        self.milieu.organism.stress(1)
        d, a = _число(distance, "distance"), math.radians(_число(angle, "angle"))
        return self._к((d * math.cos(a), d * math.sin(a)))

    @typhon_visible(
        "Lines through the points (x, y), as CadQuery's polyline; close() closes it. "
        "includeCurrent=True starts from the current point.")
    def polyline(self, listOfXYTuple: list, forConstruction: bool = False,
                 includeCurrent: bool = False) -> "Workplane":
        self.milieu.organism.stress(1)
        точки = _точки_cq(listOfXYTuple)
        if len(точки) < 2 and not includeCurrent:
            _отказ("polyline needs at least two points")
        if includeCurrent:
            ц = self._цепь_или_новая()
        else:
            ц = {"start": точки[0], "cur": точки[0], "items": []}
            точки = точки[1:]
        for p in точки:
            if math.dist(ц["cur"], p) > 1e-12:
                ц["items"].append(("seg", ц["cur"], p))
            ц["cur"] = p
        return self._новый(цепь=ц)

    @typhon_visible("Arc through point1 ending at point2, as CadQuery's threePointArc.")
    def threePointArc(self, point1: tuple, point2: tuple,
                      forConstruction: bool = False) -> "Workplane":
        self.milieu.organism.stress(1)
        p1 = _точки_cq([point1])[0]
        p2 = _точки_cq([point2])[0]
        return self._к(p2, "arc", p1)

    def _дуга_радиуса(self, конец, r):
        ц = self._цепь_или_новая()
        a = ц["cur"]
        b = конец
        хорда = math.dist(a, b)
        if хорда < 1e-12 or abs(r) < хорда / 2 - 1e-12:
            _отказ("radiusArc: the radius is too small for this end point")
        h = math.sqrt(max(r * r - хорда * хорда / 4, 0.0))
        mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        ux, uy = (b[0] - a[0]) / хорда, (b[1] - a[1]) / хорда
        # центр — справа от хорды при r > 0 (как в CadQuery), дуга — с другой стороны
        s = 1.0 if r > 0 else -1.0
        cx, cy = mx + s * uy * h, my - s * ux * h
        vx, vy = mx - cx, my - cy
        L = math.hypot(vx, vy) or 1.0
        средняя = (cx + vx / L * abs(r), cy + vy / L * abs(r))
        return self._к(b, "arc", средняя)

    @typhon_visible("Arc of the given radius to endPoint (the sign picks the side), as "
                    "CadQuery's radiusArc.")
    def radiusArc(self, endPoint: tuple, radius: float,
                  forConstruction: bool = False) -> "Workplane":
        self.milieu.organism.stress(1)
        return self._дуга_радиуса(_точки_cq([endPoint])[0], _число(radius, "radius"))

    @typhon_visible("Arc to endPoint bulging by sag, as CadQuery's sagittaArc.")
    def sagittaArc(self, endPoint: tuple, sag: float,
                   forConstruction: bool = False) -> "Workplane":
        self.milieu.organism.stress(1)
        ц = self._цепь_или_новая()
        a = ц["cur"]
        b = _точки_cq([endPoint])[0]
        s = _число(sag, "sag")
        хорда = math.dist(a, b)
        if хорда < 1e-12 or abs(s) < 1e-12:
            _отказ("sagittaArc needs a distinct end point and a non-zero sag")
        mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        ux, uy = (b[0] - a[0]) / хорда, (b[1] - a[1]) / хорда
        средняя = (mx - uy * s, my + ux * s)
        return self._к(b, "arc", средняя)

    @typhon_visible("rare::Splines cannot be drawn here; use polyline or threePointArc.")
    def spline(self, listOfXYTuple: list, tangents: list = None,
               includeCurrent: bool = False) -> "Workplane":
        self.milieu.organism.stress(1)
        _отказ("a spline cannot be drawn in a sketch here; use polyline(...) with more "
               "points, or threePointArc")

    @typhon_visible("Close the outline back to its start, as CadQuery's close.")
    def close(self) -> "Workplane":
        self.milieu.organism.stress(1)
        ц = self._цепь
        if ц is None or not ц["items"]:
            _отказ("there is no outline to close: start with moveTo, lineTo or polyline")
        items = list(ц["items"])
        if math.dist(ц["cur"], ц["start"]) > 1e-9:
            items.append(("seg", ц["cur"], ц["start"]))
        return self._новый(цепь=None, эскиз=self._эскиз + [items])

    def _зеркало(self, ось):
        ц = self._цепь
        if ц is None or not ц["items"]:
            _отказ("mirror%s needs an open outline drawn first" % ось.upper())

        def отр(p):
            return (-p[0], p[1]) if ось == "y" else (p[0], -p[1])
        вперёд = list(ц["items"])
        назад = []
        for s in reversed(вперёд):
            if s[0] == "seg":
                назад.append(("seg", отр(s[2]), отр(s[1])))
            else:
                назад.append(("arc3", отр(s[3]), отр(s[2]), отр(s[1])))
        items = вперёд
        if math.dist(ц["cur"], отр(ц["cur"])) > 1e-9:
            items.append(("seg", ц["cur"], отр(ц["cur"])))
        items += назад
        if math.dist(отр(ц["start"]), ц["start"]) > 1e-9:
            items.append(("seg", отр(ц["start"]), ц["start"]))
        return self._новый(цепь=None, эскиз=self._эскиз + [items])

    @typhon_visible("Mirror the open outline about the Y axis and close it, as CadQuery's "
                    "mirrorY.")
    def mirrorY(self) -> "Workplane":
        self.milieu.organism.stress(1)
        return self._зеркало("y")

    @typhon_visible("Mirror the open outline about the X axis and close it, as CadQuery's "
                    "mirrorX.")
    def mirrorX(self) -> "Workplane":
        self.milieu.organism.stress(1)
        return self._зеркало("x")

    # ── точки ──

    @typhon_visible("Put points (x, y) on the stack: the next rect, circle or hole is made "
                    "at each, as CadQuery's pushPoints.")
    def pushPoints(self, pntList: list) -> "Workplane":
        self.milieu.organism.stress(1)
        return self._с_точками(_точки_cq(pntList, "pntList"))

    @typhon_visible("Grid of xCount × yCount points spaced xSpacing, ySpacing (centred), as "
                    "CadQuery's rarray.")
    def rarray(self, xSpacing: float, ySpacing: float, xCount: int, yCount: int,
               center: object = True) -> "Workplane":
        self.milieu.organism.stress(1)
        sx, sy = _число(xSpacing, "xSpacing"), _число(ySpacing, "ySpacing")
        nx, ny = _целое(xCount, "xCount"), _целое(yCount, "yCount")
        if nx < 1 or ny < 1 or (nx * ny).bit_length() > БИТ_СЧЁТА:
            _отказ("rarray counts must be 1 or more")
        cx, cy = (center, center) if isinstance(center, bool) else tuple(center)[:2]
        x0 = -(nx - 1) * sx / 2 if cx else 0.0
        y0 = -(ny - 1) * sy / 2 if cy else 0.0
        точки = []
        for (px, py) in self._точки_плоскости():
            for i in range(nx):
                for j in range(ny):
                    точки.append((px + x0 + i * sx, py + y0 + j * sy))
        return self._с_точками(точки)

    @typhon_visible(
        "count points on a circle of the given radius, from startAngle over angle degrees, "
        "as CadQuery's polarArray(radius, startAngle, angle, count).")
    def polarArray(self, radius: float, startAngle: float, angle: float, count: int,
                   fill: bool = True, rotate: bool = True) -> "Workplane":
        self.milieu.organism.stress(1)
        r = _число(radius, "radius")
        a0, a = _число(startAngle, "startAngle"), _число(angle, "angle")
        n = count
        if isinstance(n, float) and n.is_integer():
            n = int(n)
        мир = self._мир()
        if isinstance(n, int) and n in (360, 180, 90) and abs(a) < 1e-12 and \
                float(a0).is_integer() and 1 <= a0 <= 256:
            # частая перестановка (замер gemma): polarArray(radius, count, 0, 360)
            n, a0, a = int(a0), 0.0, float(count)
            мир.журнал.append("polarArray: the arguments looked swapped; used radius=%g, "
                              "startAngle=0, angle=%g, count=%d" % (r, a, n))
        n = _целое(n, "count")
        if n < 1 or n.bit_length() > БИТ_СЧЁТА:
            _отказ("count must be 1 or more")
        if fill:
            шаг = a / n if abs(math.remainder(a, 360.0)) < 1e-9 else (a / (n - 1) if n > 1 else 0)
        else:
            шаг = a
        точки = []
        for (px, py) in self._точки_плоскости():
            for i in range(n):
                t = math.radians(a0 + шаг * i)
                точки.append((px + r * math.cos(t), py + r * math.sin(t)))
        return self._с_точками(точки)

    @typhon_visible("Move the origin of the workplane by (x, y) in its own axes, as "
                    "CadQuery's center.")
    def center(self, x: float, y: float) -> "Workplane":
        self.milieu.organism.stress(1)
        пл = self._пл
        o = пл.в_мир(_число(x, "x"), _число(y, "y"))
        return self._новый(пл=_ПлCQ(o, пл.x, пл.n), точки=None)

    # ── выбор ──

    def _имена_граней(self):
        """Короткое имя грани (с картинки, из отчёта) → теги её поверхности. Имя ищется во
        всей сцене: у ветки свои имена, а модель видела имена исходного узла — теги у них
        общие, и запрос по тегу работает на любой копии."""
        мир = self._мир()

        def теги(имя):
            if not (1 <= len(имя) <= 4 and all(c in _ЗНАКИ_ИМЕНИ for c in имя)):
                return None
            где = мир.сцена.names.lookup(имя)
            if где is None:
                return []
            узел = _найти_узел_по_id(мир, где[0])
            if узел is None:
                return []
            with мир.сцена.edit():
                поверх = мир.сцена.names.surfaces(узел, мир.сцена.surfaces.angle_for(узел),
                                                  мир.сцена.h)
            for s in поверх:
                if s["name"] == имя or имя in [f for f in s["faces"] if f]:
                    return list(s["tags"]) or []
            return []
        return теги

    @typhon_visible(
        "Select faces of the solid (or of the selection) by a CadQuery selector — '>Z' top, "
        "'<Z' bottom, '|Z' with normal along Z, '#Z' across Z, '%CYLINDER', '>Z[1]', "
        "'>Z or <X' — or by a face name from the picture/report ('7') or a feature tag "
        "('hole.wall'). No selector — all faces.")
    def faces(self, selector: object = None, tag: str = None) -> "Workplane":
        self.milieu.organism.stress(1)
        ядро = self._ядро()
        все = _грани_тела(ядро)
        if selector is None:
            return self._новый(выбор=_Выбор("faces", все, None), точки=None)
        if getattr(selector, "_точка", None) is not None:
            f = min(все, key=lambda f: _длина(_разн(_v3(_центр_грани(f)), selector._точка)))
            return self._новый(выбор=_Выбор("faces", [f], _запрос_одного("faces", f)),
                               точки=None)
        if hasattr(selector, "_селектор"):
            selector = selector._селектор
        _строка(selector, "selector")
        в = _Селектор("faces", ядро, все, self._имена_граней()).вычислить(selector)
        if not в.элементы:
            _отказ("the selector %r found no faces; CadQuery parts here have Z up: the top "
                   "is '>Z'" % selector)
        return self._новый(выбор=в, точки=None)

    @typhon_visible(
        "Select edges — of the selected faces, or of the solid — by a selector: '|Z' "
        "parallel to Z, '>Z' highest, '#Z' across, '%CIRCLE', '%LINE'; or the edge between "
        "two named faces: edges(('7', '8')).")
    def edges(self, selector: object = None, tag: str = None) -> "Workplane":
        self.milieu.organism.stress(1)
        ядро = self._ядро()
        на_гранях = self._выбор if (self._выбор is not None and self._выбор.что == "faces") \
            else None
        if на_гранях is not None:
            ид = {id(f) for f in на_гранях.элементы}
            все = [e for e in _рёбра_тела(ядро) if any(
                id(ce.loop.face) in ид for ce in getattr(e, "coedges", ()) if ce.loop)]
            база = на_гранях.запрос
        else:
            все = _рёбра_тела(ядро)
            база = None
        if isinstance(selector, (list, tuple)):
            if len(selector) != 2:
                _отказ("an edge by names is a pair of face names, such as ('7', '8')")
            гр = []
            for имя in selector:
                в = _Селектор("faces", ядро, _грани_тела(ядро),
                              self._имена_граней()).вычислить(_строка(имя, "face name"))
                гр.append(в)
            ид_а = {id(f) for f in гр[0].элементы}
            ид_б = {id(f) for f in гр[1].элементы}
            общие = [e for e in все if {id(ce.loop.face) for ce in e.coedges if ce.loop} &
                     ид_а and {id(ce.loop.face) for ce in e.coedges if ce.loop} & ид_б]
            if not общие:
                _отказ("faces %r and %r share no edge" % tuple(selector))
            q = None
            if гр[0].запрос is not None and гр[1].запрос is not None:
                q = _m.edges(on_face=гр[0].запрос) & _m.edges(on_face=гр[1].запрос)
            return self._новый(выбор=_Выбор("edges", общие, q), точки=None)
        if selector is None:
            q = _m.edges(on_face=база) if база is not None else None
            return self._новый(выбор=_Выбор("edges", все, q), точки=None)
        if getattr(selector, "_точка", None) is not None:
            e = min(все, key=lambda e: _длина(_разн(_точка_ребра(e), selector._точка)))
            return self._новый(выбор=_Выбор("edges", [e], _запрос_одного("edges", e)),
                               точки=None)
        if hasattr(selector, "_селектор"):
            selector = selector._селектор
        в = _Селектор("edges", ядро, все).вычислить(_строка(selector, "selector"))
        if в.запрос is not None and база is not None:
            в = _Выбор("edges", в.элементы, в.запрос & _m.edges(on_face=база))
        if not в.элементы:
            _отказ("the selector %r found no edges; parts here have Z up" % selector)
        return self._новый(выбор=в, точки=None)

    @typhon_visible(
        "Select vertices: corners of a construction rect (rect(..., forConstruction=True)"
        ".vertices() — then hole() drills at each), or corners of the selected faces / the "
        "solid, by '>Z', '<X'...")
    def vertices(self, selector: str = None, tag: str = None) -> "Workplane":
        self.milieu.organism.stress(1)
        if self._построение:
            return self._новый(точки=list(self._построение), построение=[])
        ядро = self._ядро()
        грани = self._выбор.элементы if (self._выбор is not None and
                                         self._выбор.что == "faces") else _грани_тела(ядро)
        точки = _вершины_граней(грани)
        if selector is not None:
            в = _Селектор("vertices", ядро, точки).вычислить(_строка(selector, "selector"))
            точки = в.элементы
        if not точки:
            _отказ("no vertices were selected")
        return self._новый(выбор=_Выбор("vertices", точки, None),
                           точки=[self._пл.в_плоскость(p) for p in точки])

    @typhon_visible("Select the solid itself, as CadQuery's solids.")
    def solids(self, selector: str = None) -> "Workplane":
        self.milieu.organism.stress(1)
        return self._новый(выбор=None, целое=True)

    @typhon_visible("Keep the first selected item, as CadQuery's first.")
    def first(self) -> "Workplane":
        self.milieu.organism.stress(1)
        return self.item(0)

    @typhon_visible("Keep the last selected item, as CadQuery's last.")
    def last(self) -> "Workplane":
        self.milieu.organism.stress(1)
        return self.item(-1)

    @typhon_visible("Keep the i-th selected item, as CadQuery's item.")
    def item(self, i: int) -> "Workplane":
        self.milieu.organism.stress(1)
        в = self._выбор
        if в is None or not в.элементы:
            _отказ("nothing is selected")
        k = _целое(i, "i")
        if k >= len(в.элементы) or k < -len(в.элементы):
            _отказ("only %d items are selected" % len(в.элементы))
        x = в.элементы[k]
        q = _запрос_одного(в.что, x) if в.что in ("faces", "edges") else None
        return self._новый(выбор=_Выбор(в.что, [x], q))

    @typhon_visible("Go back n steps in the chain, as CadQuery's end.")
    def end(self, n: int = 1) -> "Workplane":
        self.milieu.organism.stress(1)
        w = self
        for _ in range(_целое(n, "n")):
            if w._родитель is None:
                _отказ("end() went past the start of the chain")
            w = w._родитель
        return w

    @typhon_visible("Name this point of the chain to come back with workplaneFromTagged, as "
                    "CadQuery's tag.")
    def tag(self, name: str) -> "Workplane":
        self.milieu.organism.stress(1)
        w = self._новый()
        w._метки[_строка(name, "name")] = w
        return w

    @typhon_visible("Back to the workplane of a tagged point, as CadQuery's "
                    "workplaneFromTagged.")
    def workplaneFromTagged(self, name: str) -> "Workplane":
        self.milieu.organism.stress(1)
        метки = self._метки or {}
        if name not in метки:
            _отказ("no tag %r; tags: %s" % (name, ", ".join(метки) or "none"))
        м = метки[name]
        return self._новый(пл=м._пл, грань=м._грань, выбор=None, точки=None)

    # ── рабочая плоскость ──

    @typhon_visible(
        "A new workplane: on the selected face (its normal out of the part, origin projected "
        "from the current origin; centerOption='CenterOfMass' or 'CenterOfBoundBox' to "
        "centre it), or parallel to the current one moved by offset along its normal. "
        "invert=True flips the normal.")
    def workplane(self, offset: float = 0.0, invert: bool = False,
                  centerOption: str = "ProjectedOrigin", origin: tuple = None) -> "Workplane":
        self.milieu.organism.stress(1)
        d = _число(offset, "offset")
        в = self._выбор
        if в is not None and в.что == "faces":
            плоские = [(f, _нормаль_грани(f)) for f in в.элементы]
            if any(n is None for _, n in плоские):
                _отказ("workplane() needs flat faces; the selection has a curved face — "
                       "select a flat one, such as .faces('>Z')")
            n0 = _v3(плоские[0][1])
            c0 = _v3(_центр_грани(плоские[0][0]))
            for f, n in плоские[1:]:
                if _скал(_v3(n), n0) < 0.9999 or abs(_скал(_разн(_v3(_центр_грани(f)), c0),
                                                       n0)) > 1e-6:
                    _отказ("the selected faces are not in one plane; workplane() needs one "
                           "face or coplanar faces — narrow the selector, such as "
                           "'>Z[0]' or a face name")
            if centerOption == "ProjectedOrigin":
                o = origin if origin is not None else self._пл.o
                o = _v3(o) if not isinstance(o, tuple) else tuple(_число(c, "origin") for c in o)
                o = _разн(o, tuple(c * _скал(_разн(o, c0), n0) for c in n0))
            elif centerOption == "CenterOfMass":
                o = c0
            elif centerOption == "CenterOfBoundBox":
                вер = _вершины_граней([f for f, _ in плоские])
                o = tuple((min(p[i] for p in вер) + max(p[i] for p in вер)) / 2
                          for i in range(3))
            else:
                _отказ("centerOption is 'ProjectedOrigin', 'CenterOfMass' or "
                       "'CenterOfBoundBox'")
            n = n0 if not invert else (-n0[0], -n0[1], -n0[2])
            пл = _ПлCQ(o, _xdir_cq(n), n).сдвиг(d)
            if len(плоские) == 1:
                q = в.запрос if (в.запрос is not None and len(в.элементы) == 1) else \
                    _запрос_одного("faces", плоские[0][0])
                грань = (q, d) if not invert else None
            else:
                грань = None
            return self._новый(пл=пл, грань=грань, выбор=None, точки=None)
        if в is not None and в.что == "vertices" and в.элементы:
            p = в.элементы[0]
            пл = _ПлCQ(p, self._пл.x, self._пл.n)
            if invert:
                пл = _ПлCQ(p, self._пл.x, tuple(-c for c in self._пл.n))
            return self._новый(пл=пл.сдвиг(d), грань=None, выбор=None, точки=None)
        пл = self._пл
        if invert:
            пл = _ПлCQ(пл.o, пл.x, tuple(-c for c in пл.n))
        if origin is not None:
            пл = _ПлCQ(_вектор(origin, "origin"), пл.x, пл.n)
        грань = None
        if self._грань is not None and not invert:
            грань = (self._грань[0], self._грань[1] + d)
        return self._новый(пл=пл.сдвиг(d), грань=грань, выбор=None, точки=None)

    @typhon_visible("A workplane turned by rotate=(x, y, z) degrees about its own axes and "
                    "moved by offset=(x, y, z) in its own axes, as CadQuery's transformed.")
    def transformed(self, rotate: tuple = (0, 0, 0), offset: tuple = (0, 0, 0)) -> "Workplane":
        self.milieu.organism.stress(1)
        пл = self._пл
        rx, ry, rz = (math.radians(a) for a in _вектор(rotate, "rotate"))
        ox, oy, oz = _вектор(offset, "offset")
        o = _сумма(_сумма(_сумма(пл.o, пл.x, ox), пл.y, oy), пл.n, oz)
        x, y, n = пл.x, пл.y, пл.n
        for ось_имя, угол in (("x", rx), ("y", ry), ("z", rz)):
            if abs(угол) < 1e-15:
                continue
            ось = {"x": x, "y": y, "z": n}[ось_имя]
            M = _вращение(ось, угол)
            x, y, n = _на_матрицу(M, x), _на_матрицу(M, y), _на_матрицу(M, n)
        return self._новый(пл=_ПлCQ(o, x, n), грань=None, точки=None)

    # ═══════ тела и операции ═══════

    # ── твёрдые примитивы ──

    @typhon_visible(
        "Box length × width × height on each point, centred (centered=False or a tuple of "
        "three: from the point), joined to the part (combine=False: a separate part), as "
        "CadQuery's box.")
    def box(self, length: float, width: float, height: float, centered: object = True,
            combine: object = True, clean: bool = True) -> "Workplane":
        self.milieu.organism.stress(1)
        L, W, H = _число(length, "length"), _число(width, "width"), _число(height, "height")
        if L <= 0 or W <= 0 or H <= 0:
            _отказ("box sizes must be positive")
        cx, cy, cz = ((centered,) * 3 if isinstance(centered, bool) else tuple(centered)[:3])
        контуры = []
        for (x, y) in self._точки_плоскости():
            x0 = x - L / 2 if cx else x
            y0 = y - W / 2 if cy else y
            a, b, c, d = (x0, y0), (x0 + L, y0), (x0 + L, y0 + W), (x0, y0 + W)
            контуры.append([("seg", a, b), ("seg", b, c), ("seg", c, d), ("seg", d, a)])
        сдвиг = -H / 2 if cz else 0.0
        return self._твёрдое(контуры, H, combine, "box", сдвиг)

    def _твёрдое(self, контуры, глубина, combine, имя, сдвиг=0.0, направление=1,
                 насквозь=False):
        if combine is False and self._т is not None and self._т.тело is not None:
            w = self._новый(т=None, версия=0)
        else:
            w = self
        на_грани = w._грань is not None and abs(w._грань[1] + сдвиг) < 1e-12
        режим_вырез = combine in ("cut", "s", "subtract")
        if режим_вырез and not на_грани:
            return w._вырез_резцом(контуры, глубина, имя, сдвиг, направление, насквозь)

        def работа(т):
            режим = _режим(т, combine)
            # ⚠ У либы призма CUT идёт в −direction (карман — внутрь от грани), у ADD и
            # NEW — в +direction. CadQuery же даёт знак как есть: cutBlind(-4) — в материал,
            # то есть против нормали грани. Значит, для CUT знак переворачиваем.
            знак = -направление if режим == _m.MODE_CUT else направление
            фичи = _выдавить(w, т, контуры, глубина, режим, т.имя_фичи(имя), сдвиг,
                             знак, насквозь)
            w._добавить(т, фичи)
        return w._изменить(работа)

    def _вырез_резцом(self, контуры, глубина, имя, сдвиг, направление, насквозь):
        """Вырез от свободной плоскости использует призму заданной глубины."""
        т0 = self._свежее_тело()
        if т0 is None or (т0.тело is None and not т0.poly):
            _отказ("there is no solid to cut")
        if глубина is None or насквозь:
            lo, hi = self._габарит()
            глубина = 2.0 * _длина(_разн(hi, lo)) + 1.0
        резец = _ТелоCQ()
        источник = self._новый(пл=self._пл.сдвиг(сдвиг), грань=None)
        фичи = _выдавить(источник, резец, контуры, глубина, _m.MODE_NEW,
                         "cutter", 0.0, направление)
        резец.тело = _m.CADBody(stack=фичи)
        if т0.poly:
            return self._слить(резец, "difference")

        def работа(т):
            self._добавить(т, [_m.Boolean(резец.тело, op="difference", name=т.имя_фичи(имя))])
        return self._изменить(работа)

    @typhon_visible(
        "Cylinder of height and radius on each point, along the workplane normal, centred "
        "(centered=False: from the point), as CadQuery's cylinder.")
    def cylinder(self, height: float, radius: float, direct: tuple = (0, 0, 1),
                 angle: float = 360, centered: object = True, combine: object = True,
                 clean: bool = True) -> "Workplane":
        self.milieu.organism.stress(1)
        H, R = _число(height, "height"), _число(radius, "radius")
        if H <= 0 or R <= 0:
            _отказ("height and radius must be positive")
        d = _вектор(direct, "direct")
        if abs(d[0]) > 1e-9 or abs(d[1]) > 1e-9 or d[2] <= 0:
            _отказ("cylinder runs along the workplane normal here; turn the workplane "
                   "(transformed(rotate=...)) for another direction")
        if abs(_число(angle, "angle") - 360) > 1e-9:
            _отказ("only a full cylinder (angle=360) can be made this way; cut a sector "
                   "with a box")
        cz = centered if isinstance(centered, bool) else tuple(centered)[2]
        контуры = [[("circle", p, R)] for p in self._точки_плоскости()]
        return self._твёрдое(контуры, H, combine, "cylinder", -H / 2 if cz else 0.0)

    @typhon_visible(
        "Cone of height from radius1 at the base to radius2 at the top (0 — a point), along "
        "the workplane normal, on each point. Not in CadQuery's Workplane, but models "
        "write it; here it is an exact solid.")
    def cone(self, height: float, radius1: float, radius2: float = 0.0,
             centered: bool = False, combine: object = True) -> "Workplane":
        self.milieu.organism.stress(1)
        H = _число(height, "height")
        r1, r2 = _число(radius1, "radius1"), _число(radius2, "radius2")
        if H <= 0 or r1 < 0 or r2 < 0 or (r1 == 0 and r2 == 0):
            _отказ("cone: height positive, radii not negative, not both zero")
        if combine is False and self._т is not None and self._т.тело is not None:
            w = self._новый(т=None, версия=0)
        else:
            w = self
        z0 = -H / 2 if centered else 0.0

        def работа(т):
            фичи = []
            for (x, y) in w._точки_плоскости():
                o = w._пл.в_мир(x, y)
                пл = _ПлCQ(o, w._пл.x, _вект(w._пл.x, w._пл.n))      # локальная y — ось конуса
                имя = т.имя_фичи("cone")
                профиль = [(0, z0)]
                if r1 > 0:
                    профиль.append((r1, z0))
                if r2 > 0:
                    профиль.append((r2, z0 + H))
                профиль.append((0, z0 + H))
                отрезки = [_m.Seg2(профиль[i], профиль[(i + 1) % len(профиль)])
                           for i in range(len(профиль))]
                фичи.append(_m.PlaneFeature(имя + ".plane", three_points=пл.три_точки()))
                фичи.append(_m.SketchFeature(имя + ".sketch", plane=имя + ".plane",
                                             entities=отрезки))
                фичи.append(_m.Revolve(axis=((0, 0), (0, 1)), angle=360.0,
                                       mode=_режим(т, combine) if len(фичи) == 2 else _m.MODE_ADD,
                                       name=имя))
            w._добавить(т, фичи)
        return w._изменить(работа)

    @typhon_visible(
        "Sphere of the given radius on each point, as CadQuery's sphere. It is a smooth "
        "mesh part: CAD operations (holes, chamfers) go on the CAD part before it.")
    def sphere(self, radius: float, direct: tuple = (0, 0, 1), angle1: float = -90,
               angle2: float = 90, angle3: float = 360, centered: object = True,
               combine: object = True, clean: bool = True) -> "Workplane":
        self.milieu.organism.stress(1)
        r = _число(radius, "radius")
        if r <= 0:
            _отказ("radius must be positive")
        if abs(_число(angle3, "angle3") - 360) > 1e-9 or angle1 != -90 or angle2 != 90:
            _отказ("only a whole sphere can be made here")
        cz = centered if isinstance(centered, bool) else tuple(centered)[2]

        def начинка():
            return _m.Sphere(radius=r, rings=24, segments=48)
        return self._поли_тело(начинка, "sphere", combine, (0.0 if cz else r))

    @typhon_visible(
        "Torus of ring radius and tube radius around the workplane normal on each point. "
        "Not in CadQuery's Workplane, but models write it; it is a smooth mesh part.")
    def torus(self, radius1: float, radius2: float, combine: object = True) -> "Workplane":
        self.milieu.organism.stress(1)
        R, r = _число(radius1, "radius1"), _число(radius2, "radius2")
        if R <= 0 or r <= 0:
            _отказ("radii must be positive")

        def начинка():
            return _m.Torus(radius=R, tube_radius=r, segments=48, sides=24)
        return self._поли_тело(начинка, "torus", combine, 0.0)

    def _поли_тело(self, сделать, имя, combine, подъём):
        мир = self._мир()
        мир.единицы_от("cq")
        тела = []
        точки = self._точки_плоскости()

        def создать():
            for p in точки:
                т = _ТелоCQ()
                т.poly = True
                т.узел = мир.сцена.add(сделать(), parent=мир.контейнер, name=мир.имя(имя))
                пл = self._пл.сдвиг(подъём)
                _поза_из_плоскости(мир, т.узел, пл, p, True)
                тела.append(т)
        _делать(self.milieu, создать)
        нов = self._новый(т=тела[0], версия=0, целое=True, эскиз=[], точки=None, выбор=None)
        for т in тела[1:]:
            нов = нов._слить(т, "union")
        if combine is not False and self._т is not None and \
                (self._т.тело is not None or self._т.poly):
            return self._слить_указатель(нов, "union")
        return нов

    # ── выдавливание ──

    @typhon_visible(
        "Extrude the pending closed outlines by until along the workplane normal (negative "
        "— the other way), joined to the part; both=True — symmetric both ways. As "
        "CadQuery's extrude.")
    def extrude(self, until: object, combine: object = True, clean: bool = True,
                both: bool = False, taper: float = None) -> "Workplane":
        self.milieu.organism.stress(1)
        if isinstance(until, str):
            _отказ("extrude up to 'next' or 'last' face is not available here; give a "
                   "distance")
        d = _число(until, "until")
        if taper:
            _отказ("a tapered extrude is not available here; use a loft-like cone or "
                   "chamfer the edges after")
        if d == 0:
            _отказ("extrude distance must not be zero")
        контуры = self._ожидающие("extrude")
        if both:
            return self._твёрдое(контуры, 2 * abs(d), combine, "extrude", -abs(d))
        return self._твёрдое(контуры, abs(d), combine, "extrude", 0.0, 1 if d > 0 else -1)

    @typhon_visible(
        "Cut the pending outlines into the part to depth until (negative — into the "
        "material, the usual case), as CadQuery's cutBlind.")
    def cutBlind(self, until: object, clean: bool = True, both: bool = False,
                 taper: float = None) -> "Workplane":
        self.milieu.organism.stress(1)
        if isinstance(until, str):
            _отказ("cut up to 'next' or 'last' face is not available here; give a depth")
        d = _число(until, "until")
        if d == 0:
            _отказ("cut depth must not be zero")
        контуры = self._ожидающие("cutBlind")
        if both:
            return self._твёрдое(контуры, 2 * abs(d), "cut", "cut", -abs(d))
        return self._твёрдое(контуры, abs(d), "cut", "cut", 0.0, 1 if d > 0 else -1)

    @typhon_visible("Cut the pending outlines through the whole part, as CadQuery's "
                    "cutThruAll.")
    def cutThruAll(self, clean: bool = True, taper: float = 0) -> "Workplane":
        self.milieu.organism.stress(1)
        контуры = self._ожидающие("cutThruAll")
        return self._твёрдое(контуры, None, "cut", "cut", 0.0, -1, True)

    @typhon_visible(
        "Revolve the pending outlines by angleDegrees about the axis from axisStart to "
        "axisEnd (workplane coordinates; default — the workplane's Y axis), as CadQuery's "
        "revolve. Use a new part or combine=False. Straight meridians are exact. "
        "For arcs or circles, pass a positive arcTolerance in workplane units to allow chords.")
    def revolve(self, angleDegrees: float = 360.0, axisStart: tuple = None,
                axisEnd: tuple = None, combine: object = True, clean: bool = True,
                arcTolerance: float = None) -> "Workplane":
        self.milieu.organism.stress(1)
        угол = _число(angleDegrees, "angleDegrees")
        if not 0 < угол <= 360:
            _отказ("angleDegrees is from 0 to 360")
        a = _точки_cq([axisStart if axisStart is not None else (0, 0)], "axisStart")[0]
        b = _точки_cq([axisEnd if axisEnd is not None else (0, 1)], "axisEnd")[0]
        контуры = self._ожидающие("revolve")
        допуск = _число(arcTolerance, "arcTolerance") if arcTolerance is not None else None
        if допуск is not None and допуск <= 0:
            _отказ("arcTolerance must be positive")
        if допуск is None:
            for контур in контуры:
                self.milieu.organism.stress(1 + len(контур) // 16)
                if any(сущность[0] != "seg" for сущность in контур):
                    _отказ("ARCS_REFUSED: curved meridian. Use revolve(arcTolerance=...) with "
                           "a positive chord tolerance in workplane units or use straight segments.")
        if combine is False and self._т is not None and self._т.тело is not None:
            w = self._новый(т=None, версия=0)
        else:
            w = self

        def работа(т):
            имя = т.имя_фичи("revolve")
            фичи, перевод = w._эскиз_фичи(т, имя, контуры)
            фичи.append(_m.Revolve(axis=(перевод(*a), перевод(*b)), angle=угол,
                                   mode=_режим(т, combine), name=имя,
                                   arcs="refuse" if допуск is None else "approximate",
                                   arc_tol=0.05 if допуск is None else допуск))
            w._добавить(т, фичи)
        return w._изменить(работа)

    # ── отверстия ──

    def _отверстия(self, d, depth, имя, **кв):
        мир = self._мир()
        _ = мир
        if depth is not None:
            глубина = _число(depth, "depth")
            if глубина <= 0:
                _отказ("depth must be positive")
        else:
            глубина = None
        точки = self._точки_плоскости()
        if self._грань is not None and abs(self._грань[1]) < 1e-12:
            запрос = self._грань[0]

            def работа(т):
                ядро = _ядро(т.тело)
                f = запрос.one(ядро)
                пл_либы = _ПлоскостьЛибы.from_face("x", f)
                перевод = _перевод_плоскостей(self._пл, пл_либы)
                т_точки = [перевод(*p) for p in точки]
                self._добавить(т, [_m.Hole(face=запрос, points=т_точки, d=d, depth=глубина,
                                           through=глубина is None, name=т.имя_фичи(имя),
                                           **кв)])
            return self._изменить(работа)
        if кв:
            _отказ("cboreHole and cskHole are drilled from a face: select it first, such as "
                   ".faces('>Z').workplane().cboreHole(...)")
        контуры = [[("circle", p, d / 2.0)] for p in точки]
        return self._твёрдое(контуры, глубина, "cut", имя, 0.0, -1, глубина is None)

    @typhon_visible(
        "Drill a hole of the given DIAMETER at each point down from the workplane, through "
        "the part (or to depth), as CadQuery's hole. Usually after .faces('>Z').workplane().")
    def hole(self, diameter: float, depth: float = None, clean: bool = True) -> "Workplane":
        self.milieu.organism.stress(1)
        d = _число(diameter, "diameter")
        if d <= 0:
            _отказ("diameter must be positive")
        return self._отверстия(d, depth, "hole")

    @typhon_visible(
        "Counterbored hole: diameter, counterbore diameter and depth, as CadQuery's "
        "cboreHole.")
    def cboreHole(self, diameter: float, cboreDiameter: float, cboreDepth: float,
                  depth: float = None, clean: bool = True) -> "Workplane":
        self.milieu.organism.stress(1)
        d, cd, cdep = (_число(diameter, "diameter"), _число(cboreDiameter, "cboreDiameter"),
                       _число(cboreDepth, "cboreDepth"))
        if not (0 < d < cd) or cdep <= 0:
            _отказ("cboreDiameter must be larger than diameter, depths positive")
        return self._отверстия(d, depth, "cbore_hole", counterbore=(cd, cdep))

    @typhon_visible(
        "Countersunk hole: diameter, countersink diameter and angle (90 degrees), "
        "as CadQuery's cskHole.")
    def cskHole(self, diameter: float, cskDiameter: float, cskAngle: float = 90,
                depth: float = None, clean: bool = True) -> "Workplane":
        self.milieu.organism.stress(1)
        d, cd, a = (_число(diameter, "diameter"), _число(cskDiameter, "cskDiameter"),
                    _число(cskAngle, "cskAngle"))
        if not 0 < d < cd:
            _отказ("cskDiameter must be larger than diameter")
        if abs(a - 90.0) > 1e-6:
            _отказ("cskHole supports a 90 degree countersink")
        return self._отверстия(d, depth, "csk_hole", countersink=(cd, a))

    # ── кромки ──

    @typhon_visible(
        "Chamfer the selected edges (or the edges of the selected faces) by length, as "
        "CadQuery's chamfer.")
    def chamfer(self, length: float, length2: float = None) -> "Workplane":
        self.milieu.organism.stress(1)
        d = _число(length, "length")
        if d <= 0:
            _отказ("length must be positive")
        if length2 is not None and abs(_число(length2, "length2") - d) > 1e-12:
            _отказ("an unequal chamfer is not available here; use one length")
        в = self._выбор
        if в is None:
            _отказ("select edges first, such as .edges('|Z').chamfer(1)")
        if в.что == "faces":
            в = self.edges()._выбор
        if в.что != "edges" or not в.элементы:
            _отказ("select edges first, such as .edges('|Z').chamfer(1)")
        рёбра = list(в.элементы)
        одно = len(рёбра) == 1 and в.запрос is not None

        def работа(т):
            if одно:
                фичи = [_m.Chamfer(в.запрос, d, name=т.имя_фичи("chamfer"))]
            else:
                фичи = [_m.Chamfer(_m.edges(contains=_точка_ребра(e)), d,
                                   name=т.имя_фичи("chamfer")) for e in рёбра]
            self._добавить(т, фичи)
        return self._изменить(работа)

    @typhon_visible(
        "rare::Rounded edges are not available here: chamfer(r) gives the same size bevel.")
    def fillet(self, radius: float) -> "Workplane":
        self.milieu.organism.stress(1)
        _отказ("fillet (rounded edge) is not available here; use chamfer(%s) on the same "
               "edges — the same size, a flat bevel" % radius)

    @typhon_visible("rare::A hollow shell is not available here; cut the inside instead.")
    def shell(self, thickness: float, kind: str = "arc") -> "Workplane":
        self.milieu.organism.stress(1)
        _отказ("shell is not available here; hollow the part with a cut: "
               ".faces('>Z').workplane().rect(L - 2*t, W - 2*t).cutBlind(-(H - t))")

    # ── булеаны ──

    def _указатель(self, other, что):
        if hasattr(other, "_m3d_узел") and isinstance(other, Workplane):
            return other
        _не_тот_тип("%s takes another CadQuery object (a Workplane)" % что)

    def _слить_указатель(self, другой, op, as_mesh=False):
        """Выбор представления предшествует операции. Отказ CAD сохраняет историю."""
        if type(as_mesh) is not bool:
            _не_тот_тип("as_mesh must be True or False")
        т_оп = другой._свежее_тело()
        if т_оп is None or (т_оп.тело is None and not т_оп.poly):
            _отказ("the other object has no solid yet")
        т_сам = self._т
        if т_сам is None or (т_сам.тело is None and not т_сам.poly):
            if op != "union":
                _отказ("there is no solid to %s from" % op)
            return другой
        мир = self._мир()
        if т_сам is т_оп or (т_сам.узел is not None and т_сам.узел is т_оп.узел):
            _отказ("a Boolean needs two independent operands")
        if as_mesh or (т_сам.poly and т_оп.poly):
            return self._слить(т_оп, op)
        if т_сам.poly or т_оп.poly:
            _отказ("mixed CAD and mesh operands: use as_mesh=True only if losing CAD history is acceptable")
        if _в_одной_позе(мир, т_сам, т_оп):
            @contextmanager
            def поглотить(т):
                if т_оп.узел is None or т_оп is т:
                    yield
                    return
                with мир.сцена._process(), ExitStack() as подготовка:
                    узлы, = _подготовить_операнды(мир, подготовка, [т_оп.узел], т.узел)
                    yield
                    мир.сцена._remove_prepared_nodes(узлы)
                    т_оп.узел = None
            копия = _копия(self.milieu, т_оп.тело)

            def булеан(т):
                with поглотить(т):
                    self._добавить(т, [_m.Boolean(копия, op=op, name=т.имя_фичи(op))])
            return self._изменить(булеан)
        _отказ("%s: CAD bodies are in different poses. Use a common pose or explicitly "
               "request as_mesh=True to discard CAD history" % op)

    def _булеан(self, значение, op, as_mesh):
        """Один операнд и группа из одного элемента проходят одним путём."""
        if type(as_mesh) is not bool:
            _не_тот_тип("as_mesh must be True or False")
        значения = значение if isinstance(значение, (list, tuple)) else (значение,)
        if not значения:
            _отказ("a Boolean needs at least one tool")
        метод = {"difference": "cut", "intersection": "intersect", "union": "union"}[op]
        if len(значения) == 1:
            return self._слить_указатель(self._указатель(значения[0], метод), op, as_mesh)
        мир = self._мир()
        основа = self._т
        if основа is None or основа.узел is None:
            _отказ("a group needs an existing base solid")
        резцы = [self._указатель(x, метод)._свежее_тело() for x in значения]
        if any(т is None or т.узел is None for т in резцы):
            _отказ("each Boolean tool must have its own solid")
        if len({т.узел for т in [основа, *резцы]}) != len(резцы) + 1:
            _отказ("a Boolean group needs distinct operands")
        сетка = as_mesh or all(т.poly for т in [основа, *резцы])
        if not сетка and any(т.poly or not _в_одной_позе(мир, основа, т) for т in [основа, *резцы]):
            _отказ("use CAD solids in one pose or explicitly set as_mesh=True to discard CAD history")

        def работа(т):
            with мир.сцена._process() as h, ExitStack() as подготовка:
                снятие = _подготовить_операнды(мир, подготовка, [x.узел for x in резцы], т.узел)
                if сетка:
                    узлы = [т.узел] + [x.узел for x in резцы]
                    итог = _результат_мешей(узлы, op, h, relative_to=т.узел)
                    h.stress()
                    _заменить_меш(мир.сцена, т.узел, итог)
                    т.poly, т.тело = True, None
                    мир.важное["type"] = op + " → PolyMesh. No CAD history."
                    мир.журнал.append(op + " → PolyMesh. Solid checks passed. No CAD history. SAT export can only use planar facets.")
                else:
                    self._добавить(т, [_m.Boolean(_копия(self.milieu, x.тело), op=op,
                                                   name=т.имя_фичи(op)) for x in резцы])
                for x, узлы in zip(резцы, снятие):
                    мир.сцена._remove_prepared_nodes(узлы)
                    x.узел = None
        return self._изменить(работа)

    def _слить(self, т_оп, op):
        """Точный полигональный булеан сцены."""
        мир = self._мир()

        def работа(т):
            if т.узел is None:
                _отказ("there is no solid to combine")
            другой = т_оп.узел
            временный = другой is None
            if временный:
                if т_оп.poly:
                    _отказ("the other part is not in the scene any more")
                другой = мир.сцена.add_body(_копия(self.milieu, т_оп.тело),
                                            parent=мир.контейнер, name=мир.имя("operand"))
            try:
                входы = type(т.узел.payload).__name__, type(другой.payload).__name__
                мир.сцена.boolean(т.узел, другой, op, as_mesh=True)
            except BaseException:
                if временный:
                    мир.сцена.remove_node(другой)
                raise
            т_оп.узел = None
            т.poly = True
            т.тело = None
            мир.важное["type"] = op + " → PolyMesh. No CAD history."
            мир.журнал.append("%s: %s + %s → PolyMesh. Solid checks passed. "
                              "No CAD history. SAT export can only use planar facets." % (op, *входы))
        return self._изменить(работа)

    @staticmethod
    def _параметры_булеана(clean, tol, glue=False):
        if not clean or tol is not None or glue:
            _отказ("the built-in CAD Boolean uses its own cleanup and tolerance; "
                   "omit clean=False, glue=True and tol")

    @typhon_visible("Join one Workplane or a list of parts in order. A group commits together. "
                    "as_mesh=True discards CAD history.")
    def union(self, toUnion: object = None, clean: bool = True, glue: bool = False,
              tol: float = None, as_mesh: bool = False) -> "Workplane":
        self.milieu.organism.stress(1)
        self._параметры_булеана(clean, tol, glue)
        if toUnion is None:
            return self
        return self._булеан(toUnion, "union", as_mesh)

    @typhon_visible("Subtract one Workplane or a list of parts in order. A group commits together. "
                    "as_mesh=True discards CAD history.")
    def cut(self, toCut: object, clean: bool = True, tol: float = None, as_mesh: bool = False) -> "Workplane":
        self.milieu.organism.stress(1)
        self._параметры_булеана(clean, tol)
        return self._булеан(toCut, "difference", as_mesh)

    @typhon_visible("Keep the volume common to this part and one Workplane or every part in a list. "
                    "A group commits together. as_mesh=True discards CAD history.")
    def intersect(self, toIntersect: object, clean: bool = True,
                  tol: float = None, as_mesh: bool = False) -> "Workplane":
        self.milieu.organism.stress(1)
        self._параметры_булеана(clean, tol)
        return self._булеан(toIntersect, "intersection", as_mesh)

    # ── движение ──

    def _двинуть(self, д):
        т0 = self._свежее_тело()
        if т0 is None:
            _отказ("there is no solid to move")

        def работа(т):
            if т.poly:
                п = _поза(self._мир(), т.узел)
                нов_loc = д.точка(п.loc)
                поворот = _кватернион_из_осей(д.вектор((1, 0, 0)), д.вектор((0, 1, 0)),
                                              д.вектор((0, 0, 1)))
                п.quat = _умн(поворот, п.поворот_маски())
                п.loc = нов_loc
                п.применить(self._мир().сцена)
                return
            _двинуть_тело(т.тело, д)
        return self._изменить(работа)

    @typhon_visible("Move the part by the vector (x, y, z), as CadQuery's translate.")
    def translate(self, vec: tuple) -> "Workplane":
        self.milieu.organism.stress(1)
        return self._двинуть(_Движение(сдвиг=_вектор(vec, "vec")))

    @typhon_visible(
        "Turn the part by angleDegrees about the axis through axisStartPoint and "
        "axisEndPoint, as CadQuery's rotate.")
    def rotate(self, axisStartPoint: tuple, axisEndPoint: tuple,
               angleDegrees: float) -> "Workplane":
        self.milieu.organism.stress(1)
        a = _вектор(axisStartPoint, "axisStartPoint")
        b = _вектор(axisEndPoint, "axisEndPoint")
        M = _вращение(_норм(_разн(b, a)), math.radians(_число(angleDegrees, "angleDegrees")))
        return self._двинуть(_Движение(M, a))

    @typhon_visible("Turn the part about its centre around the axis direction "
                    "axisEndPoint, as CadQuery's rotateAboutCenter.")
    def rotateAboutCenter(self, axisEndPoint: tuple, angleDegrees: float) -> "Workplane":
        self.milieu.organism.stress(1)
        ло, хи = self._габарит()
        c = tuple((ло[i] + хи[i]) / 2 for i in range(3))
        M = _вращение(_норм(_вектор(axisEndPoint, "axisEndPoint")),
                      math.radians(_число(angleDegrees, "angleDegrees")))
        return self._двинуть(_Движение(M, c))

    @typhon_visible("rare::Mirroring a part is not available here.")
    def mirror(self, mirrorPlane: object = "XY", basePointVector: tuple = (0, 0, 0),
               union: bool = False) -> "Workplane":
        self.milieu.organism.stress(1)
        _отказ("mirror is not available here; draw the mirrored outline instead "
               "(polyline(...).mirrorY() closes a symmetric outline) or build the second "
               "half with negated coordinates")

    def _габарит(self):
        т = self._свежее_тело()
        if т is None or т.узел is None:
            _отказ("there is no solid yet")
        мир = self._мир()
        bb = _делать(self.milieu, lambda: мир.сцена.world_aabb(т.узел), менять=False)
        if bb is None:
            _отказ("the part is empty")
        return bb

    # ── прочее ──

    @typhon_visible(
        "3D text on the workplane, fontsize high and extruded by distance, as a separate "
        "part (combine=False) — as CadQuery's text. Cutting text into a face is not "
        "possible here.")
    def text(self, txt: str, fontsize: float, distance: float, cut: bool = True,
             combine: object = False, clean: bool = True, font: str = "Arial",
             fontPath: str = None, kind: str = "regular", halign: str = "center",
             valign: str = "center") -> "Workplane":
        self.milieu.organism.stress(1)
        _строка(txt, "txt")
        размер, высота = _число(fontsize, "fontsize"), _число(distance, "distance")
        if (cut and combine is not False) or combine in ("cut", "s"):
            _отказ("text cut into a face is not available here; make it a separate raised "
                   "part: text(..., cut=False, combine=False)")
        вариант = {"regular": "r", "bold": "b", "italic": "i"}.get(kind, "r")
        мир = self._мир()
        т = _ТелоCQ()
        т.poly = True
        точка = self._точки_плоскости()[0]

        def создать():
            начинка = _m.Text(text=txt, size=размер, height=abs(высота), font=вариант,
                              family="sans", fonts=мир.сцена.fonts)
            т.узел = мир.сцена.add(начинка, parent=мир.контейнер, name=мир.имя("text"))
            with мир.сцена.edit():
                bb = начинка.bounds_local(мир.сцена.h)
            lo, hi = (bb[:3], bb[3:]) if len(bb) == 6 else bb
            dx = -(lo[0] + hi[0]) / 2 if halign == "center" else (-hi[0] if halign == "right"
                                                                   else -lo[0])
            dy = -(lo[1] + hi[1]) / 2 if valign == "center" else (-hi[1] if valign == "top"
                                                                   else -lo[1])
            _поза_из_плоскости(мир, т.узел, self._пл, (точка[0] + dx, точка[1] + dy), False)
        _делать(self.milieu, создать)
        нов = self._новый(т=т, версия=0, целое=True, эскиз=[], точки=None, выбор=None)
        if combine is True and self._т is not None and (self._т.тело is not None or
                                                         self._т.poly):
            return self._слить_указатель(нов, "union")
        return нов

    @typhon_visible("rare::Loft between outlines is not available here; use revolve or extrude.")
    def loft(self, ruled: bool = False, combine: object = True,
             clean: bool = True) -> "Workplane":
        self.milieu.organism.stress(1)
        _отказ("loft is not available here; for a taper between two sizes use cone(...) or "
               "extrude and chamfer, for round bodies revolve a profile")

    @typhon_visible("rare::Sweep along a path is not available here; use revolve or extrude.")
    def sweep(self, path: object, multisection: bool = False, sweepAlongWires: object = None,
              makeSolid: bool = True, isFrenet: bool = False, combine: object = True,
              clean: bool = True, transition: str = "right", normal: tuple = None,
              auxSpine: object = None) -> "Workplane":
        self.milieu.organism.stress(1)
        _отказ("sweep is not available here; a pipe along a straight line is extrude, a "
               "bent pipe can be built with bpy and a curve's bevel, a ring is revolve")

    @typhon_visible("rare::The wedge primitive is not available here; extrude a polyline instead.")
    def wedge(self, dx: float, dy: float, dz: float, xmin: float, zmin: float, xmax: float,
              zmax: float) -> "Workplane":
        self.milieu.organism.stress(1)
        _отказ("wedge is not available here; draw the side outline with polyline(...)."
               "close() and extrude it")

    @typhon_visible("rare::Splitting a part is not available here; cut it with a box instead.")
    def split(self, keepTop: bool = False, keepBottom: bool = False) -> "Workplane":
        self.milieu.organism.stress(1)
        _отказ("split is not available here; cut the unwanted half away with a big box: "
               ".cut(cq.Workplane('XY').box(...))")

    # ═══════ значения и сведения ═══════

    @typhon_visible("The solid as a shape object (BoundingBox(), exportStl), as CadQuery's "
                    "val().")
    def val(self) -> "Shape":
        self.milieu.organism.stress(1)
        return self._форма()

    @typhon_visible("The solids as a list of shape objects, as CadQuery's vals().")
    def vals(self) -> list:
        self.milieu.organism.stress(1)
        if self._выбор is not None and self._выбор.что == "vertices":
            return [CqVector._из(self.milieu, p) for p in self._выбор.элементы]
        if self._выбор is not None and self._выбор.элементы:
            return [self._форма([x]) for x in self._выбор.элементы]
        return [self._форма()]

    @typhon_visible("The solid as a shape object, as CadQuery's findSolid().")
    def findSolid(self) -> "Shape":
        self.milieu.organism.stress(1)
        return self._форма(тело=True)

    @typhon_visible("Number of selected items (or 1 for the solid), as CadQuery's size().")
    def size(self) -> int:
        self.milieu.organism.stress(1)
        if self._выбор is not None:
            return len(self._выбор.элементы)
        return 1 if (self._т is not None and self._т.узел is not None) else 0

    def _форма(self, элементы=None, тело=False):
        т = self._свежее_тело()
        if т is None or т.узел is None:
            _отказ("there is no solid yet: make one with box(), extrude() or revolve()")
        ф = Shape(self.milieu)
        ф._т = т
        ф._источник = self
        ф._версия = self._версия
        ф._целое = тело or self._целое
        в = self._выбор
        if not тело and в is not None and в.элементы and в.что in ("faces", "edges", "vertices"):
            # выбранные грани, рёбра, вершины — их габарит, а не всего тела (как в CadQuery)
            элементы = в.элементы if элементы is None else элементы
            if в.что == "faces":
                точки = _вершины_граней(элементы)
            elif в.что == "edges":
                точки = []
                for e in элементы:
                    точки += [_v3(e.v_start.point), _v3(e.v_end.point), _точка_ребра(e)]
            else:
                точки = [tuple(p) for p in элементы]
            M = т.узел.world_matrix()
            ф._точки = [tuple(M.transform_point(*p)) for p in точки]
        return ф

    # ═══════ сверх CadQuery: цикл агента и стек ═══════

    @typhon_visible(
        "+::what the last calls did to faces — the same text as "
        "m3d.report().")
    def report(self) -> str:
        self.milieu.organism.stress(1)
        return M3dModule(self.milieu).report()

    @typhon_visible(
        "+::the feature history of this part, bottom to top — step "
        "number, kind, name, parameters and state. Use the number with edit(), disable().")
    def history(self) -> str:
        self.milieu.organism.stress(1)
        т = self._свежее_тело()
        if т is None or т.тело is None:
            return "no features yet" if т is None or not т.poly else "a mesh part: no features"
        отчёт = _делать(self.milieu, lambda: list(т.тело.stack_report()), менять=False)
        строки = []
        for i, (ф, d) in enumerate(zip(т.тело.stack, отчёт)):
            строки.append("%d. %s  %s" % (i, _стек_строка(d), _параметры_фичи(ф)))
        return "\n".join(строки)

    @typhon_visible(
        "+::change a parameter of an earlier step — edit(1, depth=15) or "
        "edit('hole', d=8) — and the part is rebuilt above it, as a modifier stack; "
        "m3d.report() then lists the faces that changed. Parameters: Extrude depth, "
        "Hole d and depth, Chamfer d, Revolve angle, Bend/Twist angle, Taper amount, Bevel "
        "amount.")
    def edit(self, step: object, **params) -> "Workplane":
        self.milieu.organism.stress(1)
        т = self._свежее_тело()
        ф = _фича(т, step)
        имена = {"until": "depth", "diameter": "d", "length": "d", "radius": "d",
                 "angleDegrees": "angle", "width": "amount"}
        правки = {}
        for k, v in params.items():
            k = имена.get(k, k)
            if k not in getattr(ф, "persist", ()) or k in ("name", "face", "edge", "other",
                                                            "sketch", "contours", "mode"):
                _отказ("%s has no parameter %r to edit; it has: %s" % (
                    type(ф).__name__, k, ", ".join(p for p in getattr(ф, "persist", ())
                                                    if p not in ("name", "face", "edge",
                                                                 "other", "sketch",
                                                                 "contours", "mode"))))
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                v = _число(v, k)
            правки[k] = v

        def работа(т2):
            ф2 = _фича(т2, step)
            with self._мир().сцена._process() as h:
                т2.тело.edit_feature(ф2, правки, h=h)
        return self._изменить(работа)

    @typhon_visible("+::switch a step off (kept in the history), as "
                    "hiding a modifier in 3ds Max.")
    def disable(self, step: object) -> "Workplane":
        self.milieu.organism.stress(1)
        return self._вкл(step, False)

    @typhon_visible("+::switch a step back on.")
    def enable(self, step: object) -> "Workplane":
        self.milieu.organism.stress(1)
        return self._вкл(step, True)

    def _вкл(self, step, вкл):
        _фича(self._свежее_тело(), step)

        def работа(т):
            ф = _фича(т, step)
            with self._мир().сцена._process() as h:
                т.тело.edit_feature(ф, {"enabled": вкл}, h=h)
        return self._изменить(работа)

    @typhon_visible(
        "+::put a mesh modifier on top of the part's stack, as in 3ds "
        "Max — kind 'bend' (angle, axis), 'twist' (angle, axis), 'taper' (amount, axis), "
        "'bevel' (amount, angle) or 'auto_smooth' (angle). Degrees; axis 'x', 'y' or 'z'. "
        "CAD steps added after it are skipped — add it last.")
    def modifier(self, kind: str, angle: float = None, axis: str = "z", amount: float = None,
                 direction: float = 0.0) -> "Workplane":
        self.milieu.organism.stress(1)
        мод = _модификатор(kind, angle, axis, amount, direction)

        def работа(т):
            if т.poly:
                мир = self._мир()
                мир.сцена.add_modifier(т.узел, мод)
                return
            self._добавить(т, [мод])
        return self._изменить(работа)

    @typhon_visible("+::the face names of this part, as m3d.faces().")
    def faces_info(self) -> list:
        self.milieu.organism.stress(1)
        return M3dModule(self.milieu).faces(self)


# ═════════════════════════ CadQuery: формы, значения, вход cq ═════════════════════════

@typhon_type
class BoundBox:
    """Габарит CadQuery: xmin…zmax, xlen…zlen, center."""

    TYPHON_QUALNAME = "cadquery.occ_impl.geom.BoundBox"
    TYPHON_DESCRIPTION = ("A CadQuery BoundBox: xmin, xmax, ymin, ymax, zmin, zmax, xlen, ylen, "
                          "zlen, center (a Vector) and DiagonalLength.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._lo = (0.0, 0.0, 0.0)
        self._hi = (0.0, 0.0, 0.0)

    def _к(self, i, hi):
        self.milieu.organism.stress(1)
        return float((self._hi if hi else self._lo)[i])

    @typhon_visible("Smallest x of the box.")
    @property
    def xmin(self) -> float:
        return self._к(0, False)

    @typhon_visible("Largest x of the box.")
    @property
    def xmax(self) -> float:
        return self._к(0, True)

    @typhon_visible("Smallest y of the box.")
    @property
    def ymin(self) -> float:
        return self._к(1, False)

    @typhon_visible("Largest y of the box.")
    @property
    def ymax(self) -> float:
        return self._к(1, True)

    @typhon_visible("Smallest z of the box.")
    @property
    def zmin(self) -> float:
        return self._к(2, False)

    @typhon_visible("Largest z of the box.")
    @property
    def zmax(self) -> float:
        return self._к(2, True)

    @typhon_visible("Size along x of the box.")
    @property
    def xlen(self) -> float:
        self.milieu.organism.stress(1)
        return float(self._hi[0] - self._lo[0])

    @typhon_visible("Size along y of the box.")
    @property
    def ylen(self) -> float:
        self.milieu.organism.stress(1)
        return float(self._hi[1] - self._lo[1])

    @typhon_visible("Size along z of the box.")
    @property
    def zlen(self) -> float:
        self.milieu.organism.stress(1)
        return float(self._hi[2] - self._lo[2])

    @typhon_visible("Centre of the box as a Vector.")
    @property
    def center(self) -> "CqVector":
        self.milieu.organism.stress(1)
        return CqVector._из(self.milieu, tuple((self._lo[i] + self._hi[i]) / 2 for i in range(3)))

    @typhon_visible("Length of the box diagonal.")
    @property
    def DiagonalLength(self) -> float:
        self.milieu.organism.stress(1)
        return _длина(_разн(self._hi, self._lo))


@typhon_type
class Shape:
    """Форма CadQuery (val()): габарит и экспорт."""

    TYPHON_QUALNAME = "cadquery.occ_impl.shapes.Shape"
    TYPHON_RETURNABLE = staticmethod(_снимок_модели)
    TYPHON_DESCRIPTION = (
        "publish_result(shape) sends a current whole solid as M3D. For the solid behind a face, "
        "edge or vertex, call part.findSolid() explicitly. "
        "A CadQuery shape (from .val()): BoundingBox(), Volume(), Area(), measurements() "
        "for both values and their method, Center(), "
        "exportStl(path), isValid().")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._т = None
        self._источник = None
        self._целое = False
        self._версия = 0
        self._точки = None            # выбранные грани/рёбра: их точки в мире масок

    @typhon_visible("The axis-aligned bounding box (xmin…zmax, xlen, ylen, zlen, center).")
    def BoundingBox(self, tolerance: float = None) -> "BoundBox":
        self.milieu.organism.stress(1)
        if self._точки:
            т = self._точки
            lo = tuple(min(p[i] for p in т) for i in range(3))
            hi = tuple(max(p[i] for p in т) for i in range(3))
        else:
            lo, hi = self._источник._габарит()
        б = BoundBox(self.milieu)
        б._lo, б._hi = tuple(lo), tuple(hi)
        return б

    @typhon_visible("Check construction history and closed, consistently oriented solid geometry.")
    def isValid(self) -> bool:
        self.milieu.organism.stress(1)
        if self._т is None or self._т.узел is None:
            return False
        мир = _мир(self.milieu)

        def проверить():
            try:
                return мир.сцена.is_solid(self._т.узел)
            except (_m.UnsupportedError, _m.MalformedError, _m.StackError):
                return False
        return _делать(self.milieu, проверить, менять=False)

    @typhon_visible("Binary STL. Optional tolerance in world units and angularTolerance in radians "
                    "for planar and cylindrical CAD with line and circle trims. Omit both for meshes.")
    def exportStl(self, fileName: str, tolerance: float = None,
                  angularTolerance: float = None, ascii: bool = False) -> bool:
        self.milieu.organism.stress(1)
        мир = _мир(self.milieu)
        путь = _строка(fileName, "fileName")
        if ascii or _расширение(путь) != ".stl":
            _отказ("exportStl writes binary .stl only")
        _экспорт(self.milieu, мир, путь, self._т.узел, tolerance=tolerance, angular_tolerance=angularTolerance)
        return True

    @typhon_visible("rare::STEP export is not available here; use exportStl or .glb.")
    def exportStep(self, fileName: str) -> bool:
        self.milieu.organism.stress(1)
        _отказ(_НЕТ_ФОРМАТА[".step"])

    def _меры(self):
        if self._т is None or self._т.узел is None:
            _отказ("this shape has no solid yet")
        м = _меры_объекта(self.milieu, self._т.узел)
        if м.by_mesh:
            мир = _мир(self.milieu)
            запись = "Mesh approximation for %s. Use measurements() for the method and values." % self._т.узел.name
            if not мир.журнал or мир.журнал[-1] != запись:
                мир.журнал.append(запись)
        return м

    @typhon_visible(_СПРАВКА_МЕР)
    def measurements(self) -> dict:
        self.milieu.organism.stress(1)
        return _значения_мер(self._меры())

    @typhon_visible("Volume in scene units cubed. May use triangles. Call measurements() for the method.")
    def Volume(self, tolerance: float = None) -> float:
        self.milieu.organism.stress(1)
        м = self._меры()
        if not м.construction_ok:
            _отказ("incomplete construction: fix the failed or skipped feature before measuring volume")
        if м.volume is None:
            _отказ("volume needs a closed, consistently oriented solid (%d open edges, %d non-manifold)"
                   % (int(м.open_edges or 0), int(м.nonmanifold_edges or 0)))
        return float(м.volume)

    @typhon_visible("Surface area in scene units squared. Call measurements() for the method.")
    def Area(self) -> float:
        self.milieu.organism.stress(1)
        м = self._меры()
        if not м.construction_ok:
            _отказ("incomplete construction: fix the failed or skipped feature before measuring area")
        return float(м.area)

    @typhon_visible("Centre of the bounding box as a Vector (the centre of mass is not "
                    "measured here).")
    def Center(self) -> "CqVector":
        self.milieu.organism.stress(1)
        return self.BoundingBox().center


@typhon_type
class CqVector:
    """cq.Vector: x, y, z и операторы."""

    TYPHON_DESCRIPTION = (
        "cadquery.Vector(x, y, z) or Vector((x, y, z)): .x .y .z, v + w, v - w, v * 2, -v, "
        "v == w, toTuple(), add(v), sub(v), multiply(k), dot(v), cross(v), Length, "
        "normalized().")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._p = (0.0, 0.0, 0.0)

    @classmethod
    def _из(cls, milieu, p):
        v = cls(milieu)
        v._p = tuple(float(c) for c in p)
        return v

    def _кортеж(self):
        return self._p

    @typhon_constructor
    def _создать(self, x: object = 0.0, y: float = 0.0, z: float = 0.0) -> None:
        self.milieu.organism.stress(1)
        if isinstance(x, (list, tuple)):
            self._p = tuple(_число(c, "Vector") for c in (list(x) + [0.0, 0.0])[:3])
        elif hasattr(x, "_кортеж"):
            self._p = tuple(float(c) for c in x._кортеж()[:3])
        else:
            self._p = (_число(x, "x"), _число(y, "y"), _число(z, "z"))

    def _операнд(self, o):
        if isinstance(o, CqVector):
            return o._p
        if isinstance(o, (list, tuple)) and len(o) == 3 and all(
                isinstance(c, (int, float)) and not isinstance(c, bool) for c in o):
            return tuple(float(c) for c in o)
        return None

    @typhon_operator("+")
    def _плюс(self, o):
        self.milieu.organism.stress(1)
        б = self._операнд(o)
        return NOT_MINE if б is None else self.add(б)

    @typhon_operator("-")
    def _минус(self, o):
        self.milieu.organism.stress(1)
        б = self._операнд(o)
        return NOT_MINE if б is None else self.sub(б)

    @typhon_operator("*")
    def _умножить(self, k):
        self.milieu.organism.stress(1)
        if isinstance(k, (int, float)) and not isinstance(k, bool):
            return self.multiply(k)
        return NOT_MINE

    @typhon_operator("*", reflected=True)
    def _умножить_слева(self, k):
        self.milieu.organism.stress(1)
        return self._умножить(k)

    @typhon_unary("-")
    def _противоположный(self):
        self.milieu.organism.stress(1)
        return self.multiply(-1.0)

    @typhon_compare("==")
    def _равен(self, o):
        self.milieu.organism.stress(1)
        б = self._операнд(o)
        return NOT_MINE if б is None else _длина(_разн(self._p, б)) < 1e-7

    @typhon_repr
    def _repr(self):
        self.milieu.organism.stress(1)
        return "Vector: (%s, %s, %s)" % tuple(repr(c) for c in self._p)

    @typhon_visible("x of the vector.")
    @property
    def x(self) -> float:
        self.milieu.organism.stress(1)
        return self._p[0]

    @typhon_visible("y of the vector.")
    @property
    def y(self) -> float:
        self.milieu.organism.stress(1)
        return self._p[1]

    @typhon_visible("z of the vector.")
    @property
    def z(self) -> float:
        self.milieu.organism.stress(1)
        return self._p[2]

    @typhon_visible("The vector as a tuple (x, y, z).")
    def toTuple(self) -> tuple:
        self.milieu.organism.stress(1)
        return self._p

    @typhon_visible("Length of the vector.")
    @property
    def Length(self) -> float:
        self.milieu.organism.stress(1)
        return _длина(self._p)

    @typhon_visible("Sum with another vector, as v + w.")
    def add(self, v: object) -> "CqVector":
        self.milieu.organism.stress(1)
        return CqVector._из(self.milieu, _сумма(self._p, _вектор(v, "v")))

    @typhon_visible("Difference with another vector, as v - w.")
    def sub(self, v: object) -> "CqVector":
        self.milieu.organism.stress(1)
        return CqVector._из(self.milieu, _разн(self._p, _вектор(v, "v")))

    @typhon_visible("The vector times a number, as v * k.")
    def multiply(self, k: float) -> "CqVector":
        self.milieu.organism.stress(1)
        s = _число(k, "k")
        return CqVector._из(self.milieu, tuple(c * s for c in self._p))

    @typhon_visible("Dot product with another vector.")
    def dot(self, v: object) -> float:
        self.milieu.organism.stress(1)
        return _скал(self._p, _вектор(v, "v"))

    @typhon_visible("Cross product with another vector.")
    def cross(self, v: object) -> "CqVector":
        self.milieu.organism.stress(1)
        return CqVector._из(self.milieu, _вект(self._p, _вектор(v, "v")))

    @typhon_visible("The vector scaled to length 1.")
    def normalized(self) -> "CqVector":
        self.milieu.organism.stress(1)
        return CqVector._из(self.milieu, _норм(self._p))


@typhon_type
class Color:
    """cq.Color."""

    TYPHON_QUALNAME = "cadquery.occ_impl.assembly.Color"
    TYPHON_DESCRIPTION = ("cadquery.Color('red') or Color(r, g, b, a) with values from 0 to 1; "
                          "toTuple().")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._rgba = (0.8, 0.8, 0.8, 1.0)

    @typhon_constructor
    def _создать(self, name: object = None, g: float = None, b: float = None,
                 a: float = 1.0) -> None:
        _усыновить(self, CadqueryModule(self.milieu)._Color(name, g, b, a))

    @typhon_visible("The colour as (r, g, b, a) from 0 to 1.")
    def toTuple(self) -> tuple:
        self.milieu.organism.stress(1)
        return self._rgba


@typhon_type
class Location:
    """cq.Location: сдвиг и поворот."""

    TYPHON_QUALNAME = "cadquery.occ_impl.geom.Location"
    TYPHON_DESCRIPTION = ("cadquery.Location((x, y, z)) or Location((x, y, z), (ax, ay, az), "
                          "angle_degrees) — for Assembly.add(loc=...).")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._сдвиг = (0.0, 0.0, 0.0)
        self._ось = (0.0, 0.0, 1.0)
        self._угол = 0.0

    @typhon_constructor
    def _создать(self, t: tuple = (0, 0, 0), axis: tuple = None, angle: float = 0.0) -> None:
        _усыновить(self, CadqueryModule(self.milieu)._Location(t, axis, angle))

    @typhon_visible("The location as ((x, y, z), (ax, ay, az), angle).")
    def toTuple(self) -> tuple:
        self.milieu.organism.stress(1)
        return (self._сдвиг, self._ось, self._угол)


@typhon_type
class Plane:
    """cq.Plane."""

    TYPHON_QUALNAME = "cadquery.occ_impl.geom.Plane"
    TYPHON_DESCRIPTION = ("cadquery.Plane(origin, xDir, normal); pass it to "
                          "cq.Workplane(plane). For a named plane pass the name itself: "
                          "cq.Workplane('XZ').")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._пл = _ПлCQ((0, 0, 0), (1, 0, 0), (0, 0, 1))

    @typhon_constructor
    def _создать(self, origin: tuple = (0, 0, 0), xDir: tuple = None,
                 normal: tuple = (0, 0, 1)) -> None:
        _усыновить(self, CadqueryModule(self.milieu)._Plane(origin, xDir, normal))

    @typhon_visible("Origin of the plane as a tuple.")
    @property
    def origin(self) -> tuple:
        self.milieu.organism.stress(1)
        return self._пл.o

    @typhon_visible("Normal of the plane as a tuple.")
    @property
    def zDir(self) -> tuple:
        self.milieu.organism.stress(1)
        return self._пл.n

    @typhon_visible("X direction of the plane as a tuple.")
    @property
    def xDir(self) -> tuple:
        self.milieu.organism.stress(1)
        return self._пл.x


@typhon_type
class Selector:
    """cq.selectors.*."""

    TYPHON_QUALNAME = "cadquery.selectors.Selector"

    TYPHON_DESCRIPTION = ("A CadQuery selector object for faces(), edges(): "
                          "NearestToPointSelector((x, y, z)) or StringSyntaxSelector('>Z').")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._селектор = None
        self._точка = None


@typhon_type
class CqSelectors:
    """cq.selectors."""

    TYPHON_MODULE = "cadquery.selectors"

    TYPHON_DESCRIPTION = "CadQuery selector classes: NearestToPointSelector, StringSyntaxSelector."

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("Selects the face or edge nearest to the point (x, y, z).")
    def NearestToPointSelector(self, pnt: tuple) -> "Selector":
        self.milieu.organism.stress(1)
        с = Selector(self.milieu)
        с._точка = _вектор(pnt, "pnt")
        return с

    @typhon_visible("A selector from the string syntax, such as '>Z'.")
    def StringSyntaxSelector(self, selectorString: str) -> "Selector":
        self.milieu.organism.stress(1)
        с = Selector(self.milieu)
        с._селектор = _строка(selectorString, "selectorString")
        return с


@typhon_type
class CqExporters:
    """cq.exporters."""

    TYPHON_MODULE = "cadquery.exporters"
    TYPHON_DESCRIPTION = (
        "CadQuery exporters: export(part, 'file.stl') — the type comes from the extension: "
        ".stl, .3mf, .glb, .gltf, .obj, .ply, .svg (line drawing; opt like CadQuery: "
        "projectionDir, width, height, showHidden, strokeWidth), .m3d, .sat (SAT 7.0 solids).")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible(
        "Save a part (a Workplane, a shape or an Assembly) to a file by its extension, as "
        "CadQuery's exporters.export. Binary CAD STL supports tolerance (world units) "
        "and angularTolerance (radians) for planar and cylindrical faces. exportType ('STL', 'SVG', 'GLTF', '3MF', 'OBJ') "
        "must match the extension (GLTF accepts .glb or .gltf). For SAT 7.0 use .sat and read the report.")
    def export(self, w: object, fname: str, exportType: str = None, tolerance: float = None,
               angularTolerance: float = None, opt: dict = None) -> str:
        self.milieu.organism.stress(1)
        _строка(fname, "fname")
        мир = _мир(self.milieu)
        if isinstance(w, Shape):
            узел = w._т.узел
        elif isinstance(w, Assembly):
            узел = w._узел_сборки()
        else:
            узел = _узел(мир, w, "part")
        расш = _тип_экспорта(fname, exportType)
        if расш != ".stl" and (tolerance is not None or angularTolerance is not None):
            _отказ("tolerance and angularTolerance are supported for CAD to binary STL only")
        if расш == ".svg":
            return _cq_svg(self.milieu, мир, узел, fname, opt or {})
        if расш == ".dxf":
            _отказ("DXF here takes 2D outlines, not parts; save the part as .stl or draw it "
                   "with .svg")
        if расш == ".tjs":
            _отказ("TJS is not available here; use .glb")
        if расш in _НЕТ_ФОРМАТА:
            _отказ(_НЕТ_ФОРМАТА[расш])
        if расш == ".stl" and opt:
            _отказ("binary STL accepts tolerance and angularTolerance directly, without opt")
        if расш == ".stl":
            return _экспорт(self.milieu, мир, fname, узел, tolerance=tolerance, angular_tolerance=angularTolerance)
        return _экспорт(self.milieu, мир, fname, узел, **_опции_файла(fname, opt or {}))


def _тип_экспорта(путь, формат):
    расш = _расширение(путь)
    if формат is not None:
        вид = _строка(формат, "exportType").lower().lstrip(".")
        if расш != "." + вид and (вид, расш) not in (("gltf", ".glb"), ("vrml", ".wrl")):
            _отказ("exportType must match the file extension")
    return расш


def _cq_svg(milieu, мир, узел, путь, opt):
    """SVG детали, как `exporters.export(…, "x.svg")` CadQuery: только эта деталь, вид по
    projectionDir, видимые линии сплошные, скрытые — по showHidden."""
    w = _целое(opt.get("width", 800), "width")
    h = _целое(opt.get("height", 240), "height")
    напр = _вектор(opt.get("projectionDir", (-1.75, 1.1, 5)), "projectionDir")
    толщина = _число(opt.get("strokeWidth", 1.0) if opt.get("strokeWidth", -1.0) > 0 else 1.0,
                     "strokeWidth")
    скрытые = bool(opt.get("showHidden", True))
    временная = _Сцена(мир.учёт)
    копия = _копия(milieu, узел.payload)

    def снять():
        with временная.edit():
            n = временная.add(копия, name=узел.name)
            контейнер_пов = _маски.container_rotation()
            временная.set_transform(n, rotation=контейнер_пов)
        вид = _виды_либы.View("svg", _в_мир((-напр[0], -напр[1], -напр[2])), "ortho")
        кам = _виды_либы._camera(временная, вид, None, w / float(h), 1.1)
        return _m.render_svg(временная, кам, w, h, edges="feature",
                             hidden_line=not скрытые, stroke_width=толщина)
    текст = _делать(milieu, снять, менять=False)
    _записать_файл(milieu, путь, текст.encode("utf-8"))
    return "written " + путь


@typhon_type
class CqImporters:
    """cq.importers."""

    TYPHON_MODULE = "cadquery.importers"
    TYPHON_DESCRIPTION = ("CadQuery importers: importDXF('outline.dxf') gives a Workplane with "
                          "the outlines ready to extrude.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("Read closed XY profiles from text DXF. Lines, circles and circular arcs including "
                    "polyline bulges stay analytic. tol joins endpoints in workplane units. "
                    "Specify include or exclude layer names. Import other curves with m3d.import_file().")
    def importDXF(self, filename: str, tol: float = 1e-6, exclude: list = None,
                  include: list = None) -> "Workplane":
        self.milieu.organism.stress(1)
        данные = _прочитать_файл(self.milieu, _строка(filename, "filename"))
        мир = _мир(self.milieu)
        допуск = _число(tol, "tol")

        def прочитать():
            # A drawing before the first part uses the CQ default. If another
            # mask already set the scene units, preserve that choice.
            единица = мир.сцена.unit if мир.единицы is not None else .001
            with мир.сцена._process() as h:
                области = _m.decode_dxf_profiles(данные, unit=единица, tol=допуск,
                                                include=include, exclude=exclude, h=h)
                контуры = []
                for область in области:
                    for к in [область, *область.holes]:
                        h.stress_amount(1 + len(к.entities))
                        h.charge(384 * len(к.entities))
                        элементы = []
                        for e, назад in zip(к.entities, к.reversed_flags):
                            if isinstance(e, _m.Circle2):
                                элементы.append(("circle", e.c, e.r))
                            else:
                                a, b = e.ends()
                                if назад:
                                    a, b = b, a
                                элементы.append(("seg", a, b) if isinstance(e, _m.Seg2)
                                                 else ("arc3", a, e.point(.5), b))
                        контуры.append(элементы)
                return контуры
        w = Workplane(self.milieu)
        w._эскиз = _делать(self.milieu, прочитать, менять=False)
        w._допуск_эскиза = допуск
        return w

    @typhon_visible("rare::STEP import is unavailable. For SAT 7.0 solids use m3d.import_file(path).")
    def importStep(self, fileName: str) -> "Workplane":
        self.milieu.organism.stress(1)
        _отказ("STEP import is not available here. For SAT 7.0 solids use m3d.import_file('part.sat'). "
               "For meshes, use trimesh.load or m3d.import_file.")


@typhon_type
class Assembly:
    """cq.Assembly: группа узлов, цвета, положения."""

    TYPHON_QUALNAME = "cadquery.assembly.Assembly"
    TYPHON_RETURNABLE = staticmethod(_снимок_модели)
    TYPHON_DESCRIPTION = (
        "publish_result(assembly) sends the nonempty assembly subtree with part poses as M3D. "
        "Add parts first. For external links publish bpy.context.scene. "
        "cadquery.Assembly(name='robot'), .add(part, name='arm', loc=cq.Location((x, y, z)), "
        "color=cq.Color('red')), .save('robot.glb'). Parts keep their face names.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._имя = "assembly"
        self._узел = None

    @typhon_constructor
    def _создать(self, obj: object = None, loc: object = None, name: str = None,
                 color: object = None) -> None:
        self.milieu.organism.stress(1)
        if name is not None:
            self._имя = _строка(name, "name")
        if obj is not None:
            self.add(obj, loc=loc, name=name, color=color)

    def _узел_сборки(self):
        мир = _мир(self.milieu)
        if self._узел is None:
            def создать():
                self._узел = мир.сцена.add_empty(name=мир.имя(self._имя), parent=мир.контейнер)
            _делать(self.milieu, создать)
            _поза(мир, self._узел)
        return self._узел

    @typhon_visible("Add a part (or another assembly) with an optional name, location and "
                    "colour, as CadQuery's Assembly.add.")
    def add(self, obj: object, loc: object = None, name: str = None,
            color: object = None) -> "Assembly":
        self.milieu.organism.stress(1)
        мир = _мир(self.milieu)
        группа = self._узел_сборки()
        if isinstance(obj, Assembly):
            узел = obj._узел_сборки()
        else:
            узел = _узел(мир, obj, "part")
        цвет = _цвет_cq(color) if color is not None else None

        def добавить():
            n = узел
            if n.parent is группа:
                n = мир.сцена.add(_копия(self.milieu, n.payload), parent=группа,
                                  name=мир.имя(n.name.split(".")[0]))
            else:
                мир.сцена.set_parent(n, группа)
            if name is not None:
                n.name = мир.имя(_строка(name, "name"))
            if цвет is not None:
                мир.сцена.set_material(n, _материал_цвета(цвет, name or n.name))
            if loc is not None:
                if not isinstance(loc, Location):
                    _не_тот_тип("loc is cq.Location((x, y, z))")
                п = _поза(мир, n)
                п.loc = loc._сдвиг
                if loc._угол:
                    п.quat = _m.Quat.from_axis_angle(_m.Vec3(*_норм(loc._ось)),
                                                     math.radians(loc._угол))
                п.применить(мир.сцена)
        _делать(self.milieu, добавить)
        return self

    @typhon_visible("Save the assembly: .glb, .gltf, .3mf, .stl, .obj, .ply, .m3d, .sat (SAT 7.0 solids). "
                    "Read the returned report for skipped bodies.")
    def save(self, path: str, exportType: str = None) -> str:
        self.milieu.organism.stress(1)
        _тип_экспорта(_строка(path, "path"), exportType)
        return _экспорт(self.milieu, _мир(self.milieu), path, self._узел_сборки())

    @typhon_visible("The assembly name.")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        return self._имя


@typhon_type
class CadqueryModule:
    """Вход cadquery (`import cadquery as cq`)."""

    TYPHON_MODULE = "cadquery"
    TYPHON_DESCRIPTION = (
        "CadQuery: parametric parts. `import cadquery as cq`; "
        "cq.Workplane('XY').box(80, 60, 10).faces('>Z').workplane().hole(5); "
        "cq.exporters.export(part, 'part.sat') for SAT solids or 'part.stl' for a mesh. "
        "Parts are Z up, sizes in millimetres by "
        "convention. Every part is in the scene at once: m3d.report() lists its faces and "
        "m3d.views() shows them.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    def _Workplane(self, inPlane: object = "XY", origin: tuple = (0, 0, 0),
                  obj: object = None) -> "Workplane":
        self.milieu.organism.stress(1)
        if obj is not None:
            _отказ("Workplane(obj=...) cannot resume an existing part. Use the saved scene and its named CAD part with the CAD tools.")
        w = Workplane(self.milieu)
        if isinstance(inPlane, Plane):
            w._пл = inPlane._пл
        else:
            if inPlane not in ПЛОСКОСТИ:
                _отказ("planes: %s" % ", ".join(ПЛОСКОСТИ))
            x, n = ПЛОСКОСТИ[inPlane]
            w._пл = _ПлCQ(_вектор(origin, "origin"), x, n)
        return w

    def _Plane(self, origin: tuple = (0, 0, 0), xDir: tuple = None,
              normal: tuple = (0, 0, 1)) -> "Plane":
        self.milieu.organism.stress(1)
        п = Plane(self.milieu)
        n = _вектор(normal, "normal")
        x = _вектор(xDir, "xDir") if xDir is not None else _xdir_cq(_норм(n))
        п._пл = _ПлCQ(_вектор(origin, "origin"), x, n)
        return п

    def _Vector(self, x: object = 0.0, y: float = 0.0, z: float = 0.0) -> "CqVector":
        self.milieu.organism.stress(1)
        if isinstance(x, (list, tuple)):
            p = tuple(_число(c, "Vector") for c in (list(x) + [0.0, 0.0])[:3])
        else:
            p = (_число(x, "x"), _число(y, "y"), _число(z, "z"))
        return CqVector._из(self.milieu, p)

    def _Color(self, name: object = None, g: float = None, b: float = None,
              a: float = 1.0) -> "Color":
        self.milieu.organism.stress(1)
        ц = Color(self.milieu)
        if g is not None and b is not None:
            ц._rgba = (_число(name, "r"), _число(g, "g"), _число(b, "b"), _число(a, "a"))
        else:
            ц._rgba = _цвет_cq(name if name is not None else "gray")
        return ц

    def _Location(self, t: tuple = (0, 0, 0), axis: tuple = None,
                 angle: float = 0.0) -> "Location":
        self.milieu.organism.stress(1)
        л = Location(self.milieu)
        if hasattr(t, "_кортеж"):
            t = t._кортеж()
        л._сдвиг = _вектор(t, "t")
        if axis is not None:
            л._ось = _вектор(axis, "axis")
            л._угол = _число(angle, "angle")
        return л

    def _Assembly(self, obj: object = None, loc: object = None, name: str = None,
                 color: object = None) -> "Assembly":
        self.milieu.organism.stress(1)
        с = Assembly(self.milieu)
        if name is not None:
            с._имя = _строка(name, "name")
        if obj is not None:
            с.add(obj, loc=loc, name=name, color=color)
        return с

    @typhon_visible("Exporters: cq.exporters.export(part, 'file.stl').")
    @property
    def exporters(self) -> "CqExporters":
        self.milieu.organism.stress(1)
        return CqExporters(self.milieu)

    @typhon_visible("Importers: cq.importers.importDXF('outline.dxf').")
    @property
    def importers(self) -> "CqImporters":
        self.milieu.organism.stress(1)
        return CqImporters(self.milieu)

    @typhon_visible("Selector classes: cq.selectors.NearestToPointSelector((x, y, z)).")
    @property
    def selectors(self) -> "CqSelectors":
        self.milieu.organism.stress(1)
        return CqSelectors(self.milieu)

    @typhon_visible(
        "+::show_object of CQ-editor, here as cq.show_object: shows a part under a name and colour: "
        "options={'color': 'red' or (r, g, b), 'alpha': 0.5}. Every part is in the scene "
        "anyway; this names and colours it.")
    def show_object(self, obj: object, name: str = None, options: dict = None) -> str:
        self.milieu.organism.stress(1)
        мир = _мир(self.milieu)
        if isinstance(obj, Assembly):
            узел = obj._узел_сборки()
        else:
            узел = _узел(мир, obj, "part")
        опции = options or {}
        if not isinstance(опции, dict):
            _не_тот_тип("options is a dict, such as {'color': 'red'}")

        def показать():
            if name is not None:
                узел.name = мир.имя(_строка(name, "name")) if узел.name != name else name
                т = getattr(obj, "_т", None)
                if т is not None:
                    т.имя_узла = узел.name
            if "color" in опции or "alpha" in опции:
                rgba = list(_цвет_cq(опции.get("color", (0.8, 0.8, 0.8))))
                if "alpha" in опции:
                    rgba[3] = 1.0 - min(1.0, max(0.0, _число(опции["alpha"], "alpha")))
                мир.сцена.set_material(узел, _материал_цвета(tuple(rgba), name or узел.name))
        _делать(self.milieu, показать)
        return узел.name

    @typhon_visible("+::debug of CQ-editor, here as cq.debug: show_object for a part shown while debugging.")
    def debug(self, obj: object, name: str = None) -> str:
        self.milieu.organism.stress(1)
        return self.show_object(obj, name, {"color": "red", "alpha": 0.4})


CadqueryModule.TYPHON_EXPORTS = {"Workplane": Workplane, "Plane": Plane, "Vector": CqVector,
                                 "Color": Color, "Location": Location, "Assembly": Assembly,
                                 "Shape": Shape, "BoundBox": BoundBox}


# ═════════════════════════ bpy: основа ═════════════════════════
#
# Blender: Z вверх, метры, радианы. Мир сцены и есть Z вверх; генераторы micro3d — по Y,
# поэтому у объектов-примитивов поправка осей (`_Поза.фикс`). Камера и лампы Blender смотрят
# вдоль своей −Z, как и у micro3d, — поправка им не нужна.
#
# Единицы света и камеры, Blender-типы объектов, модификаторы, материал Principled, мир,
# копия, объединение, родитель — общей либой масок `micro3d_masks.blender` (`_блендер`):
# тот же код зовут тулы модуля, поэтому куб тула и куб скрипта — один и тот же.


@typhon_type
class Vector:
    """mathutils.Vector: x, y, z (запись — в объект-владелец, если вектор его)."""

    TYPHON_QUALNAME = "mathutils.Vector"
    TYPHON_DESCRIPTION = (
        "mathutils.Vector((x, y, z)): .x .y .z (.w) and v[0] readable and writable — "
        "obj.location.x = 2 or obj.location[2] = 1 moves the object; v + w, v - w, v * 2, "
        "v / 2, -v, v * w (dot product), v == w, len(v), for c in v; to_tuple(), copy(), "
        "length, normalized(), normalize(), dot(v), cross(v), angle(v), negate(), "
        "to_track_quat(track, up).")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._p = [0.0, 0.0, 0.0]
        self._запись = None         # функция(кортеж) — записать во владельца

    @classmethod
    def _из(cls, milieu, p, запись=None):
        v = cls(milieu)
        v._p = [float(c) for c in p]
        v._запись = запись
        return v

    def _кортеж(self):
        return tuple(self._p)

    @typhon_constructor
    def _создать(self, seq: object = (0.0, 0.0, 0.0)) -> None:
        self.milieu.organism.stress(1)
        if hasattr(seq, "_кортеж"):
            seq = seq._кортеж()
        if not isinstance(seq, (list, tuple)) or not 2 <= len(seq) <= 4:
            _не_тот_тип("Vector() takes a sequence of 2, 3 or 4 numbers, such as "
                        "Vector((0, 0, 1))")
        self._p = [_число(c, "Vector") for c in seq]
        self._запись = None

    def _поставить(self, i, x):
        self.milieu.organism.stress(1)
        if i >= len(self._p):
            _отказ("this vector has %d components" % len(self._p))
        self._p[i] = _число(x, "component")
        if self._запись is not None:
            self._запись(tuple(self._p))

    def _взять(self, i):
        self.milieu.organism.stress(1)
        if i >= len(self._p):
            _отказ("this vector has %d components" % len(self._p))
        return self._p[i]

    @typhon_visible("x component (writable).")
    @property
    def x(self) -> float:
        return self._взять(0)

    @x.setter
    def x(self, v):
        self._поставить(0, v)

    @typhon_visible("y component (writable).")
    @property
    def y(self) -> float:
        return self._взять(1)

    @y.setter
    def y(self, v):
        self._поставить(1, v)

    @typhon_visible("z component (writable).")
    @property
    def z(self) -> float:
        return self._взять(2)

    @z.setter
    def z(self, v):
        self._поставить(2, v)

    @typhon_visible("w component of a 4D vector (writable).")
    @property
    def w(self) -> float:
        return self._взять(3)

    @w.setter
    def w(self, v):
        self._поставить(3, v)

    @typhon_visible("The vector as a tuple.")
    def to_tuple(self, precision: int = None) -> tuple:
        self.milieu.organism.stress(1)
        if precision is not None:
            return tuple(round(c, _целое(precision, "precision")) for c in self._p)
        return tuple(self._p)

    @typhon_visible("A copy not bound to any object.")
    def copy(self) -> "Vector":
        self.milieu.organism.stress(1)
        return Vector._из(self.milieu, self._p)

    @typhon_visible("Length of the vector.")
    @property
    def length(self) -> float:
        self.milieu.organism.stress(1)
        return math.sqrt(sum(c * c for c in self._p))

    @typhon_visible("The vector scaled to length 1.")
    def normalized(self) -> "Vector":
        self.milieu.organism.stress(1)
        L = math.sqrt(sum(c * c for c in self._p))
        if L < 1e-15:
            return Vector._из(self.milieu, self._p)
        return Vector._из(self.milieu, [c / L for c in self._p])

    @typhon_visible("Scale this vector to length 1 in place.")
    def normalize(self) -> None:
        self.milieu.organism.stress(1)
        L = math.sqrt(sum(c * c for c in self._p))
        if L > 1e-15:
            self._p = [c / L for c in self._p]
            if self._запись is not None:
                self._запись(tuple(self._p))

    @typhon_visible("Dot product with another vector.")
    def dot(self, other: object) -> float:
        self.milieu.organism.stress(1)
        o = _вектор(other, "other", len(self._p))
        return sum(a * b for a, b in zip(self._p, o))

    @typhon_visible("Cross product with another 3D vector.")
    def cross(self, other: object) -> "Vector":
        self.milieu.organism.stress(1)
        return Vector._из(self.milieu, _вект(tuple(self._p[:3]), _вектор(other, "other")))

    @typhon_visible("The opposite vector in place, as Vector.negate().")
    def negate(self) -> None:
        self.milieu.organism.stress(1)
        self._p = [-c for c in self._p]
        if self._запись is not None:
            self._запись(tuple(self._p))

    # ── протокол: скобки, длина, перебор, операторы, печать — как у mathutils ──

    def _операнд(self, o):
        """Второй вектор (Vector или кортеж той же длины) или None — тогда не мой."""
        if isinstance(o, Vector):
            if len(o._p) != len(self._p):
                _не_тот_тип("vectors must have the same size: %d and %d" % (
                    len(self._p), len(o._p)))
            return o._p
        if isinstance(o, (list, tuple)) and len(o) == len(self._p) and all(
                isinstance(c, (int, float)) and not isinstance(c, bool) for c in o):
            return [float(c) for c in o]
        return None

    def _индекс(self, i):
        if isinstance(i, bool) or not isinstance(i, int):
            _не_тот_тип("vector indices must be integers, not %s" % type(i).__name__)
        n = len(self._p)
        if not -n <= i < n:
            _отказ("vector[index]: index out of range")
        return i % n

    @typhon_getitem
    def _взять_по(self, i):
        self.milieu.organism.stress(1)
        if isinstance(i, slice):
            return tuple(self._p[i])
        return self._p[self._индекс(i)]

    @typhon_setitem
    def _поставить_по(self, i, v):
        self.milieu.organism.stress(1)
        self._поставить(self._индекс(i), v)

    @typhon_len
    def _длина(self):
        self.milieu.organism.stress(1)
        return len(self._p)

    @typhon_iter
    def _перебор(self):
        self.milieu.organism.stress(1)
        return list(self._p)

    @typhon_operator("+")
    def _плюс(self, o):
        self.milieu.organism.stress(1)
        б = self._операнд(o)
        if б is None:
            return NOT_MINE
        return Vector._из(self.milieu, [a + b for a, b in zip(self._p, б)])

    @typhon_operator("+", reflected=True)
    def _плюс_слева(self, o):
        self.milieu.organism.stress(1)
        return self._плюс(o)

    @typhon_operator("-")
    def _минус(self, o):
        self.milieu.organism.stress(1)
        б = self._операнд(o)
        if б is None:
            return NOT_MINE
        return Vector._из(self.milieu, [a - b for a, b in zip(self._p, б)])

    @typhon_operator("-", reflected=True)
    def _минус_слева(self, o):
        self.milieu.organism.stress(1)
        б = self._операнд(o)
        if б is None:
            return NOT_MINE
        return Vector._из(self.milieu, [b - a for a, b in zip(self._p, б)])

    @typhon_operator("*")
    def _умножить(self, o):
        self.milieu.organism.stress(1)
        if isinstance(o, Vector):
            return sum(a * b for a, b in zip(self._p, self._операнд(o)))
        if isinstance(o, (int, float)) and not isinstance(o, bool):
            return Vector._из(self.milieu, [c * o for c in self._p])
        return NOT_MINE

    @typhon_operator("*", reflected=True)
    def _умножить_слева(self, o):
        self.milieu.organism.stress(1)
        return self._умножить(o)

    @typhon_operator("/")
    def _делить(self, o):
        self.milieu.organism.stress(1)
        if isinstance(o, (int, float)) and not isinstance(o, bool):
            if o == 0:
                _отказ("Vector division: divide by zero error")
            return Vector._из(self.milieu, [c / o for c in self._p])
        return NOT_MINE

    @typhon_unary("-")
    def _противоположный(self):
        self.milieu.organism.stress(1)
        return Vector._из(self.milieu, [-c for c in self._p])

    @typhon_compare("==")
    def _равен(self, o):
        self.milieu.organism.stress(1)
        б = self._операнд(o) if isinstance(o, (Vector, list, tuple)) else None
        if б is None:
            return NOT_MINE if not isinstance(o, Vector) else False
        return list(self._p) == list(б)

    @typhon_repr
    def _repr(self):
        self.milieu.organism.stress(1)
        return "Vector((%s))" % ", ".join(repr(c) for c in self._p)

    @typhon_str
    def _str(self):
        self.milieu.organism.stress(1)
        return "<Vector (%s)>" % ", ".join("%.4f" % c for c in self._p)

    @typhon_exclude
    def __iter__(self):
        return iter(tuple(self._p))

    @typhon_exclude
    def __len__(self):
        return len(self._p)

    @typhon_exclude
    def __getitem__(self, i):
        return self._p[i]

    @typhon_exclude
    def __repr__(self):
        return self._repr()

    @typhon_visible("Angle to another vector in radians.")
    def angle(self, other: object) -> float:
        self.milieu.organism.stress(1)
        o = _вектор(other, "other", len(self._p))
        a = math.sqrt(sum(c * c for c in self._p))
        b = math.sqrt(sum(c * c for c in o))
        if a < 1e-15 or b < 1e-15:
            _отказ("the angle of a zero vector is undefined")
        return math.acos(max(-1.0, min(1.0, sum(x * y for x, y in zip(self._p, o)) / (a * b))))

    @typhon_visible("The rotation that points the axis track ('-Z', 'Y'…) along this vector "
                    "with up ('Z', 'Y'…), as Vector.to_track_quat.")
    def to_track_quat(self, track: str = "Z", up: str = "Y") -> "Quaternion":
        self.milieu.organism.stress(1)
        return Quaternion._из(self.milieu, _трек(tuple(self._p[:3]), track, up))


def _трек(d, track, up):
    """Поворот, наводящий ось track объекта по d, с up вверх (Blender to_track_quat) —
    общей либой масок."""
    return _без_чужих_слов(_блендер.track_quat, d, track, up)


@typhon_type
class Euler:
    """mathutils.Euler."""

    TYPHON_QUALNAME = "mathutils.Euler"
    TYPHON_DESCRIPTION = ("mathutils.Euler((x, y, z), 'XYZ') — rotation in radians: .x .y .z "
                          "and e[0] writable — obj.rotation_euler.z = math.radians(45) turns "
                          "the object; len(e), for a in e; to_tuple(), to_quaternion(), "
                          "to_matrix().")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._e = [0.0, 0.0, 0.0]
        self._запись = None

    @classmethod
    def _из(cls, milieu, e, запись=None):
        x = cls(milieu)
        x._e = [float(c) for c in e]
        x._запись = запись
        return x

    def _кортеж(self):
        return tuple(self._e)

    def _поставить(self, i, v):
        self.milieu.organism.stress(1)
        self._e[i] = _число(v, "angle")
        if self._запись is not None:
            self._запись(tuple(self._e))

    @typhon_constructor
    def _создать(self, angles: object = (0.0, 0.0, 0.0), order: str = "XYZ") -> None:
        self.milieu.organism.stress(1)
        if _строка(order, "order") != "XYZ":
            _отказ("rotation order: only 'XYZ' — the order Blender uses by default; "
                   "convert other orders with to_quaternion() of an XYZ Euler")
        self._e = list(_вектор(angles, "angles"))
        self._запись = None

    @typhon_visible("Rotation order (always 'XYZ').")
    @property
    def order(self) -> str:
        return "XYZ"

    def _индекс(self, i):
        if isinstance(i, bool) or not isinstance(i, int):
            _не_тот_тип("euler indices must be integers, not %s" % type(i).__name__)
        if not -3 <= i < 3:
            _отказ("euler[attribute]: array index out of range")
        return i % 3

    @typhon_getitem
    def _взять_по(self, i):
        self.milieu.organism.stress(1)
        if isinstance(i, slice):
            return tuple(self._e[i])
        return self._e[self._индекс(i)]

    @typhon_setitem
    def _поставить_по(self, i, v):
        self.milieu.organism.stress(1)
        self._поставить(self._индекс(i), v)

    @typhon_len
    def _длина(self):
        self.milieu.organism.stress(1)
        return 3

    @typhon_iter
    def _перебор(self):
        self.milieu.organism.stress(1)
        return list(self._e)

    @typhon_compare("==")
    def _равен(self, o):
        self.milieu.organism.stress(1)
        if not isinstance(o, Euler):
            return NOT_MINE
        return self._e == o._e

    @typhon_repr
    def _repr(self):
        self.milieu.organism.stress(1)
        return "Euler((%s), 'XYZ')" % ", ".join(repr(c) for c in self._e)

    @typhon_str
    def _str(self):
        self.milieu.organism.stress(1)
        return "<Euler (x=%.4f, y=%.4f, z=%.4f), order='XYZ'>" % tuple(self._e)

    @typhon_visible("Rotation about X in radians (writable).")
    @property
    def x(self) -> float:
        self.milieu.organism.stress(1)
        return self._e[0]

    @x.setter
    def x(self, v):
        self._поставить(0, v)

    @typhon_visible("Rotation about Y in radians (writable).")
    @property
    def y(self) -> float:
        self.milieu.organism.stress(1)
        return self._e[1]

    @y.setter
    def y(self, v):
        self._поставить(1, v)

    @typhon_visible("Rotation about Z in radians (writable).")
    @property
    def z(self) -> float:
        self.milieu.organism.stress(1)
        return self._e[2]

    @z.setter
    def z(self, v):
        self._поставить(2, v)

    @typhon_visible("The angles as a tuple.")
    def to_tuple(self) -> tuple:
        self.milieu.organism.stress(1)
        return tuple(self._e)

    @typhon_visible("The rotation as a Quaternion.")
    def to_quaternion(self) -> "Quaternion":
        self.milieu.organism.stress(1)
        return Quaternion._из(self.milieu, _кватернион_из_эйлера(self._e))

    @typhon_visible("The rotation as a 3×3 Matrix.")
    def to_matrix(self) -> "Matrix":
        self.milieu.organism.stress(1)
        return Matrix._из_кватерниона(self.milieu, _кватернион_из_эйлера(self._e))


@typhon_type
class Quaternion:
    """mathutils.Quaternion (w, x, y, z)."""

    TYPHON_QUALNAME = "mathutils.Quaternion"
    TYPHON_DESCRIPTION = ("mathutils.Quaternion((w, x, y, z)) or Quaternion(axis, angle): "
                          ".w .x .y .z, q[0], len(q), for c in q, to_euler(), to_matrix(); "
                          "assign it to obj.rotation_quaternion or use its Euler.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._q = _БЕЗ_ПОВОРОТА

    @classmethod
    def _из(cls, milieu, q):
        x = cls(milieu)
        x._q = q
        return x

    def _кортеж(self):
        return (self._q.w, self._q.x, self._q.y, self._q.z)

    @typhon_constructor
    def _создать(self, seq: object = (1.0, 0.0, 0.0, 0.0), angle: float = None) -> None:
        self.milieu.organism.stress(1)
        if angle is not None:
            ось = _вектор(seq, "axis")
            self._q = _m.Quat.from_axis_angle(_m.Vec3(*_норм(ось)), _число(angle, "angle"))
            return
        w, x, y, z = _вектор(seq, "Quaternion", 4)
        self._q = _m.Quat(x, y, z, w)

    @typhon_getitem
    def _взять_по(self, i):
        self.milieu.organism.stress(1)
        к = self._кортеж()
        if isinstance(i, slice):
            return к[i]
        if isinstance(i, bool) or not isinstance(i, int):
            _не_тот_тип("quaternion indices must be integers, not %s" % type(i).__name__)
        if not -4 <= i < 4:
            _отказ("quaternion[attribute]: array index out of range")
        return к[i]

    @typhon_len
    def _длина(self):
        self.milieu.organism.stress(1)
        return 4

    @typhon_iter
    def _перебор(self):
        self.milieu.organism.stress(1)
        return list(self._кортеж())

    @typhon_repr
    def _repr(self):
        self.milieu.organism.stress(1)
        return "Quaternion((%s))" % ", ".join(repr(c) for c in self._кортеж())

    @typhon_str
    def _str(self):
        self.milieu.organism.stress(1)
        return "<Quaternion (w=%.4f, x=%.4f, y=%.4f, z=%.4f)>" % self._кортеж()

    @typhon_visible("The real part w of the quaternion.")
    @property
    def w(self) -> float:
        self.milieu.organism.stress(1)
        return self._q.w

    @typhon_visible("The x part of the quaternion.")
    @property
    def x(self) -> float:
        self.milieu.organism.stress(1)
        return self._q.x

    @typhon_visible("The y part of the quaternion.")
    @property
    def y(self) -> float:
        self.milieu.organism.stress(1)
        return self._q.y

    @typhon_visible("The z part of the quaternion.")
    @property
    def z(self) -> float:
        self.milieu.organism.stress(1)
        return self._q.z

    @typhon_visible("The rotation as Euler angles (XYZ, radians).")
    def to_euler(self, order: str = "XYZ") -> "Euler":
        self.milieu.organism.stress(1)
        return Euler._из(self.milieu, _эйлер_из_кватерниона(self._q))

    @typhon_visible("The rotation as a 3×3 Matrix.")
    def to_matrix(self) -> "Matrix":
        self.milieu.organism.stress(1)
        return Matrix._из_кватерниона(self.milieu, self._q)


@typhon_type
class Matrix:
    """mathutils.Matrix 4×4 (3×3 — в левом верхнем углу)."""

    TYPHON_QUALNAME = "mathutils.Matrix"
    TYPHON_DESCRIPTION = (
        "mathutils.Matrix(rows) — 4×4 (or 3×3) matrix: m[0] is a row Vector, m[0][3] a "
        "number, len(m), for row in m; to_translation(), to_euler(), to_list(). "
        "Use obj.matrix_world @ mathutils.Vector(coords) to transform a local point to world "
        "coordinates. Use a @ b for the product of two matrices.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._m = [[1.0 if i == j else 0.0 for j in range(4)] for i in range(4)]

    @classmethod
    def _из(cls, milieu, m):
        x = cls(milieu)
        x._m = [list(map(float, r)) + [0.0] * (4 - len(r)) for r in m] + \
            [[0.0, 0.0, 0.0, 1.0]] * (4 - len(m))
        if len(m) == 3:
            x._m[3] = [0.0, 0.0, 0.0, 1.0]
        return x

    @classmethod
    def _из_кватерниона(cls, milieu, q):
        X = q.rotate(_m.Vec3(1, 0, 0))
        Y = q.rotate(_m.Vec3(0, 1, 0))
        Z = q.rotate(_m.Vec3(0, 0, 1))
        return cls._из(milieu, [[X.x, Y.x, Z.x, 0], [X.y, Y.y, Z.y, 0], [X.z, Y.z, Z.z, 0]])

    @typhon_constructor
    def _создать(self, rows: object = None) -> None:
        self.milieu.organism.stress(1)
        if rows is None:
            return
        if hasattr(rows, "_m"):
            rows = rows._m
        if not isinstance(rows, (list, tuple)) or len(rows) not in (3, 4):
            _не_тот_тип("Matrix() takes 3 or 4 rows, such as Matrix(((1, 0, 0), (0, 1, 0), "
                        "(0, 0, 1)))")
        n = len(rows)
        строки = [_вектор(r, "row", n) for r in rows]
        готовая = Matrix._из(self.milieu, строки)
        self._m = готовая._m
        self._n = n

    def _размер(self):
        return getattr(self, "_n", 4)

    @typhon_getitem
    def _взять_по(self, i):
        self.milieu.organism.stress(1)
        n = self._размер()
        if isinstance(i, bool) or not isinstance(i, int):
            _не_тот_тип("matrix indices must be integers, not %s" % type(i).__name__)
        if not -n <= i < n:
            _отказ("matrix[attribute]: array index out of range")
        строка = i % n
        м = self

        def запись(т, строка=строка):
            м._m[строка][:len(т)] = [float(c) for c in т]
        return Vector._из(self.milieu, self._m[строка][:n], запись)

    @typhon_len
    def _длина(self):
        self.milieu.organism.stress(1)
        return self._размер()

    @typhon_iter
    def _перебор(self):
        self.milieu.organism.stress(1)
        return [self._взять_по(i) for i in range(self._размер())]

    @typhon_compare("==")
    def _равен(self, o):
        self.milieu.organism.stress(1)
        if not isinstance(o, Matrix):
            return NOT_MINE
        return self._m == o._m

    @typhon_repr
    def _repr(self):
        self.milieu.organism.stress(1)
        n = self._размер()
        строки = ["(%s)" % ", ".join(repr(c) for c in r[:n]) for r in self._m[:n]]
        return "Matrix((" + ",\n        ".join(строки) + "))"

    @typhon_str
    def _str(self):
        self.milieu.organism.stress(1)
        n = self._размер()
        строки = ["(%s)" % ", ".join("%.4f" % c for c in r[:n]) for r in self._m[:n]]
        return "<Matrix %dx%d " % (n, n) + "\n            ".join(строки) + ">"

    def _на_точку(self, p):
        m = self._m
        return tuple(m[i][0] * p[0] + m[i][1] * p[1] + m[i][2] * p[2] + m[i][3]
                     for i in range(3))

    @typhon_visible(
        "+::m.matmul(other) computes the same result as m @ other. With a Vector of three "
        "or four components, transform its first three coordinates as a point and return a "
        "three-component Vector. With a Matrix, return the 4×4 product, extending every 3×3 "
        "operand with a fourth identity axis.")
    def matmul(self, other: object) -> Union["Vector", "Matrix"]:
        self.milieu.organism.stress(1)
        if isinstance(other, Vector):
            if len(other._p) < 3:
                _отказ("matmul requires a Vector with three or four components")
            return Vector._из(self.milieu, self._на_точку(tuple(other._p[:3])))
        if not isinstance(other, Matrix):
            _не_тот_тип("matmul takes a Matrix or a Vector")
        a, b = self._m, other._m
        return Matrix._из(self.milieu, [[sum(a[i][k] * b[k][j] for k in range(4))
                                             for j in range(4)] for i in range(4)])

    @typhon_operator("@")
    def __matmul__(self, o):
        return self.matmul(o)

    @typhon_visible("The translation part as a Vector.")
    def to_translation(self) -> "Vector":
        self.milieu.organism.stress(1)
        return Vector._из(self.milieu, (self._m[0][3], self._m[1][3], self._m[2][3]))

    @typhon_visible("The rotation part as Euler angles.")
    def to_euler(self) -> "Euler":
        self.milieu.organism.stress(1)
        m = self._m
        cols = [(m[0][j], m[1][j], m[2][j]) for j in range(3)]
        cols = [_норм(c) for c in cols]
        return Euler._из(self.milieu, _эйлер_из_кватерниона(_кватернион_из_осей(*cols)))

    @typhon_visible("The rows as a list of lists.")
    def to_list(self) -> list:
        self.milieu.organism.stress(1)
        return [list(r) for r in self._m]


@typhon_type
class MathutilsModule:
    """Вход mathutils."""

    TYPHON_MODULE = "mathutils"
    TYPHON_DESCRIPTION = (
        "mathutils: Vector((x, y, z)), Euler((x, y, z), 'XYZ'), Quaternion((w, x, y, z)), "
        "Matrix(rows). `from mathutils import Vector, Euler, Matrix`.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("+::Matrix.Translation(v) is written mathutils.Matrix_Translation(v) — a 4×4 translation matrix.")
    def Matrix_Translation(self, vector: object) -> "Matrix":
        self.milieu.organism.stress(1)
        x, y, z = _вектор(vector, "vector")
        return Matrix._из(self.milieu, [[1, 0, 0, x], [0, 1, 0, y], [0, 0, 1, z],
                                            [0, 0, 0, 1]])

    @typhon_visible("+::Matrix.Rotation(angle, size, axis) is written mathutils.Matrix_Rotation(angle, size, axis): axis 'X', 'Y', 'Z' or a vector.")
    def Matrix_Rotation(self, angle: float, size: int = 4, axis: object = "Z") -> "Matrix":
        self.milieu.organism.stress(1)
        ось = _ОСИ.get(axis.upper(), None) if isinstance(axis, str) else _вектор(axis, "axis")
        if ось is None:
            _отказ("axis is 'X', 'Y', 'Z' or a vector")
        q = _m.Quat.from_axis_angle(_m.Vec3(*_норм(ось)), _число(angle, "angle"))
        return Matrix._из_кватерниона(self.milieu, q)

    @typhon_visible("+::Matrix.Scale(factor, size) is written mathutils.Matrix_Scale(factor, size): uniform scale.")
    def Matrix_Scale(self, factor: float, size: int = 4) -> "Matrix":
        self.milieu.organism.stress(1)
        k = _число(factor, "factor")
        return Matrix._из(self.milieu, [[k, 0, 0, 0], [0, k, 0, 0], [0, 0, k, 0],
                                            [0, 0, 0, 1]])

    @typhon_visible("+::Matrix.Identity(size) is written mathutils.Matrix_Identity(size).")
    def Matrix_Identity(self, size: int = 4) -> "Matrix":
        self.milieu.organism.stress(1)
        return Matrix(self.milieu)


MathutilsModule.TYPHON_EXPORTS = {"Vector": Vector, "Euler": Euler, "Quaternion": Quaternion,
                                  "Matrix": Matrix}


# ═════════════════════════ bpy: коллекция данных ═════════════════════════

@typhon_type
class bpy_prop_collection:
    """Коллекция Blender (bpy.data.objects, obj.modifiers, nodes…): скобки, длина, перебор."""

    TYPHON_DESCRIPTION = (
        "A Blender collection (bpy.data.objects, materials, obj.modifiers, node_tree.nodes, "
        "links…): coll['Cube'] or coll[0], len(coll), for o in coll, 'Cube' in coll; "
        "get(name), keys(), values(), items(), find(name), and new(...) / remove(item) "
        "where Blender has them.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._все = None            # функция → список (имя, объект)
        self._new = None            # функция(**kw) → объект
        self._remove = None         # функция(объект)
        self._link = None           # функция(объект)
        self._unlink = None
        self._что = "item"
        self._псевдонимы = {}

    def _пары(self):
        пары = list(self._все())
        if getattr(self, "_сорт", False):
            # bpy.data.* в Blender упорядочены по имени
            пары.sort(key=lambda п: п[0])
        return пары

    def _найти(self, пары, key):
        for i, (имя, _) in enumerate(пары):
            if имя == key:
                return i
        return self._псевдонимы.get(key, -1)

    @typhon_visible("The item with this name, or default (None) — use it instead of [name].")
    def get(self, key: str, default: object = None) -> _ЭЛЕМЕНТ_BPY:
        self.milieu.organism.stress(1)
        пары = self._пары()
        i = self._найти(пары, key)
        return пары[i][1] if i >= 0 else default

    @typhon_visible("All items as a list — iterate over this instead of the collection.")
    def values(self) -> list:
        self.milieu.organism.stress(1)
        return [x for _, x in self._пары()]

    @typhon_visible("All names as a list.")
    def keys(self) -> list:
        self.milieu.organism.stress(1)
        return [k for k, _ in self._пары()]

    @typhon_visible("(name, item) pairs as a list.")
    def items(self) -> list:
        self.milieu.organism.stress(1)
        return self._пары()

    @typhon_getitem
    def _взять_по(self, key):
        self.milieu.organism.stress(1)
        пары = self._пары()
        if isinstance(key, str):
            i = self._найти(пары, key)
            if i >= 0:
                return пары[i][1]
            имена = list(dict.fromkeys([имя for имя, _ in пары] + list(self._псевдонимы)))
            видимые = ", ".join(repr(имя) for имя in имена[:32]) or "(none)"
            хвост = "; %d more in .keys()" % (len(имена) - 32) if len(имена) > 32 else ""
            _отказ("%s: key %r not found; available keys: %s%s" % (self._что_печать(), key, видимые, хвост))
        if isinstance(key, slice):
            return [x for _, x in пары[key]]
        if isinstance(key, bool) or not isinstance(key, int):
            _не_тот_тип("bpy_prop_collection[key]: invalid key, must be a string or an int, "
                        "not %s" % type(key).__name__)
        if not -len(пары) <= key < len(пары):
            _отказ("bpy_prop_collection[index]: index out of range, size %d" % len(пары))
        return пары[key][1]

    @typhon_len
    def _длина(self):
        self.milieu.organism.stress(1)
        return len(self._пары())

    @typhon_iter
    def _перебор(self):
        self.milieu.organism.stress(1)
        return [x for _, x in self._пары()]

    @typhon_contains
    def _есть(self, key):
        self.milieu.organism.stress(1)
        if isinstance(key, str):
            return self._найти(self._пары(), key) >= 0
        return any(x is key for _, x in self._пары())

    @typhon_repr
    def _repr(self):
        self.milieu.organism.stress(1)
        return "<bpy_collection[%d], %s>" % (len(self._пары()), self._что_печать())

    def _что_печать(self):
        return getattr(self, "_печать", "bpy_prop_collection")

    @typhon_visible("Index of the item with this name, or -1.")
    def find(self, key: str) -> int:
        self.milieu.organism.stress(1)
        return self._найти(self._пары(), key)

    @typhon_visible("Create a new item, as in Blender (bpy.data.materials.new(name=...), "
                    "obj.modifiers.new(name, type), nodes.new(type), links.new(out, in)).")
    def new(self, *args, **kw) -> _ЭЛЕМЕНТ_BPY:
        self.milieu.organism.stress(1)
        if self._new is None:
            _отказ("new items cannot be created in this collection")
        return self._new(*args, **kw)

    @typhon_visible("Remove an item, as in Blender (bpy.data.objects.remove(obj), "
                    "obj.modifiers.remove(mod), links.remove(link)).")
    def remove(self, item: object, do_unlink: bool = True) -> None:
        self.milieu.organism.stress(1)
        if self._remove is None:
            _отказ("items cannot be removed from this collection")
        self._remove(item)

    @typhon_visible("Add an existing object to this collection (scene.collection.objects.link(obj)).")
    def link(self, item: object) -> None:
        self.milieu.organism.stress(1)
        if self._link is None:
            _отказ("objects cannot be linked here")
        self._link(item)

    @typhon_visible("Take an object out of this collection.")
    def unlink(self, item: object) -> None:
        self.milieu.organism.stress(1)
        if self._unlink is None:
            _отказ("objects cannot be unlinked here")
        self._unlink(item)

    @typhon_visible("Append an item (mesh.materials.append(mat)).")
    def append(self, item: object) -> None:
        self.milieu.organism.stress(1)
        if self._link is None:
            _отказ("items cannot be appended here")
        self._link(item)

    @typhon_visible("Remove all items (mesh.materials.clear(), links.clear()).")
    def clear(self) -> None:
        self.milieu.organism.stress(1)
        if self._remove is None:
            _отказ("this collection cannot be cleared")
        for x in self.values():
            self._remove(x)


def _коллекция(milieu, все, new=None, remove=None, link=None, unlink=None):
    к = bpy_prop_collection(milieu)
    к._все = все
    к._new = new
    к._remove = remove
    к._link = link
    к._unlink = unlink
    return к


def _vec_obj(milieu, p, запись=None):
    return Vector._из(milieu, p, запись)


def _к_вектору(v, что, n=3):
    """Вектор маски: кортеж, список, Vector, Euler."""
    if hasattr(v, "_кортеж"):
        v = v._кортеж()
    return _вектор(v, что, n)


# ═════════════════════════ bpy: данные меша ═════════════════════════

def _полимеш(узел):
    """PolyMesh начинки узла (генератор, меш, стек) — только чтение."""
    p = узел.payload
    if isinstance(p, _m.PolyMesh):
        return p
    if isinstance(getattr(type(p), "mesh", None), property):
        pm = p.mesh
        if isinstance(pm, _m.PolyMesh):
            return pm
    return None


def _имена_полигонов(мир, узел):
    """[короткое имя] по номеру полигона (через debug_id граней)."""
    pm = _полимеш(узел)
    if pm is None:
        return []
    with мир.сцена.edit():
        _ = мир.сцена.names.surfaces(узел, мир.сцена.surfaces.angle_for(узел), мир.сцена.h)
    имена = мир.сцена.names.node_names(узел)
    out = []
    for i in range(pm.face_count if hasattr(pm, "face_count") else len(pm.f_half)):
        did = pm.faces.value(i, "debug_id") if "debug_id" in pm.faces.keys() else None
        out.append(имена.get(did))
    return out


def _данные_объекта(milieu, узел):
    тип = _тип_объекта(узел)
    мир = _мир(milieu)
    с = _bpy(мир)
    if тип == "LIGHT":
        имя = getattr(с, "знаки_ламп", {}).get(узел.id)
        д = с.лампы.get(имя)
        if д is None:
            # лампа не из этого скрипта (тул модуля, файл): данные Blender — из лампы либы
            д = _ДанныеЛампы.из_либы(_уникальное(с.лампы, узел.name), узел.payload, мир.сцена.unit)
            д.узлы.append(узел.id)
            с.лампы[д.name] = д
            с.знаки_ламп = getattr(с, "знаки_ламп", {})
            с.знаки_ламп[узел.id] = д.name
        return _фасад_лампы(milieu, д)
    if тип == "CAMERA":
        имя = getattr(с, "знаки_камер", {}).get(узел.id)
        д = с.камеры.get(имя)
        if д is None:
            д = _ДанныеКамеры.из_либы(_уникальное(с.камеры, узел.name), узел.payload)
            д.узлы.append(узел.id)
            с.камеры[д.name] = д
            с.знаки_камер = getattr(с, "знаки_камер", {})
            с.знаки_камер[узел.id] = д.name
        ф = Camera(milieu)
        ф._д = д
        return ф
    if тип == "EMPTY":
        return None
    if тип == "FONT":
        ф = TextCurve(milieu)
        ф._узел = узел
        return ф
    ф = Mesh(milieu)
    ф._узел = узел
    return ф


@typhon_type
class Mesh:
    """Данные меша объекта."""

    TYPHON_QUALNAME = "bpy.types.Mesh"

    @typhon_repr
    def _repr(self):
        self.milieu.organism.stress(1)
        return "bpy.data.meshes[%r]" % self.name

    TYPHON_DESCRIPTION = (
        "Mesh data of an object: vertices (each .co, .index), polygons (each .index, "
        ".normal, .center, .vertices, .material_index — writable, .select — writable, "
        ".use_smooth), edges, materials (append(mat)), from_pydata(verts, edges, faces), "
        "update(), shade_smooth(), shade_flat(). Iterate with for p in me.polygons — it is a "
        "list here.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._узел = None

    def _мир(self):
        return _мир(self.milieu)

    def _m3d_узел(self):
        return self._узел

    @typhon_visible("Name of the mesh data (writable).")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        return _bpy(self._мир()).меши_узлов.get(self._узел.id, self._узел.name)

    @name.setter
    def name(self, v):
        self.milieu.organism.stress(1)
        _bpy(self._мир()).меши_узлов[self._узел.id] = _строка(v, "name")

    @typhon_visible("Vertices as a list; each has .co (a Vector) and .index.")
    @property
    def vertices(self) -> list:
        self.milieu.organism.stress(1)
        pm = _полимеш(self._узел)
        if pm is None:
            return []
        p = pm.positions
        out = []
        for i in range(pm.vertex_count):
            v = MeshVertex(self.milieu)
            v._co = (p[3 * i], p[3 * i + 1], p[3 * i + 2])
            if _поза(self._мир(), self._узел).фикс:
                v._co = _маски.generator_to_mask(v._co)
            v._индекс = i
            out.append(v)
        return out

    @typhon_visible("Polygons as a list; each has .index, .normal, .center, .vertices, "
                    ".material_index and .select (both writable), .use_smooth, and the "
                    "short face name .m3d_name.")
    @property
    def polygons(self) -> list:
        self.milieu.organism.stress(1)
        pm = _полимеш(self._узел)
        if pm is None:
            return []
        имена = _имена_полигонов(self._мир(), self._узел)
        фикс = _поза(self._мир(), self._узел).фикс
        p = pm.positions
        out = []
        for i in range(len(имена)):
            верш = pm.face_vertices(i)
            точки = [(p[3 * k], p[3 * k + 1], p[3 * k + 2]) for k in верш]
            if фикс:
                точки = [_маски.generator_to_mask(q) for q in точки]
            c = tuple(sum(q[j] for q in точки) / len(точки) for j in range(3))
            n = (0.0, 0.0, 0.0)
            for k in range(len(точки)):
                a, b = точки[k], точки[(k + 1) % len(точки)]
                n = (n[0] + (a[1] - b[1]) * (a[2] + b[2]), n[1] + (a[2] - b[2]) * (a[0] + b[0]),
                     n[2] + (a[0] - b[0]) * (a[1] + b[1]))
            L = _длина(n)
            ф = MeshPolygon(self.milieu)
            ф._узел = self._узел
            ф._индекс = i
            ф._центр = c
            ф._нормаль = (n[0] / L, n[1] / L, n[2] / L) if L > 1e-15 else (0.0, 0.0, 1.0)
            ф._вершины = list(верш)
            ф._имя = имена[i]
            ф._материал = int(pm.f_material[i]) if hasattr(pm, "f_material") else 0
            out.append(ф)
        return out

    @typhon_visible("Edges as a list of (vertex index, vertex index) pairs.")
    @property
    def edges(self) -> list:
        self.milieu.organism.stress(1)
        pm = _полимеш(self._узел)
        if pm is None:
            return []
        seen = set()
        out = []
        for f in range(len(pm.f_half)):
            верш = pm.face_vertices(f)
            for k in range(len(верш)):
                a, b = верш[k], верш[(k + 1) % len(верш)]
                ключ = (min(a, b), max(a, b))
                if ключ not in seen:
                    seen.add(ключ)
                    out.append(ключ)
        return out

    @typhon_visible("Materials of the object: append(mat), pop(), clear(), values(), len().")
    @property
    def materials(self) -> "bpy_prop_collection":
        self.milieu.organism.stress(1)
        milieu = self.milieu
        узел = self._узел
        мир = self._мир()

        def все():
            return [(имя or "", _фасад_материала(milieu, имя) if имя else None)
                    for имя in _слоты_узла(мир, узел)]

        def добавить(mat):
            if mat is not None and not isinstance(mat, Material):
                _не_тот_тип("materials.append takes a material from bpy.data.materials")
            слоты = [*_слоты_узла(мир, узел), mat._имя if mat is not None else None]
            _назначить_материалы(milieu, узел, слоты=слоты)

        def убрать(mat):
            слоты = list(_слоты_узла(мир, узел))
            if mat is not None and isinstance(mat, Material) and mat._имя in слоты:
                слоты.remove(mat._имя)
            elif слоты:
                слоты.pop()
            _назначить_материалы(milieu, узел, слоты=слоты)
        к = _коллекция(milieu, все, remove=убрать, link=добавить)
        return к

    @typhon_visible(
        "Build the mesh from lists: vertices [(x, y, z)…], edges [] and faces [(0, 1, 2, "
        "3)…] (indices, counter-clockwise from outside), as Blender's from_pydata.")
    def from_pydata(self, vertices: list, edges: list, faces: list, shade_flat: bool = True) -> None:
        self.milieu.organism.stress(1)
        if not isinstance(vertices, (list, tuple)) or not isinstance(faces, (list, tuple)):
            _не_тот_тип("from_pydata takes lists: vertices, edges, faces")
        позиции = []
        for v in vertices:
            позиции.extend(_к_вектору(v, "vertex"))
        n = len(vertices)
        грани = []
        for f in faces:
            if not isinstance(f, (list, tuple)) or len(f) < 3:
                _отказ("each face is a list of 3 or more vertex indices")
            ff = [_целое(i, "face index") for i in f]
            if any(i < 0 or i >= n for i in ff):
                _отказ("a face uses a vertex index out of range (0..%d)" % (n - 1))
            грани.append(ff)
        мир = self._мир()
        узел = self._узел

        def собрать():
            if not грани:
                if edges:
                    сегменты = []
                    for e in edges:
                        сегменты.extend((_целое(e[0], "edge"), _целое(e[1], "edge")))
                    узел.payload = _m.LineSet(_array.array("f", позиции),
                                              n, _array.array("I", сегменты),
                                              len(сегменты) // 2)
                else:
                    узел.payload = _m.PointSet(_array.array("f", позиции), n)
            else:
                маски = мир.сцена.h.alloc_array("I", len(грани), 0 if _флаг(shade_flat, "shade_flat") else 1)
                pm = _m.PolyMesh.from_faces(мир.сцена.h, позиции, n, грани, smoothing=маски)
                узел.payload = pm
            п = _поза(мир, узел)
            п.фикс = False
            п.применить(мир.сцена)
        with мир.сцена.edit():
            _делать(self.milieu, собрать)

    @typhon_visible("Recalculate after editing (nothing to do here — kept for scripts).")
    def update(self, calc_edges: bool = False) -> None:
        self.milieu.organism.stress(1)

    @typhon_visible("Check the mesh (always valid here — kept for scripts).")
    def validate(self, verbose: bool = False) -> bool:
        self.milieu.organism.stress(1)
        return False

    @typhon_visible("Smooth shading of all faces, as Mesh.shade_smooth.")
    def shade_smooth(self) -> None:
        self.milieu.organism.stress(1)
        _сгладить(self.milieu, self._узел, 180.0)

    @typhon_visible("Flat shading of all faces, as Mesh.shade_flat.")
    def shade_flat(self) -> None:
        self.milieu.organism.stress(1)
        _сгладить(self.milieu, self._узел, 0.0)


def _сгладить(milieu, узел, угол):
    """Сглаживание (угол в градусах; 180 — всё гладко, 0 — плоско) — общей либой масок."""
    мир = _мир(milieu)
    рад = None if угол >= 180.0 else math.radians(угол)
    if not _делать(milieu, lambda: _блендер.smooth(мир.сцена, узел, рад)):
        мир.журнал.append('"%s": shading follows the surfaces of the part' % узел.name)


@typhon_type
class MeshVertex:
    """Вершина меша."""

    TYPHON_QUALNAME = "bpy.types.MeshVertex"

    TYPHON_DESCRIPTION = "A mesh vertex: .co (a Vector, read here), .index."

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._co = (0.0, 0.0, 0.0)
        self._индекс = 0

    @typhon_visible("Position of the vertex (object coordinates).")
    @property
    def co(self) -> "Vector":
        self.milieu.organism.stress(1)
        return Vector._из(self.milieu, self._co)

    @typhon_visible("Index of the vertex.")
    @property
    def index(self) -> int:
        self.milieu.organism.stress(1)
        return self._индекс


@typhon_type
class MeshPolygon:
    """Полигон меша."""

    TYPHON_QUALNAME = "bpy.types.MeshPolygon"

    TYPHON_DESCRIPTION = (
        "A polygon: .index, .normal, .center, .vertices, .material_index (writable — "
        "assigns the material slot), .select (writable — for edit-mode operators), "
        ".use_smooth, and .m3d_name — its short face name from the report and the picture.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._узел = None
        self._индекс = 0
        self._центр = (0.0, 0.0, 0.0)
        self._нормаль = (0.0, 0.0, 1.0)
        self._вершины = []
        self._имя = None
        self._материал = 0

    @typhon_visible("Index of the polygon.")
    @property
    def index(self) -> int:
        self.milieu.organism.stress(1)
        return self._индекс

    @typhon_visible("Normal of the polygon (object coordinates).")
    @property
    def normal(self) -> "Vector":
        self.milieu.organism.stress(1)
        return Vector._из(self.milieu, self._нормаль)

    @typhon_visible("Centre of the polygon (object coordinates).")
    @property
    def center(self) -> "Vector":
        self.milieu.organism.stress(1)
        return Vector._из(self.milieu, self._центр)

    @typhon_visible("Vertex indices of the polygon.")
    @property
    def vertices(self) -> list:
        self.milieu.organism.stress(1)
        return list(self._вершины)

    @typhon_visible("Short face name of the polygon — the name on the m3d.views() picture.")
    @property
    def m3d_name(self) -> str:
        self.milieu.organism.stress(1)
        return self._имя

    @typhon_visible("Material slot index of the polygon (writable).")
    @property
    def material_index(self) -> int:
        self.milieu.organism.stress(1)
        return self._материал

    @material_index.setter
    def material_index(self, v):
        self.milieu.organism.stress(1)
        k = _целое(v, "material_index")
        мир = _мир(self.milieu)
        узел = self._узел

        def назначить():
            pm = _в_редактируемый(мир, узел)
            pm.f_material[self._индекс] = k
            if "material_id" in pm.faces.keys():
                pm.faces.set(self._индекс, "material_id", k)
            pm.invalidate() if hasattr(pm, "invalidate") else None
            мир.сцена.set_transform(узел)
        _делать(self.milieu, назначить)
        self._материал = k
        _назначить_материалы(self.milieu, узел)

    @typhon_visible("Selected for edit-mode operators (writable).")
    @property
    def select(self) -> bool:
        self.milieu.organism.stress(1)
        с = _bpy(_мир(self.milieu))
        выбор = с.грани.get(self._узел.id)
        return выбор is None or self._индекс in выбор

    @select.setter
    def select(self, v):
        self.milieu.organism.stress(1)
        с = _bpy(_мир(self.milieu))
        выбор = с.грани.get(self._узел.id)
        if выбор is None:
            pm = _полимеш(self._узел)
            выбор = set(range(len(pm.f_half))) if pm is not None else set()
        if _флаг(v, "select"):
            выбор.add(self._индекс)
        else:
            выбор.discard(self._индекс)
        с.грани[self._узел.id] = выбор

    @typhon_visible("Read smoothing or set it on this editable polygon. Custom normals remain until reset.")
    @property
    def use_smooth(self) -> bool:
        self.milieu.organism.stress(1)
        pm = _полимеш(self._узел)
        if pm is None or self._индекс >= pm.face_count:
            _отказ("polygon changed. Read the current polygons again")
        return bool(pm.f_smoothing[self._индекс])

    @use_smooth.setter
    def use_smooth(self, v):
        self.milieu.organism.stress(1)
        enabled = _флаг(v, "use_smooth")
        world = _мир(self.milieu)
        node = self._узел
        if not isinstance(node.payload, _m.PolyMesh):
            _отказ("per-face shading needs editable polygons. Convert to PolyMesh first or shade the whole object")

        def assign():
            pm = node.payload
            if self._индекс >= pm.face_count:
                _отказ("polygon changed. Read the current polygons again")
            mask = (pm.f_smoothing[self._индекс] or 1) if enabled else 0
            pm.set_face_smoothing(self._индекс, mask, world.сцена.h)
            world.сцена.set_transform(node)
        with world.сцена.edit():
            _делать(self.milieu, assign)


def _в_редактируемый(мир, узел):
    """Узел → редактируемый PolyMesh (генератор схлопывается: событие collapsed)."""
    p = узел.payload
    if isinstance(p, _m.PolyMesh):
        return p
    if isinstance(p, (_m.CADBody, _m.ModifiedObject)):
        _отказ('"%s" has a modifier stack; apply it first: '
               'bpy.ops.object.convert(target="MESH")' % узел.name)
    мир.сцена.to_poly(узел)
    return узел.payload


@typhon_type
class VectorFont:
    """Ссылка на семейство в библиотеке шрифтов сцены."""

    TYPHON_QUALNAME = "bpy.types.VectorFont"
    TYPHON_DESCRIPTION = "An outline font. Assign it to a FONT object's data.font."

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._библиотека = None
        self._имя = None

    @typhon_visible("The family name in this scene.")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        return self._имя


def _ссылка_шрифта(milieu, библиотека, имя):
    шрифт = VectorFont(milieu)
    шрифт._библиотека = библиотека
    шрифт._имя = имя
    return шрифт


def _проверить_шрифт(сцена, библиотека, семейство, начертание):
    # До изменения объекта: построение отчёта тоже вычисляет геометрию текста.
    with сцена.edit():
        try:
            библиотека.face(семейство, начертание, сцена.h)
        except _m.UnsupportedError:
            _отказ("font family %r is unavailable; choose an installed family or 'sans' or 'serif'" % семейство)


@typhon_type
class BlendDataFonts:
    """bpy.data.fonts — явные файлы и семейства библиотеки сцены."""

    TYPHON_QUALNAME = "bpy.types.BlendDataFonts"
    TYPHON_DESCRIPTION = ("fonts.load(filepath) reads a font file; fonts['sans'] and fonts['serif'] "
                          "are built in. Lookup by installed family is also available.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("Load a readable TTF, OTF or collection (index selects its face). "
                    "The saved M3D includes the font data. An unreadable or unsupported file raises ValueError.")
    def load(self, filepath: str, index: int = 0) -> "VectorFont":
        сцена = _войти_bpy(self.milieu).сцена
        номер = _целое(index, "index")
        # Заряд чтения остаётся за байтами шрифта, которые хранит сцена до конца прогона.
        данные = _прочитать_файл(self.milieu, filepath, оставить_заряд=True)

        def загрузить():
            with сцена.edit():
                try:
                    return сцена.fonts.add_bytes(данные, номер, сцена.h)
                except (_m.DecodeError, _m.MalformedError, _m.UnsupportedError):
                    _отказ("cannot read face %d from %r; supply a valid outline font (TTF, OTF or collection)"
                           % (номер, filepath))
        try:
            имя = _делать(self.milieu, загрузить, менять=False)
        except BaseException:
            self.milieu.organism.release(len(данные))
            raise
        return _ссылка_шрифта(self.milieu, сцена.fonts, имя)

    @typhon_getitem
    def _по_имени(self, key):
        имя = _строка(key, "font family")
        сцена = _войти_bpy(self.milieu).сцена
        _делать(self.milieu, _проверить_шрифт, сцена, сцена.fonts, имя, "r", менять=False)
        return _ссылка_шрифта(self.milieu, сцена.fonts, имя)


@typhon_type
class TextCurve:
    """Данные текстового объекта (FONT)."""

    TYPHON_QUALNAME = "bpy.types.TextCurve"

    TYPHON_DESCRIPTION = ("Text data: body (the text), font (VectorFont), extrude (depth), size, "
                          "align_x ('LEFT', 'CENTER', 'RIGHT') — writable.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._узел = None

    def _текст(self):
        p = self._узел.payload
        if isinstance(p, _m.ModifiedObject):
            p = p.base
        return p

    def _правка(self, поле, значение):
        мир = _мир(self.milieu)
        t = self._текст()

        def правка():
            setattr(t, поле, значение)
            t.invalidate()
            мир.сцена.set_transform(self._узел)
        _делать(self.milieu, правка)

    @typhon_visible("Outline font. Assign bpy.data.fonts.load(path), bpy.data.fonts['sans'] or bpy.data.fonts['serif'].")
    @property
    def font(self) -> "VectorFont":
        self.milieu.organism.stress(1)
        текст = self._текст()
        return _ссылка_шрифта(self.milieu, текст.fonts, текст.family)

    @font.setter
    def font(self, значение):
        if not isinstance(значение, VectorFont):
            _не_тот_тип("font must come from bpy.data.fonts")
        текст = self._текст()
        if значение._библиотека is not текст.fonts:
            _отказ("this font belongs to another scene; load it in the current scene")
        сцена = _мир(self.milieu).сцена
        _делать(self.milieu, _проверить_шрифт, сцена, текст.fonts, значение._имя, текст.font, менять=False)
        self._правка("family", значение._имя)

    @typhon_visible("The text (writable).")
    @property
    def body(self) -> str:
        self.milieu.organism.stress(1)
        return self._текст().text

    @body.setter
    def body(self, v):
        self.milieu.organism.stress(1)
        self._правка("text", _строка(v, "body"))

    @typhon_visible("Extrusion depth (writable; Blender's extrude is half the depth).")
    @property
    def extrude(self) -> float:
        self.milieu.organism.stress(1)
        return self._текст().height / 2.0

    @extrude.setter
    def extrude(self, v):
        self.milieu.organism.stress(1)
        self._правка("height", max(1e-6, 2.0 * _число(v, "extrude")))

    @typhon_visible("Character size (writable).")
    @property
    def size(self) -> float:
        self.milieu.organism.stress(1)
        return self._текст().size

    @size.setter
    def size(self, v):
        self.milieu.organism.stress(1)
        self._правка("size", _число(v, "size"))

    @typhon_visible("Horizontal alignment (writable; 'LEFT', 'CENTER', 'RIGHT').")
    @property
    def align_x(self) -> str:
        self.milieu.organism.stress(1)
        return "LEFT"

    @align_x.setter
    def align_x(self, v):
        self.milieu.organism.stress(1)

    @typhon_visible("Materials of the text object: append(mat).")
    @property
    def materials(self) -> "bpy_prop_collection":
        self.milieu.organism.stress(1)
        м = Mesh(self.milieu)
        м._узел = self._узел
        return м.materials


# ═════════════════════════ bpy: модификаторы ═════════════════════════
#
# Стек Blender = стек micro3d узла. Генератор под стеком — `ModifiedObject` (база жива),
# CAD-деталь — `CADBody.stack` (фичи видны как модификаторы 'CAD_…'). BOOLEAN — особый:
# у micro3d нет булеан-модификатора меша, он применяется на modifier_apply (как и пишут
# скрипты: new → object → operation → modifier_apply).

_ТИПЫ_МОДИФИКАТОРОВ = ("BEVEL", "SIMPLE_DEFORM", "EDGE_SPLIT", "BOOLEAN", "SMOOTH_BY_ANGLE",
                       "WELD", "TRIANGULATE")
_CAD_ТИПЫ = {"SketchFeature": "CAD_SKETCH", "Extrude": "CAD_EXTRUDE", "Revolve": "CAD_REVOLVE",
             "Hole": "CAD_HOLE", "Chamfer": "CAD_CHAMFER", "Boolean": "CAD_BOOLEAN",
             "PlaneFeature": "CAD_PLANE", "AxisFeature": "CAD_AXIS", "PointFeature": "CAD_POINT",
             "ToBody": "CAD_TO_BODY", "ToPoly": "CAD_TO_MESH"}


_РЕЦЕПТЫ_МОДОВ = {
    "SUBSURF": "for a smooth surface use more segments (primitive_uv_sphere_add(segments=64, "
               "ring_count=32)) and obj.data.shade_smooth() or bpy.ops.object.shade_smooth()",
    "MULTIRES": "use more segments on the primitive and shade_smooth()",
    "SOLIDIFY": "give thickness with bpy.ops.mesh.extrude_region_shrink_fatten in edit mode, "
                "or model the wall as a separate object",
    "ARRAY": "copy the object with bpy.ops.object.duplicate_move(TRANSFORM_OT_translate="
             "{'value': (dx, dy, dz)}) in a loop",
    "MIRROR": "duplicate the object and set scale to -1 on the mirror axis",
    "DECIMATE": "add the primitive with fewer segments",
    "SCREW": "use bpy.ops.mesh.primitive_cylinder_add or a SIMPLE_DEFORM 'TWIST'",
    "WIREFRAME": "to see the faces use bpy.ops.m3d.views(mode='faces')",
    "DISPLACE": "use SIMPLE_DEFORM ('BEND', 'TWIST', 'TAPER') for shape changes",
    "CURVE": "use SIMPLE_DEFORM with deform_method='BEND'",
    "LATTICE": "use SIMPLE_DEFORM ('BEND', 'TWIST', 'TAPER')",
    "REMESH": "add the primitive with the segments you need",
    "SKIN": "build the shape from cylinders and spheres",
}


def _стек_узла(узел):
    p = узел.payload
    if isinstance(p, (_m.CADBody, _m.ModifiedObject)):
        return p.stack
    if isinstance(p, _m.MultiObject):
        for тело in p.bodies:
            if isinstance(тело, _m.CADBody):
                return тело.stack
    return None


def _модификаторы(milieu, узел):
    мир = _мир(milieu)
    с = _bpy(мир)

    def все():
        out = []
        стек = _стек_узла(узел) or []
        for i, элемент in enumerate(стек):
            м = Modifier(milieu)
            м._узел = узел
            м._элемент = элемент
            out.append((_имя_модификатора(элемент, i, стек), м))
        for д in с.доп_моды.get(узел.id, []):
            м = Modifier(milieu)
            м._узел = узел
            м._доп = д
            out.append((д["name"], м))
        return out

    def новый(name="Modifier", type=None):
        if type is None:
            _отказ("modifiers.new needs a type, such as type='BEVEL'")
        return _новый_модификатор(milieu, узел, _строка(name, "name"), _строка(type, "type"))

    def убрать(mod):
        if not isinstance(mod, Modifier):
            _не_тот_тип("remove takes a modifier")
        mod._убрать()
    return _коллекция(milieu, все, new=новый, remove=убрать)


_ИМЕНА_МОДОВ = {}


def _имя_модификатора(элемент, i, стек=None):
    """Имя, данное скриптом (modifiers.new(name, …)), иначе имя Blender по порядку стека
    (общая либа масок: 'Bevel', 'Bevel.001'…) — то же видят тулы модуля."""
    имя = _ИМЕНА_МОДОВ.get(id(элемент))
    if имя and имя[0] is элемент:
        return имя[1]
    if стек is not None and элемент in стек:
        return _блендер.modifier_names(стек)[стек.index(элемент)]
    return type(элемент).__name__


def _новый_модификатор(milieu, узел, имя, тип):
    мир = _мир(milieu)
    с = _bpy(мир)
    if тип in _РЕЦЕПТЫ_МОДОВ:
        _отказ("modifier type %r is not available here; %s" % (тип, _РЕЦЕПТЫ_МОДОВ[тип]))
    if тип not in _ТИПЫ_МОДИФИКАТОРОВ:
        _отказ("modifier type %r is not available here; types: %s" % (
            тип, ", ".join(_ТИПЫ_МОДИФИКАТОРОВ)))
    if тип in ("BOOLEAN", "WELD", "TRIANGULATE"):
        д = {"name": имя, "type": тип, "object": None, "operation": "DIFFERENCE",
             "merge_threshold": 0.001, "show_viewport": True}
        с.доп_моды.setdefault(узел.id, []).append(д)
        м = Modifier(milieu)
        м._узел = узел
        м._доп = д
        return м
    # элемент по типу и умолчаниям Blender — общей либой масок (ось деформера — в осях
    # объекта Blender, как у тула add_modifier)
    элемент = _без_чужих_слов(_блендер.modifier_element, узел, тип)
    _ИМЕНА_МОДОВ[id(элемент)] = (элемент, имя)

    def добавить():
        мир.сцена.add_modifier(узел, элемент)
    _делать(milieu, добавить)
    м = Modifier(milieu)
    м._узел = узел
    м._элемент = элемент
    м._тип = тип
    if тип == "SIMPLE_DEFORM":
        м._deform = "TWIST"
    return м


@typhon_type
class Modifier:
    """Модификатор Blender — элемент стека узла."""

    TYPHON_QUALNAME = "bpy.types.Modifier"

    TYPHON_DESCRIPTION = (
        "A modifier: name, type, show_viewport / show_render (False switches it off, kept "
        "in the stack); BEVEL: width, angle_limit (radians), segments (1 here), "
        "limit_method; SIMPLE_DEFORM: deform_method ('BEND', 'TWIST', 'TAPER'), angle "
        "(radians), factor, deform_axis ('X', 'Y', 'Z'); EDGE_SPLIT / SMOOTH_BY_ANGLE: "
        "split_angle; BOOLEAN: object, operation ('DIFFERENCE', 'UNION', 'INTERSECT') — "
        "takes effect on bpy.ops.object.modifier_apply. CAD steps of a cq part show as "
        "'CAD_EXTRUDE', 'CAD_HOLE'…, with their parameters (depth, d…) writable — the part "
        "is rebuilt above them.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._узел = None
        self._элемент = None
        self._доп = None
        self._тип = None
        self._deform = None

    def _мир(self):
        return _мир(self.milieu)

    def _тип_blender(self):
        if self._доп is not None:
            return self._доп["type"]
        return _блендер.modifier_type(self._элемент)

    def _перестроить(self):
        мир = self._мир()
        узел = self._узел

        def перестроить():
            p = узел.payload
            if hasattr(p, "invalidate"):
                p.invalidate()
            if isinstance(p, _m.MultiObject):
                for тело in p.bodies:
                    if hasattr(тело, "invalidate"):
                        тело.invalidate()
            мир.сцена.set_transform(узел)
        _делать(self.milieu, перестроить)

    def _убрать(self):
        мир = self._мир()
        if self._доп is not None:
            _bpy(мир).доп_моды.get(self._узел.id, []).remove(self._доп)
            return
        стек = _стек_узла(self._узел)
        if стек is not None and self._элемент in стек:
            if type(self._элемент).__name__ in _CAD_ТИПЫ:
                _отказ("CAD steps are removed in the part's history; switch them off with "
                       "show_viewport = False")
            стек.remove(self._элемент)
            self._перестроить()

    @typhon_visible("Name of the modifier (writable).")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        if self._доп is not None:
            return self._доп["name"]
        return getattr(self._элемент, "name", None) or type(self._элемент).__name__

    @name.setter
    def name(self, v):
        self.milieu.organism.stress(1)
        if self._доп is not None:
            self._доп["name"] = _строка(v, "name")
        elif hasattr(self._элемент, "name"):
            self._элемент.name = _строка(v, "name")

    @typhon_visible("Type of the modifier: 'BEVEL', 'SIMPLE_DEFORM', 'EDGE_SPLIT', 'BOOLEAN' "
                    "or a CAD step 'CAD_EXTRUDE', 'CAD_HOLE'…")
    @property
    def type(self) -> str:
        self.milieu.organism.stress(1)
        return self._тип_blender()

    @typhon_visible("Shown in the viewport (writable: False switches the modifier off).")
    @property
    def show_viewport(self) -> bool:
        self.milieu.organism.stress(1)
        if self._доп is not None:
            return self._доп["show_viewport"]
        return getattr(self._элемент, "enabled", True)

    @show_viewport.setter
    def show_viewport(self, v):
        self.milieu.organism.stress(1)
        вкл = _флаг(v, "show_viewport")
        if self._доп is not None:
            self._доп["show_viewport"] = вкл
            return
        self._элемент.enabled = вкл
        self._перестроить()

    @typhon_visible("Used in renders (writable: the same switch as show_viewport here).")
    @property
    def show_render(self) -> bool:
        return self.show_viewport

    @show_render.setter
    def show_render(self, v):
        self.show_viewport = v

    # параметры — общий путь

    def _параметр(self, имя):
        self.milieu.organism.stress(1)
        э = self._элемент
        if self._доп is not None:
            if имя not in self._доп:
                _отказ("this modifier has no %r" % имя)
            return self._доп[имя]
        # параметры именами Blender — общей либой масок (те же у тула modifiers())
        п = _блендер.modifier_settings(self._узел, э)["params"]
        if имя == "split_angle" and "angle" in п:
            return п["angle"]
        if имя in п:
            return п[имя]
        if имя == "factor" and type(э).__name__ in ("Bend", "Twist"):
            return math.radians(45.0)
        if имя == "angle" and type(э).__name__ == "Taper":
            return math.radians(45.0)
        if hasattr(э, имя):
            return getattr(э, имя)
        _отказ("this modifier has no %r" % имя)

    def _поставить(self, имя, значение):
        self.milieu.organism.stress(1)
        э = self._элемент
        if self._доп is not None:
            if имя == "object":
                if значение is not None and not hasattr(значение, "_m3d_узел"):
                    _не_тот_тип("object takes a Blender object")
            self._доп[имя] = значение
            return
        тип = type(э).__name__
        if имя in ("offset_type", "profile", "harden_normals", "use_clamp_overlap"):
            return                                   # у Blender влияют на вид фаски; здесь — нет
        if (имя == "angle" and тип == "Taper") or (имя == "factor" and тип in ("Bend", "Twist")):
            return                                   # Blender держит оба; в деле — один
        # проверка и перевод именами Blender — общей либой масок (тот же код у тула
        # set_modifier); смена deform_method меняет элемент на месте в стеке
        нов = _без_чужих_слов(_блендер.set_modifier_element, self._узел, э, **{имя: значение})
        if нов is not э:
            if id(э) in _ИМЕНА_МОДОВ:
                _ИМЕНА_МОДОВ[id(нов)] = (нов, _ИМЕНА_МОДОВ[id(э)][1])
            self._элемент = нов
        self._перестроить()

    @typhon_visible("BEVEL: width of the bevel (writable).")
    @property
    def width(self) -> float:
        return self._параметр("width")

    @width.setter
    def width(self, v):
        self._поставить("width", v)

    @typhon_visible("BEVEL: angle limit in radians (writable).")
    @property
    def angle_limit(self) -> float:
        return self._параметр("angle_limit")

    @angle_limit.setter
    def angle_limit(self, v):
        self._поставить("angle_limit", v)

    @typhon_visible("BEVEL: number of segments (1 here; writable).")
    @property
    def segments(self) -> int:
        self.milieu.organism.stress(1)
        return 1

    @segments.setter
    def segments(self, v):
        self._поставить("segments", v)

    @typhon_visible("BEVEL: limit method (writable; 'ANGLE' is how it works here).")
    @property
    def limit_method(self) -> str:
        self.milieu.organism.stress(1)
        return "ANGLE"

    @limit_method.setter
    def limit_method(self, v):
        self._поставить("limit_method", v)

    @typhon_visible("SIMPLE_DEFORM: 'BEND', 'TWIST' or 'TAPER' (writable).")
    @property
    def deform_method(self) -> str:
        return self._параметр("deform_method")

    @deform_method.setter
    def deform_method(self, v):
        self._поставить("deform_method", v)

    @typhon_visible("SIMPLE_DEFORM: angle in radians (writable).")
    @property
    def angle(self) -> float:
        return self._параметр("angle")

    @angle.setter
    def angle(self, v):
        self._поставить("angle", v)

    @typhon_visible("SIMPLE_DEFORM TAPER: factor (writable).")
    @property
    def factor(self) -> float:
        return self._параметр("factor")

    @factor.setter
    def factor(self, v):
        self._поставить("factor", v)

    @typhon_visible("SIMPLE_DEFORM: axis 'X', 'Y' or 'Z' (writable).")
    @property
    def deform_axis(self) -> str:
        return self._параметр("deform_axis")

    @deform_axis.setter
    def deform_axis(self, v):
        self._поставить("deform_axis", v)

    @typhon_visible("EDGE_SPLIT / SMOOTH_BY_ANGLE: angle in radians (writable).")
    @property
    def split_angle(self) -> float:
        return self._параметр("split_angle")

    @split_angle.setter
    def split_angle(self, v):
        self._поставить("split_angle", v)

    @typhon_visible("BOOLEAN: the cutting object (writable).")
    @property
    def object(self) -> "Object":
        return self._параметр("object")

    @object.setter
    def object(self, v):
        self._поставить("object", v)

    @typhon_visible("BOOLEAN: 'DIFFERENCE', 'UNION' or 'INTERSECT' (writable).")
    @property
    def operation(self) -> str:
        return self._параметр("operation")

    @operation.setter
    def operation(self, v):
        if v not in ("DIFFERENCE", "UNION", "INTERSECT"):
            _отказ("operation is 'DIFFERENCE', 'UNION' or 'INTERSECT'")
        self._поставить("operation", v)

    @typhon_visible("BOOLEAN solver (writable; one exact solver here).")
    @property
    def solver(self) -> str:
        self.milieu.organism.stress(1)
        return "EXACT"

    @solver.setter
    def solver(self, v):
        self.milieu.organism.stress(1)

    @typhon_visible("CAD step: depth of an extrude or a hole (writable; the part is rebuilt).")
    @property
    def depth(self) -> float:
        return self._параметр("depth")

    @depth.setter
    def depth(self, v):
        self._поставить("depth", v)

    @typhon_visible("CAD step: diameter of a hole or size of a chamfer (writable).")
    @property
    def d(self) -> float:
        return self._параметр("d")

    @d.setter
    def d(self, v):
        self._поставить("d", v)


# ═════════════════════════ bpy: ограничения ═════════════════════════

def _ограничения(milieu, узел):
    мир = _мир(milieu)
    с = _bpy(мир)
    с.ограничения = getattr(с, "ограничения", {})

    def все():
        return [(о._тип, о) for о in с.ограничения.get(узел.id, [])]

    def новый(type="TRACK_TO", name=None):
        if type not in ("TRACK_TO", "DAMPED_TRACK", "LOCKED_TRACK"):
            _отказ("constraints here: 'TRACK_TO', 'DAMPED_TRACK'")
        о = Constraint(milieu)
        о._узел = узел
        о._тип = type
        с.ограничения.setdefault(узел.id, []).append(о)
        return о

    def убрать(о):
        if о in с.ограничения.get(узел.id, []):
            с.ограничения[узел.id].remove(о)
            _делать(milieu, lambda: мир.сцена.clear_constraint(узел))
    return _коллекция(milieu, все, new=новый, remove=убрать)


@typhon_type
class Constraint:
    """Ограничение TRACK_TO."""

    TYPHON_QUALNAME = "bpy.types.Constraint"

    TYPHON_DESCRIPTION = ("A TRACK_TO constraint: target (an object, writable), track_axis "
                          "('TRACK_NEGATIVE_Z' for cameras and lights), up_axis ('UP_Y').")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._узел = None
        self._тип = "TRACK_TO"
        self._цель = None
        self.track = "TRACK_NEGATIVE_Z"
        self.up = "UP_Y"

    def _применить(self):
        if self._цель is None:
            return
        мир = _мир(self.milieu)
        узел = self._узел
        цель = _узел(мир, self._цель)
        # общей либой масок (тот же код у тула look_at): -Z/Y — живое ограничение, прочие
        # оси — разовый поворот на цель
        живое = self.track == "TRACK_NEGATIVE_Z" and self.up == "UP_Y"
        _делать(self.milieu, lambda: _блендер.look_at(мир.сцена, узел, цель, track=self.track,
                                                      up=self.up, live=живое))
        _освежить_позы(мир, [узел])
        if not живое:
            мир.объекты[узел.id].quat = _маски.euler_to_quat(мир.объекты[узел.id].rot)

    @typhon_visible("The object to look at (writable).")
    @property
    def target(self) -> "Object":
        self.milieu.organism.stress(1)
        return self._цель

    @target.setter
    def target(self, v):
        self.milieu.organism.stress(1)
        if v is not None and not hasattr(v, "_m3d_узел"):
            _не_тот_тип("target takes a Blender object")
        self._цель = v
        self._применить()

    @typhon_visible("Axis that points at the target (writable).")
    @property
    def track_axis(self) -> str:
        self.milieu.organism.stress(1)
        return self.track

    @track_axis.setter
    def track_axis(self, v):
        self.milieu.organism.stress(1)
        self.track = _строка(v, "track_axis")
        self._применить()

    @typhon_visible("Axis that stays up (writable).")
    @property
    def up_axis(self) -> str:
        self.milieu.organism.stress(1)
        return self.up

    @up_axis.setter
    def up_axis(self, v):
        self.milieu.organism.stress(1)
        self.up = _строка(v, "up_axis")
        self._применить()

    @typhon_visible("Type of the constraint.")
    @property
    def type(self) -> str:
        self.milieu.organism.stress(1)
        return self._тип


# ═════════════════════════ bpy: состояние маски ═════════════════════════

class _СостояниеBpy:
    """Всё, что Blender держит вне геометрии: данные (материалы, лампы, камеры, картинки),
    контекст (активный, выделенные, режим), настройки сцены и рендера."""

    def __init__(self):
        self.фасады = {}            # id узла → Object (одна личность у объекта)
        self.выделенные = []        # id узлов
        self.активный = None        # id узла
        self.режим = "OBJECT"
        self.грани = {}             # id узла → set(debug_id) выделенных граней | None = все
        self.материалы = {}         # имя → _МатериалBpy
        self.материалы_либы = {}    # id нативного материала → его запись фасада
        self.лампы = {}             # имя → _ДанныеЛампы
        self.камеры = {}            # имя → _ДанныеКамеры
        self.картинки = {}          # имя → _КартинкаBpy
        self.миры = {}              # имя → _МирBpy
        self.меши_узлов = {}        # id узла → имя данных меша
        self.слоты = {}             # id узла → [имя материала | None]
        self.назначения = {}        # id узла → материал, с которого прочитаны слоты
        self.камера_сцены = None    # id узла
        self.мир_сцены = None       # имя мира
        self.рендер = {
            "engine": "BLENDER_EEVEE_NEXT", "resolution_x": 1920, "resolution_y": 1080,
            "resolution_percentage": 100, "filepath": "/tmp/", "file_format": "PNG",
            "color_mode": "RGBA", "film_transparent": False, "use_freestyle": False,
            "line_thickness": 1.0, "cycles_samples": 4096, "cycles_seed": 0, "cycles_time_limit": 0.0,
            "cycles_max_bounces": 12, "cycles_denoise": True, "eevee_samples": 64,
            "use_bloom": False, "use_nodes": False, "m3d_mode": "SHADED",
            "m3d_renderer": None, "use_file_extension": True, "frame_current": 1,
            "shading_light": "STUDIO", "use_dof": None,
        }
        self.композитор = None      # _ДеревоBpy композитора
        self.последний_кадр = None  # кадр последнего рендера («Render Result»)
        self.проекции = {}          # id узла → проекция uv (box/cylinder/sphere)
        self.булеаны = {}           # id узла → [модификаторы BOOLEAN, ждущие применения]
        self.доп_моды = {}          # id узла → [описатели модификаторов без стека (BOOLEAN…)]
        self.стартовая = False
        self.dirty = set()          # имена материалов, ждущих обновления на узлах


def _bpy(мир):
    if мир.bpy is None:
        мир.bpy = _СостояниеBpy()
    return мир.bpy


def _назначить_камеру(мир, узел):
    """Обновить нативный выбор и выбор bpy внутри операции над сценой."""
    мир.сцена.set_active_camera(узел)
    _bpy(мир).камера_сцены = узел.id


def _стартовая_сцена(milieu, мир):
    """Сцена при первом обращении к bpy — как `blender -b`: куб 2 м, камера, лампа 1000 Вт.
    Если в сцене уже есть объекты (деталь из cq), стартовых объектов не добавляем."""
    с = _bpy(мир)
    if с.стартовая:
        return
    с.стартовая = True
    if мир.узлы():
        return
    мир.единицы_от("bpy")

    def создать():
        куб = _учесть(мир, _блендер.create_object(мир.сцена, "CUBE"))
        лампа_д = _ДанныеЛампы("Light", "POINT")
        лампа_д.energy = 1000.0
        с.лампы["Light"] = лампа_д
        лампа = _новый_объект_лампы(мир, "Light", лампа_д)
        _поставить_позу(мир, лампа, (4.0762, 1.0055, 5.9039),
                        (math.radians(37.26), math.radians(3.16), math.radians(106.94)))
        кам_д = _ДанныеКамеры("Camera")
        с.камеры["Camera"] = кам_д
        кам = _новый_объект_камеры(мир, "Camera", кам_д)
        _поставить_позу(мир, кам, (7.3589, -6.9258, 4.9583),
                        (math.radians(63.56), 0.0, math.radians(46.69)))
        _назначить_камеру(мир, кам)
        с.активный = куб.id
        с.выделенные = [куб.id]
    _делать(milieu, создать)


def _учесть(мир, узел):
    """Узел, созданный общей либой масок: поза — в кэш фасада, данные меша — в bpy.data."""
    мир.объекты[узел.id] = _Поза.read(узел)
    if _блендер.object_type(узел) not in ("LIGHT", "CAMERA", "EMPTY"):
        _bpy(мир).меши_узлов[узел.id] = узел.name
    return узел


def _освежить_позы(мир, узлы=None):
    """После действий общей либы масок (родитель, копия, объединение…) — позы фасада заново из
    узлов, с потомками."""
    живые = {nd.id: nd for nd in мир.узлы()}
    if узлы is None:
        ids = list(живые)
    else:
        ids = []
        for nd in узлы:
            if nd is not None and nd.id in живые:
                ids += [x.id for x in мир.сцена.iter_nodes(nd)]
    for nid in list(мир.объекты):
        if nid not in живые:
            del мир.объекты[nid]
    for nid in ids:
        мир.объекты[nid] = _Поза.read(живые[nid])


def _поставить_позу(мир, узел, location=None, rotation=None, scale=None):
    """Поза Blender узлу — общей либой масок, кэш фасада — заново."""
    _блендер.set_pose(мир.сцена, узел, location=location, rotation=rotation, scale=scale)
    мир.объекты[узел.id] = _Поза.read(узел)


# ═════════════════════════ bpy: данные ламп и камер ═════════════════════════

class _ДанныеЛампы(_блендер.LightData):
    """Блок данных лампы Blender (bpy.data.lights[имя]): настройки и перевод в лампу micro3d —
    общей либой масок (micro3d_masks.blender.LightData, тот же код у тулов модуля); здесь
    сверху только имя блока и его узлы."""

    def __init__(self, имя, тип="POINT"):
        super().__init__(тип)
        self.name = имя
        self.узлы = []

    @classmethod
    def из_либы(cls, имя, лампа, единица):
        д = cls(имя)
        for k, v in _блендер.LightData.from_lib(лампа, единица).as_dict().items():
            setattr(д, k, v)
        return д


def _новый_объект_лампы(мир, имя, данные, родитель=None):
    настройки = данные.as_dict()
    тип = настройки.pop("type")
    узел = _блендер.create_object(мир.сцена, "LIGHT", name=имя, parent=родитель,
                                  light_type=тип, **настройки)
    данные.узлы.append(узел.id)
    _bpy(мир).знаки_ламп = getattr(_bpy(мир), "знаки_ламп", {})
    _bpy(мир).знаки_ламп[узел.id] = данные.name
    _поза(мир, узел)
    return узел


def _обновить_лампу(мир, данные):
    for nid in list(данные.узлы):
        for nd in мир.узлы():
            if nd.id == nid:
                nd.payload = данные.to_lib(мир.сцена.unit)
                мир.сцена.set_transform(nd)


class _ДанныеКамеры(_блендер.CameraData):
    """Блок данных камеры Blender (bpy.data.cameras[имя]) — общей либой масок
    (micro3d_masks.blender.CameraData): угол по кадру `камера(аспект)`."""

    def __init__(self, имя):
        super().__init__("PERSP")
        self.name = имя
        self.узлы = []

    @classmethod
    def из_либы(cls, имя, камера, аспект=_блендер.DEFAULT_ASPECT):
        д = cls(имя)
        for k, v in _блендер.CameraData.from_lib(камера, аспект).as_dict().items():
            setattr(д, k, v)
        return д

    def камера(self, аспект=_блендер.DEFAULT_ASPECT):
        return self.to_lib(аспект)


def _новый_объект_камеры(мир, имя, данные, родитель=None):
    настройки = данные.as_dict()
    тип = настройки.pop("type")
    узел = _блендер.create_object(мир.сцена, "CAMERA", name=имя, parent=родитель,
                                  camera_type=тип, **настройки)
    данные.узлы.append(узел.id)
    с = _bpy(мир)
    с.знаки_камер = getattr(с, "знаки_камер", {})
    с.знаки_камер[узел.id] = данные.name
    _поза(мир, узел)
    return узел


# ═════════════════════════ bpy: объект ═════════════════════════

def _найти_узел(мир, nid):
    for nd in мир.узлы():
        if nd.id == nid:
            return nd
    return None


def _объект(milieu, узел):
    """Фасадный объект Blender для узла — один на узел (`obj is obj` верно)."""
    мир = _мир(milieu)
    с = _bpy(мир)
    о = с.фасады.get(узел.id)
    if о is None or о._узел is not узел:
        о = Object(milieu)
        о._узел = узел
        с.фасады[узел.id] = о
    return о


def _тип_объекта(узел):
    p = узел.payload
    if isinstance(p, _m.Light):
        return "LIGHT"
    if isinstance(p, _m.Camera):
        return "CAMERA"
    if isinstance(p, _m.Empty) or p is None:
        return "EMPTY"
    if isinstance(p, _m.Text):
        return "FONT"
    if isinstance(p, (_m.Spline, _m.Shape)):
        return "CURVE"
    return "MESH"


@typhon_type
class Object:
    """Объект Blender (bpy.types.Object) над узлом сцены."""

    TYPHON_QUALNAME = "bpy.types.Object"

    @typhon_repr
    def _repr(self):
        self.milieu.organism.stress(1)
        return "bpy.data.objects[%r]" % self.name

    TYPHON_RETURNABLE = staticmethod(_снимок_модели)
    TYPHON_DESCRIPTION = (
        "publish_result(obj) sends one live object as M3D with parent frames only. Children are "
        "excluded. Finish mesh edits and resolve pending modifiers. For external targets "
        "publish bpy.context.scene. "
        "A Blender object: name, type ('MESH', 'CURVE', 'LIGHT', 'CAMERA', 'EMPTY', 'FONT'), "
        "location, rotation_euler (radians), scale, dimensions — writable, also by "
        "component: obj.location.z = 1; data (mesh, light or camera data), modifiers, "
        "constraints, active_material, data.materials, parent, select_set(True), "
        "hide_render. Collections: obj.modifiers['Bevel'], for m in obj.modifiers. "
        "Extras: m3d_report(), m3d_params (live parameters of a primitive: radius, depth…).")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._узел = None

    def _мир(self):
        return _мир(self.milieu)

    def _m3d_узел(self):
        return self._живой()

    def _живой(self):
        узел = self._узел
        if узел is None:
            _отказ("this object was deleted")
        мир = self._мир()
        if узел not in мир.узлы():
            _отказ('the object "%s" was deleted' % узел.name)
        return узел

    def _поза(self):
        return _поза(self._мир(), self._живой())

    def _поставить(self, поле, значение):
        мир = self._мир()
        п = self._поза()

        def поставить():
            if поле == "loc":
                п.loc = _к_вектору(значение, "location")
            elif поле == "rot":
                e = _к_вектору(значение, "rotation_euler")
                if any(abs(a) > 2 * math.pi + 1e-9 for a in e):
                    мир.журнал.append('rotation of "%s" has angles above 2π — Blender angles '
                                      'are radians: math.radians(45)' % п.узел.name)
                п.rot = e
                п.quat = None
            elif поле == "scale":
                п.scale = _вектор_или_число(значение if not hasattr(значение, "_кортеж")
                                            else значение._кортеж(), "scale")
            elif поле == "quat":
                w, x, y, z = (значение._кортеж() if hasattr(значение, "_кортеж")
                              else _вектор(значение, "rotation_quaternion", 4))
                п.quat = _m.Quat(x, y, z, w)
            п.применить(мир.сцена)
        _делать(self.milieu, поставить)

    # ── имя и вид ──

    @typhon_visible("Name of the object (writable).")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        return self._живой().name

    @name.setter
    def name(self, значение):
        self.milieu.organism.stress(1)
        узел = self._живой()
        мир = self._мир()
        новое = _строка(значение, "name")
        if новое != узел.name:
            узел.name = мир.имя(новое)

    @typhon_visible("Kind of object: 'MESH', 'LIGHT', 'CAMERA', 'EMPTY', 'FONT' or 'CURVE'.")
    @property
    def type(self) -> str:
        self.milieu.organism.stress(1)
        return _тип_объекта(self._живой())

    # ── поза ──

    @typhon_visible("Position (writable): obj.location = (1, 2, 0) or obj.location.z = 1.")
    @property
    def location(self) -> "Vector":
        self.milieu.organism.stress(1)
        return _vec_obj(self.milieu, self._поза().loc, lambda v: self._поставить("loc", v))

    @location.setter
    def location(self, v):
        self.milieu.organism.stress(1)
        self._поставить("loc", v)

    @typhon_visible("Rotation in RADIANS, XYZ (writable): obj.rotation_euler = (0, 0, "
                    "math.radians(45)) or obj.rotation_euler.z = 1.2.")
    @property
    def rotation_euler(self) -> "Euler":
        self.milieu.organism.stress(1)
        п = self._поза()
        e = п.rot if п.quat is None else _эйлер_из_кватерниона(п.quat)
        return Euler._из(self.milieu, e, lambda v: self._поставить("rot", v))

    @rotation_euler.setter
    def rotation_euler(self, v):
        self.milieu.organism.stress(1)
        self._поставить("rot", v)

    @typhon_visible("Rotation as a quaternion (w, x, y, z), writable.")
    @property
    def rotation_quaternion(self) -> "Quaternion":
        self.milieu.organism.stress(1)
        return Quaternion._из(self.milieu, self._поза().поворот_маски())

    @rotation_quaternion.setter
    def rotation_quaternion(self, v):
        self.milieu.organism.stress(1)
        self._поставить("quat", v)

    @typhon_visible("Rotation mode, 'XYZ' (writable; 'QUATERNION' uses rotation_quaternion).")
    @property
    def rotation_mode(self) -> str:
        self.milieu.organism.stress(1)
        return "QUATERNION" if self._поза().quat is not None else "XYZ"

    @rotation_mode.setter
    def rotation_mode(self, v):
        self.milieu.organism.stress(1)
        if v not in ("XYZ", "QUATERNION"):
            _отказ("rotation_mode is 'XYZ' or 'QUATERNION' in ThreeD")
        п = self._поза()
        if v == "QUATERNION":
            п.quat = п.поворот_маски()
        elif п.quat is not None:
            п.rot = _эйлер_из_кватерниона(п.quat)
            п.quat = None

    @typhon_visible("Scale per axis (writable): obj.scale = (1, 1, 2).")
    @property
    def scale(self) -> "Vector":
        self.milieu.organism.stress(1)
        return _vec_obj(self.milieu, self._поза().scale, lambda v: self._поставить("scale", v))

    @scale.setter
    def scale(self, v):
        self.milieu.organism.stress(1)
        self._поставить("scale", v)

    @typhon_visible("Size of the object's box in world units (writable — sets the scale).")
    @property
    def dimensions(self) -> "Vector":
        self.milieu.organism.stress(1)
        lo, hi = self._габарит_локальный()
        s = self._поза().scale
        d = tuple(abs((hi[i] - lo[i]) * s[i]) for i in range(3))
        return _vec_obj(self.milieu, d, lambda v: self._размер(v))

    @dimensions.setter
    def dimensions(self, v):
        self.milieu.organism.stress(1)
        self._размер(v)

    def _габарит_локальный(self):
        узел = self._живой()
        мир = self._мир()

        def взять():
            if not hasattr(узел.payload, "bounds_local"):
                return None
            with мир.сцена.edit():
                return узел.payload.bounds_local(мир.сцена.h)
        bb = _делать(self.milieu, взять, менять=False)
        if bb is None:
            return (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
        if len(bb) == 6:
            bb = (bb[:3], bb[3:])
        lo, hi = _v3(bb[0]), _v3(bb[1])
        if self._поза().фикс:
            a, b = _маски.generator_to_mask(lo), _маски.generator_to_mask(hi)
            lo, hi = tuple(map(min, a, b)), tuple(map(max, a, b))
        return lo, hi

    def _размер(self, v):
        цель = _к_вектору(v, "dimensions")
        lo, hi = self._габарит_локальный()
        s = []
        for i in range(3):
            размер = hi[i] - lo[i]
            s.append(цель[i] / размер if размер > 1e-12 else 1.0)
        self._поставить("scale", tuple(s))

    @typhon_visible("Parent object (writable; None to unparent).")
    @property
    def parent(self) -> "Object":
        self.milieu.organism.stress(1)
        узел = self._живой()
        мир = self._мир()
        if узел.parent is None or узел.parent is мир.контейнер:
            return None
        return _объект(self.milieu, узел.parent)

    @parent.setter
    def parent(self, v):
        self.milieu.organism.stress(1)
        мир = self._мир()
        узел = self._живой()
        цель = None if v is None else _узел(мир, v)
        # как obj.parent = p в Blender: локальная поза остаётся (общая либа масок)
        _делать(self.milieu, lambda: _блендер.set_parent(мир.сцена, узел, цель))
        _освежить_позы(мир, [узел])

    @typhon_visible("Child objects as a list.")
    @property
    def children(self) -> list:
        self.milieu.organism.stress(1)
        return [_объект(self.milieu, c) for c in self._живой().children]

    @typhon_visible("The object's world Matrix (read-only property). Use "
                    "obj.matrix_world @ mathutils.Vector(coords) to transform a local point.")
    @property
    def matrix_world(self) -> "Matrix":
        self.milieu.organism.stress(1)
        # Из поз Blender (location, поворот, scale) от контейнера до узла — общей либой масок:
        # у генераторов в узле стоит поправка осей, Blender её не знает.
        мир = self._мир()
        return Matrix._из(self.milieu, _блендер.world_matrix(мир.сцена, self._живой()))

    # ── данные ──

    @typhon_visible("The object's data: mesh data (vertices, polygons, materials, "
                    "from_pydata), light data (energy, color…), camera data (lens…) or text "
                    "data (body, extrude, size).")
    @property
    def data(self) -> Union["Mesh", "Light", "Camera", "TextCurve", None]:
        self.milieu.organism.stress(1)
        return _данные_объекта(self.milieu, self._живой())

    @typhon_visible("Modifier stack: obj.modifiers.new(name, type='BEVEL'), .get(name), "
                    ".values(), .remove(mod). CAD steps of a part made with cq show here too.")
    @property
    def modifiers(self) -> "bpy_prop_collection":
        self.milieu.organism.stress(1)
        return _модификаторы(self.milieu, self._живой())

    @typhon_visible("Constraints: obj.constraints.new(type='TRACK_TO'), then .target = obj, "
                    ".track_axis = 'TRACK_NEGATIVE_Z', .up_axis = 'UP_Y'.")
    @property
    def constraints(self) -> "bpy_prop_collection":
        self.milieu.organism.stress(1)
        return _ограничения(self.milieu, self._живой())

    @typhon_visible("The first material of the object (writable).")
    @property
    def active_material(self) -> "Material":
        self.milieu.organism.stress(1)
        слоты = _слоты_узла(self._мир(), self._живой())
        for имя in слоты:
            if имя is not None:
                return _фасад_материала(self.milieu, имя)
        return None

    @active_material.setter
    def active_material(self, mat):
        self.milieu.organism.stress(1)
        if mat is not None and not isinstance(mat, Material):
            _не_тот_тип("active_material takes a material from bpy.data.materials")
        узел = self._живой()
        слоты = list(_слоты_узла(self._мир(), узел))
        имя = mat._имя if mat is not None else None
        if слоты:
            слоты[0] = имя
        elif имя is not None:
            слоты.append(имя)
        _назначить_материалы(self.milieu, узел, слоты=слоты)

    @typhon_visible("Material slots as a list; each has .material.")
    @property
    def material_slots(self) -> list:
        self.milieu.organism.stress(1)
        узел = self._живой()
        слоты = _слоты_узла(self._мир(), узел)
        out = []
        for i, имя in enumerate(слоты):
            сл = MaterialSlot(self.milieu)
            сл._узел = узел
            сл._индекс = i
            out.append(сл)
        return out

    # ── выделение и видимость ──

    @typhon_visible("Select or deselect the object, as Blender's select_set.")
    def select_set(self, state: bool, view_layer: object = None) -> None:
        self.milieu.organism.stress(1)
        с = _bpy(self._мир())
        nid = self._живой().id
        if _флаг(state, "state"):
            if nid not in с.выделенные:
                с.выделенные.append(nid)
        elif nid in с.выделенные:
            с.выделенные.remove(nid)

    @typhon_visible("Whether the object is selected.")
    def select_get(self, view_layer: object = None) -> bool:
        self.milieu.organism.stress(1)
        return self._живой().id in _bpy(self._мир()).выделенные

    @typhon_visible("Hide in renders (writable).")
    @property
    def hide_render(self) -> bool:
        self.milieu.organism.stress(1)
        return not self._живой().cast_shadows and False

    @hide_render.setter
    def hide_render(self, v):
        self.milieu.organism.stress(1)
        if _флаг(v, "hide_render"):
            _отказ("hiding an object from renders is not available here; delete it with "
                   "bpy.data.objects.remove(obj) or move it out of view")

    @typhon_visible("Hide in the viewport (writable; no effect on renders here).")
    @property
    def hide_viewport(self) -> bool:
        self.milieu.organism.stress(1)
        return False

    @hide_viewport.setter
    def hide_viewport(self, v):
        self.milieu.organism.stress(1)

    @typhon_visible("Hide in the viewport, as hide_set (no effect on renders here).")
    def hide_set(self, state: bool) -> None:
        self.milieu.organism.stress(1)

    @typhon_visible("Shadow catcher (writable): the object shows only the shadows it "
                    "receives, over the background.")
    @property
    def is_shadow_catcher(self) -> bool:
        self.milieu.organism.stress(1)
        return isinstance(self._живой().material, _m.MatteShadowMaterial)

    @is_shadow_catcher.setter
    def is_shadow_catcher(self, v):
        self.milieu.organism.stress(1)
        мир = self._мир()
        узел = self._живой()
        if _флаг(v, "is_shadow_catcher"):
            _делать(self.milieu, lambda: _блендер.set_shadow_catcher(мир.сцена, узел, True))
        else:
            _назначить_материалы(self.milieu, узел)

    @typhon_visible("Display type in the viewport (writable; renders are not affected).")
    @property
    def display_type(self) -> str:
        self.milieu.organism.stress(1)
        return "TEXTURED"

    @display_type.setter
    def display_type(self, v):
        self.milieu.organism.stress(1)

    @typhon_visible("The evaluated object (itself here), as evaluated_get(depsgraph).")
    def evaluated_get(self, depsgraph: object = None) -> "Object":
        self.milieu.organism.stress(1)
        return self

    @typhon_visible("Mesh data of the evaluated object, as to_mesh().")
    def to_mesh(self) -> "Mesh":
        self.milieu.organism.stress(1)
        return _данные_объекта(self.milieu, self._живой())

    # ── сверх Blender ──

    @typhon_visible(
        "+::live parameters of a primitive (radius, depth, width, "
        "segments…) — change them after creation, as in 3ds Max: obj.m3d_params.set(radius=2). "
        "get() lists them.")
    @property
    def m3d_params(self) -> "M3dParams":
        self.milieu.organism.stress(1)
        п = M3dParams(self.milieu)
        п._узел = self._живой()
        return п

    @typhon_visible("+::what the last actions did to faces, as "
                    "m3d.report().")
    def m3d_report(self) -> str:
        self.milieu.organism.stress(1)
        return M3dModule(self.milieu).report()

    @typhon_visible("+::face names of this object, as m3d.faces(obj).")
    def m3d_faces(self) -> list:
        self.milieu.organism.stress(1)
        return M3dModule(self.milieu).faces(self)


@typhon_type
class MaterialSlot:
    """Слот материала."""

    TYPHON_QUALNAME = "bpy.types.MaterialSlot"

    TYPHON_DESCRIPTION = "A material slot of an object: .material (writable), .name."

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._узел = None
        self._индекс = 0

    @typhon_visible("The material in this slot (writable).")
    @property
    def material(self) -> "Material":
        self.milieu.organism.stress(1)
        слоты = _слоты_узла(_мир(self.milieu), self._узел)
        имя = слоты[self._индекс] if self._индекс < len(слоты) else None
        return _фасад_материала(self.milieu, имя) if имя else None

    @material.setter
    def material(self, mat):
        self.milieu.organism.stress(1)
        if mat is not None and not isinstance(mat, Material):
            _не_тот_тип("material slot takes a material from bpy.data.materials or None")
        слоты = list(_слоты_узла(_мир(self.milieu), self._узел))
        while len(слоты) <= self._индекс:
            слоты.append(None)
        слоты[self._индекс] = mat._имя if isinstance(mat, Material) else None
        _назначить_материалы(self.milieu, self._узел, слоты=слоты)

    @typhon_visible("Name of the material in the slot.")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        слоты = _слоты_узла(_мир(self.milieu), self._узел)
        return (слоты[self._индекс] or "") if self._индекс < len(слоты) else ""


@typhon_type
class M3dParams:
    """Живые параметры генератора (сверх Blender)."""

    TYPHON_DESCRIPTION = ("Live parameters of a primitive object (obj.m3d_params): get() "
                          "lists them, set(radius=2, segments=48) changes and rebuilds.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._узел = None

    def _генератор(self):
        p = self._узел.payload
        if isinstance(p, _m.ModifiedObject):
            p = p.base
        if not isinstance(p, _m.GeneratedObject):
            _отказ("this object is not a live primitive any more (it was edited as a mesh "
                   "or converted)")
        return p

    @typhon_visible("The live parameters and their values, as a dict.")
    def get(self) -> dict:
        self.milieu.organism.stress(1)
        p = self._генератор()
        return {k: getattr(p, k) for k in getattr(p, "persist", ())
                if isinstance(getattr(p, k, None), (int, float, bool))}

    @typhon_visible("Change parameters and rebuild: set(radius=2, height=4, segments=48).")
    def set(self, **params) -> dict:
        self.milieu.organism.stress(1)
        p = self._генератор()
        мир = _мир(self.milieu)
        узел = self._узел

        if isinstance(p, _m.Text) and ("family" in params or "font" in params):
            _делать(self.milieu, _проверить_шрифт, мир.сцена, p.fonts, params.get("family", p.family),
                    params.get("font", p.font), менять=False)
        # имена micro3d и имена Blender, что были при создании — общей либой масок
        _делать(self.milieu, lambda: _блендер.set_params(мир.сцена, узел, **params))
        return self.get()


# ═════════════════════════ bpy: материалы, ноды, картинки, мир ═════════════════════════
#
# Дерево нод Blender собирается в материал micro3d (граф: константы, текстуры, проекции).
# Сокеты — имена Blender 4.x; старые имена моделей (Emission, Specular, Transmission,
# Subsurface, Clearcoat, Sheen) — тем же сокетом под вторым ключом (ресерч: модели пишут
# имена 3.x, в 4.x это KeyError).

_ОПИСАНИЯ_НОД = {
    "ShaderNodeBsdfPrincipled": ("Principled BSDF", {
        "Base Color": (0.8, 0.8, 0.8, 1.0), "Metallic": 0.0, "Roughness": 0.5, "IOR": 1.5,
        "Alpha": 1.0, "Normal": (0.0, 0.0, 0.0), "Subsurface Weight": 0.0,
        "Subsurface Radius": (1.0, 0.2, 0.1), "Subsurface Scale": 0.05,
        "Specular IOR Level": 0.5, "Specular Tint": (1.0, 1.0, 1.0, 1.0), "Anisotropic": 0.0,
        "Anisotropic Rotation": 0.0, "Tangent": (0.0, 0.0, 0.0), "Transmission Weight": 0.0,
        "Coat Weight": 0.0, "Coat Roughness": 0.03, "Coat IOR": 1.5,
        "Coat Tint": (1.0, 1.0, 1.0, 1.0), "Coat Normal": (0.0, 0.0, 0.0),
        "Sheen Weight": 0.0, "Sheen Roughness": 0.5, "Sheen Tint": (1.0, 1.0, 1.0, 1.0),
        "Emission Color": (1.0, 1.0, 1.0, 1.0), "Emission Strength": 0.0,
        "Thin Film Thickness": 0.0, "Thin Film IOR": 1.33,
    }, {"BSDF": None}),
    "ShaderNodeOutputMaterial": ("Material Output", {"Surface": None, "Volume": None,
                                                     "Displacement": (0.0, 0.0, 0.0)}, {}),
    "ShaderNodeEmission": ("Emission", {"Color": (1.0, 1.0, 1.0, 1.0), "Strength": 1.0},
                           {"Emission": None}),
    "ShaderNodeBsdfDiffuse": ("Diffuse BSDF", {"Color": (0.8, 0.8, 0.8, 1.0), "Roughness": 0.0,
                                               "Normal": (0.0, 0.0, 0.0)}, {"BSDF": None}),
    "ShaderNodeBsdfGlossy": ("Glossy BSDF", {"Color": (0.8, 0.8, 0.8, 1.0), "Roughness": 0.5,
                                             "Normal": (0.0, 0.0, 0.0)}, {"BSDF": None}),
    "ShaderNodeBsdfGlass": ("Glass BSDF", {"Color": (1.0, 1.0, 1.0, 1.0), "Roughness": 0.0,
                                           "IOR": 1.45, "Normal": (0.0, 0.0, 0.0)},
                            {"BSDF": None}),
    "ShaderNodeBsdfTransparent": ("Transparent BSDF", {"Color": (1.0, 1.0, 1.0, 1.0)},
                                  {"BSDF": None}),
    "ShaderNodeMixShader": ("Mix Shader", {"Fac": 0.5, "Shader": None, "Shader_001": None},
                            {"Shader": None}),
    "ShaderNodeHoldout": ("Holdout", {}, {"Holdout": None}),
    "ShaderNodeTexImage": ("Image Texture", {"Vector": None}, {"Color": None, "Alpha": None}),
    "ShaderNodeTexChecker": ("Checker Texture", {"Vector": None,
                                                 "Color1": (0.8, 0.8, 0.8, 1.0),
                                                 "Color2": (0.2, 0.2, 0.2, 1.0), "Scale": 5.0},
                             {"Color": None, "Fac": None}),
    "ShaderNodeTexNoise": ("Noise Texture", {"Vector": None, "W": 0.0, "Scale": 5.0,
                                             "Detail": 2.0, "Roughness": 0.5,
                                             "Lacunarity": 2.0, "Distortion": 0.0},
                           {"Fac": None, "Color": None}),
    "ShaderNodeTexGradient": ("Gradient Texture", {"Vector": None}, {"Color": None,
                                                                     "Fac": None}),
    "ShaderNodeTexCoord": ("Texture Coordinate", {}, {
        "Generated": None, "Normal": None, "UV": None, "Object": None, "Camera": None,
        "Window": None, "Reflection": None}),
    "ShaderNodeMapping": ("Mapping", {"Vector": None, "Location": (0.0, 0.0, 0.0),
                                      "Rotation": (0.0, 0.0, 0.0), "Scale": (1.0, 1.0, 1.0)},
                          {"Vector": None}),
    "ShaderNodeNormalMap": ("Normal Map", {"Strength": 1.0, "Color": (0.5, 0.5, 1.0, 1.0)},
                            {"Normal": None}),
    "ShaderNodeBump": ("Bump", {"Strength": 1.0, "Distance": 1.0, "Height": 1.0,
                                "Normal": (0.0, 0.0, 0.0)}, {"Normal": None}),
    "ShaderNodeValToRGB": ("Color Ramp", {"Fac": 0.5}, {"Color": None, "Alpha": None}),
    "ShaderNodeRGB": ("RGB", {}, {"Color": (0.5, 0.5, 0.5, 1.0)}),
    "ShaderNodeValue": ("Value", {}, {"Value": 0.5}),
    "ShaderNodeBlackbody": ("Blackbody", {"Temperature": 1500.0}, {"Color": None}),
    "ShaderNodeTexEnvironment": ("Environment Texture", {"Vector": None}, {"Color": None}),
    "ShaderNodeBackground": ("Background", {"Color": (0.05, 0.05, 0.05, 1.0),
                                            "Strength": 1.0}, {"Background": None}),
    "ShaderNodeOutputWorld": ("World Output", {"Surface": None, "Volume": None}, {}),
    "ShaderNodeTexSky": ("Sky Texture", {}, {"Color": None}),
}
_СТАРЫЕ_СОКЕТЫ = {
    "Emission": "Emission Color", "Specular": "Specular IOR Level",
    "Transmission": "Transmission Weight", "Subsurface": "Subsurface Weight",
    "Clearcoat": "Coat Weight", "Clearcoat Roughness": "Coat Roughness",
    "Sheen": "Sheen Weight", "Subsurface Color": "Base Color",
}
_ТИПЫ_НОД_ПО_ИМЕНИ = {d[0]: k for k, d in _ОПИСАНИЯ_НОД.items()}
_ТИПЫ_НОД_ПО_ИМЕНИ["ShaderNodeBsdfAnisotropic"] = "ShaderNodeBsdfGlossy"

# Public RNA types and socket order from Blender 4.2 (shader and compositor node declarations).
# Sockets outside the current micro3d translation keep their index and reject edits.
_ТИПЫ_BPY_НОД = {
    "ShaderNodeBsdfPrincipled": "BSDF_PRINCIPLED", "ShaderNodeBsdfDiffuse": "BSDF_DIFFUSE",
    "ShaderNodeBsdfGlossy": "BSDF_GLOSSY", "ShaderNodeBsdfGlass": "BSDF_GLASS",
    "ShaderNodeBsdfTransparent": "BSDF_TRANSPARENT", "ShaderNodeMixShader": "MIX_SHADER",
    "ShaderNodeOutputMaterial": "OUTPUT_MATERIAL", "ShaderNodeOutputWorld": "OUTPUT_WORLD",
    "ShaderNodeBackground": "BACKGROUND", "ShaderNodeEmission": "EMISSION", "ShaderNodeHoldout": "HOLDOUT",
    "ShaderNodeTexImage": "TEX_IMAGE", "ShaderNodeTexChecker": "TEX_CHECKER",
    "ShaderNodeTexNoise": "TEX_NOISE", "ShaderNodeTexGradient": "TEX_GRADIENT",
    "ShaderNodeTexEnvironment": "TEX_ENVIRONMENT", "ShaderNodeTexSky": "TEX_SKY",
    "ShaderNodeTexCoord": "TEX_COORD", "ShaderNodeMapping": "MAPPING", "ShaderNodeNormalMap": "NORMAL_MAP",
    "ShaderNodeBump": "BUMP", "ShaderNodeValToRGB": "VALTORGB", "ShaderNodeRGB": "RGB",
    "ShaderNodeValue": "VALUE", "ShaderNodeBlackbody": "BLACKBODY",
    "CompositorNodeRLayers": "R_LAYERS", "CompositorNodeComposite": "COMPOSITE",
    "CompositorNodeViewer": "VIEWER", "CompositorNodeGlare": "GLARE", "CompositorNodeDenoise": "DENOISE",
    "CompositorNodeLensdist": "LENSDIST", "CompositorNodeColorBalance": "COLORBALANCE",
    "CompositorNodeCurveRGB": "CURVE_RGB", "CompositorNodeHueSat": "HUE_SAT",
    "CompositorNodeBrightContrast": "BRIGHTCONTRAST", "CompositorNodeFilter": "FILTER",
    "CompositorNodeScale": "SCALE", "CompositorNodeExposure": "EXPOSURE", "CompositorNodeGamma": "GAMMA",
}
_ПОРЯДОК_ВХОДОВ = {
    "ShaderNodeBsdfPrincipled": (
        "Base Color", "Metallic", "Roughness", "IOR", "Alpha", "Normal", "Weight", "Subsurface Weight",
        "Subsurface Radius", "Subsurface Scale", "Subsurface IOR", "Subsurface Anisotropy",
        "Specular IOR Level", "Specular Tint", "Anisotropic", "Anisotropic Rotation", "Tangent",
        "Transmission Weight", "Coat Weight", "Coat Roughness", "Coat IOR", "Coat Tint", "Coat Normal",
        "Sheen Weight", "Sheen Roughness", "Sheen Tint", "Emission Color", "Emission Strength",
        "Thin Film Thickness", "Thin Film IOR",
    ),
    "ShaderNodeOutputMaterial": ("Surface", "Volume", "Displacement", "Thickness"),
    "ShaderNodeEmission": ("Color", "Strength", "Weight"),
    "ShaderNodeBsdfDiffuse": ("Color", "Roughness", "Normal", "Weight"),
    "ShaderNodeBsdfGlossy": ("Color", "Roughness", "Anisotropy", "Rotation", "Normal", "Tangent", "Weight"),
    "ShaderNodeBsdfGlass": ("Color", "Roughness", "IOR", "Normal", "Weight"),
    "ShaderNodeBsdfTransparent": ("Color", "Weight"),
    "ShaderNodeHoldout": ("Weight",),
    "ShaderNodeTexNoise": ("Vector", "W", "Scale", "Detail", "Roughness", "Lacunarity", "Offset", "Gain", "Distortion"),
    "ShaderNodeTexSky": ("Vector",),
    "ShaderNodeBackground": ("Color", "Strength", "Weight"),
    "CompositorNodeColorBalance": ("Fac", "Image"),
    "CompositorNodeCurveRGB": ("Fac", "Image", "Black Level", "White Level"),
    "CompositorNodeFilter": ("Fac", "Image"),
}
_ПОРЯДОК_ВЫХОДОВ = {
    "CompositorNodeViewer": (),
    "CompositorNodeRLayers": (
        "Image", "Alpha", "Depth", "Normal", "UV", "Vector", "Position", "Deprecated", "Deprecated_001",
        "Shadow", "AO", "Deprecated_002", "Deprecated_003", "Deprecated_004", "IndexOB", "IndexMA", "Mist",
        "Emit", "Env", "DiffDir", "DiffInd", "DiffCol", "GlossDir", "GlossInd", "GlossCol", "TransDir",
        "TransInd", "TransCol", "SubsurfaceDir", "SubsurfaceInd", "SubsurfaceCol",
    ),
}

# Defaults accepted by the current shader compiler. Inputs used only as links have their own rules.
_НЕ_НАСТРАИВАЮТСЯ = {
    "ShaderNodeBsdfPrincipled": frozenset(_ПОРЯДОК_ВХОДОВ["ShaderNodeBsdfPrincipled"]) - {
        "Base Color", "Metallic", "Roughness", "IOR", "Alpha", "Transmission Weight",
        "Emission Color", "Emission Strength",
    },
    "ShaderNodeBsdfDiffuse": {"Roughness", "Normal"},
    "ShaderNodeBsdfGlossy": {"Normal"},
    "ShaderNodeBsdfGlass": {"Normal"},
    "ShaderNodeBsdfTransparent": {"Color"},
    "ShaderNodeBump": {"Strength", "Distance", "Height", "Normal"},
    "ShaderNodeNormalMap": {"Color"},
    "ShaderNodeTexChecker": {"Vector"},
    "ShaderNodeTexGradient": {"Vector"},
    "ShaderNodeTexImage": {"Vector"},
    "ShaderNodeTexNoise": {"Vector", "W", "Roughness", "Lacunarity", "Distortion"},
    "ShaderNodeTexEnvironment": {"Vector"},
    "ShaderNodeMapping": {"Vector"},
    "CompositorNodeDenoise": {"Normal", "Albedo"},
    "CompositorNodeLensdist": {"Distortion"},
    "CompositorNodeHueSat": {"Hue", "Value", "Fac"},
    "CompositorNodeBrightContrast": {"Bright"},
    "CompositorNodeScale": {"Y"},
}

_ПОВЕРХНОСТНЫЕ_ШЕЙДЕРЫ = frozenset({
    "ShaderNodeBsdfPrincipled", "ShaderNodeBsdfDiffuse", "ShaderNodeBsdfGlossy",
    "ShaderNodeBsdfGlass", "ShaderNodeBsdfTransparent", "ShaderNodeEmission",
    "ShaderNodeHoldout", "ShaderNodeMixShader",
})
_ПРОЦЕДУРНЫЕ_ТЕКСТУРЫ = frozenset({
    "ShaderNodeTexChecker", "ShaderNodeTexNoise", "ShaderNodeTexGradient",
})
_ЦВЕТНЫЕ_ВЫХОДЫ = {
    "ShaderNodeRGB": {"Color"}, "ShaderNodeValue": {"Value"},
    "ShaderNodeBlackbody": {"Color"}, "ShaderNodeTexImage": {"Color"},
    "ShaderNodeTexEnvironment": {"Color"}, "ShaderNodeTexChecker": {"Color"},
    "ShaderNodeTexNoise": {"Color", "Fac"}, "ShaderNodeTexGradient": {"Color", "Fac"},
    "ShaderNodeValToRGB": {"Color"},
}
_ВХОДЫ_ЦВЕТА = {
    "ShaderNodeBsdfPrincipled": {"Base Color", "Metallic", "Roughness", "Emission Color"},
    "ShaderNodeBsdfDiffuse": {"Color"}, "ShaderNodeBsdfGlossy": {"Color"},
    "ShaderNodeBsdfGlass": {"Color"}, "ShaderNodeEmission": {"Color"},
    "ShaderNodeBackground": {"Color"},
}


def _можно_связать(дерево, вых, вх):
    источник, цель = вых.узел.тип, вх.узел.тип
    вход = вх.имя
    if дерево.вид == "compositor":
        return вых.имя == "Image" and вход == "Image"
    if вход == "Surface":
        if цель == "ShaderNodeOutputWorld":
            return источник == "ShaderNodeBackground"
        return цель == "ShaderNodeOutputMaterial" and источник in _ПОВЕРХНОСТНЫЕ_ШЕЙДЕРЫ
    if вход == "Vector" and цель in _ПРОЦЕДУРНЫЕ_ТЕКСТУРЫ | {"ShaderNodeTexImage", "ShaderNodeMapping"}:
        if источник == "ShaderNodeTexCoord":
            return вых.имя in {"Generated", "UV", "Object", "Window", "Normal"}
        return источник == "ShaderNodeMapping" and цель != "ShaderNodeMapping"
    if цель == "ShaderNodeMixShader":
        return источник == "ShaderNodeValue" if вход == "Fac" else источник in _ПОВЕРХНОСТНЫЕ_ШЕЙДЕРЫ
    if цель == "ShaderNodeValToRGB" and вход == "Fac":
        return источник in _ПРОЦЕДУРНЫЕ_ТЕКСТУРЫ and вых.имя == "Fac"
    if цель == "ShaderNodeNormalMap" and вход == "Color":
        return источник == "ShaderNodeTexImage" and вых.имя == "Color"
    if цель == "ShaderNodeBsdfPrincipled":
        if вход == "Normal":
            return источник == "ShaderNodeNormalMap"
        if вход == "Alpha":
            return источник == "ShaderNodeValue"
    if цель == "ShaderNodeBlackbody" and вход == "Temperature":
        return источник == "ShaderNodeValue"
    if цель == "ShaderNodeTexChecker" and вход in {"Color1", "Color2"}:
        return источник in {"ShaderNodeRGB", "ShaderNodeValue", "ShaderNodeBlackbody"}
    return вход in _ВХОДЫ_ЦВЕТА.get(цель, ()) and вых.имя in _ЦВЕТНЫЕ_ВЫХОДЫ.get(источник, ())


class _СокетBpy:
    def __init__(self, узел, имя, значение, выход=False, поддержан=True):
        self.узел = узел
        self.имя = имя
        self.значение = значение
        self.выход = выход
        self.поддержан = поддержан


class _УзелBpy:
    def __init__(self, тип, имя):
        self.тип = тип
        self.имя = имя
        опис = _ОПИСАНИЯ_НОД.get(тип)
        if опис is None:
            _отказ("node type %r is not available here; types: %s" % (
                тип, ", ".join(sorted(_ОПИСАНИЯ_НОД))))
        self.входы = {k: _СокетBpy(self, k, v) for k, v in опис[1].items()}
        self.выходы = {k: _СокетBpy(self, k, v, True) for k, v in опис[2].items()}
        self.location = (0.0, 0.0)
        self.свойства = {"image": None, "interpolation": "Linear", "extension": "REPEAT",
                         "projection": "FLAT", "gradient_type": "LINEAR",
                         "ramp": [(0.0, (0.0, 0.0, 0.0, 1.0)), (1.0, (1.0, 1.0, 1.0, 1.0))],
                         "blend_type": "MIX", "label": ""}


class _ДеревоBpy:
    def __init__(self, вид="material"):
        self.вид = вид
        self.узлы = []
        self.связи = []          # (сокет-выход, сокет-вход)

    def узел(self, имя):
        for у in self.узлы:
            if у.имя == имя:
                return у
        return None

    def новый(self, тип):
        имя_по_типу = _ОПИСАНИЯ_НОД.get(тип, (тип,))[0]
        имя = имя_по_типу
        k = 1
        while self.узел(имя) is not None:
            имя = "%s.%03d" % (имя_по_типу, k)
            k += 1
        у = _УзелBpy(тип, имя)
        self.узлы.append(у)
        return у

    def связать(self, выход, вход):
        self.связи = [с for с in self.связи if с[1] is not вход]
        self.связи.append((выход, вход))

    def источник(self, вход):
        for вых, вх in self.связи:
            if вх is вход:
                return вых
        return None


class _МатериалBpy:
    def __init__(self, имя):
        self.имя = имя
        self.use_nodes = False
        self.дерево = None
        self.diffuse_color = (0.8, 0.8, 0.8, 1.0)
        self.metallic = 0.0
        self.roughness = 0.4
        self.blend_method = "OPAQUE"
        self.собранный = None
        self.исходный = None

    def включить_ноды(self):
        if self.дерево is None:
            if self.исходный is not None:
                значения = _входы_нативного_материала(self.исходный)
            else:
                значения = {"Base Color": tuple(self.diffuse_color), "Metallic": self.metallic,
                            "Roughness": self.roughness}
            self.дерево = _ДеревоBpy()
            bsdf = self.дерево.новый("ShaderNodeBsdfPrincipled")
            for имя, значение in значения.items():
                bsdf.входы[имя].значение = значение
            вых = self.дерево.новый("ShaderNodeOutputMaterial")
            self.дерево.связать(bsdf.выходы["BSDF"], вых.входы["Surface"])
        self.use_nodes = True


def _фасад_материала(milieu, имя):
    мир = _мир(milieu)
    с = _bpy(мир)
    if имя not in с.материалы:
        return None
    ф = Material(milieu)
    ф._запись = с.материалы[имя]
    return ф


def _слоты_узла(мир, узел):
    """Rebuild the Blender slot view from the current native assignment when it changes."""
    с = _bpy(мир)
    if узел.id in с.назначения and с.назначения[узел.id] is узел.material:
        return с.слоты[узел.id]
    м = узел.material
    if isinstance(м, _m.MultiMaterial) and м.key == "material_id" and м.submaterials:
        материалы = м.submaterials
    else:
        материалы = () if м is None else (м,)
    слоты = []
    for материал in материалы:
        if материал is _m.DEFAULT_MATERIAL:
            слоты.append(None)
            continue
        запись = с.материалы_либы.get(id(материал))
        if запись is None or материал is not запись.собранный and материал is not запись.исходный:
            имя = _уникальное(с.материалы, материал.name or "Material")
            запись = _МатериалBpy(имя)
            запись.исходный = запись.собранный = материал
            запись.blend_method = {"MASK": "CLIP"}.get(материал.alpha_mode, материал.alpha_mode)
            с.материалы[имя] = запись
            с.материалы_либы[id(материал)] = запись
        слоты.append(запись.имя)
    с.назначения[узел.id] = м
    с.слоты[узел.id] = слоты
    return слоты


_ВХОДЫ_ПРЕСЕТА = {"base_color": "Base Color", "metallic": "Metallic", "roughness": "Roughness",
                   "ior": "IOR", "transmission": "Transmission Weight", "emissive": "Emission Color"}


def _входы_нативного_материала(материал):
    """Project a constant native standard material into an editable Principled node."""
    if not isinstance(материал, _m.StandardMaterial):
        _отказ("this native material has no editable Principled node; use its available properties "
               "or create a Blender material and assign it explicitly")
    параметры = материал.effective_params()
    цвет = параметры["base_color"]
    излучение = параметры["emissive"]
    числа = ("metallic", "roughness", "ior", "transmission")
    if (not isinstance(цвет, (list, tuple)) or not isinstance(излучение, (list, tuple))
            or any(type(v) not in (int, float) for v in (*цвет, *излучение))
            or any(параметры[k] is not None and type(параметры[k]) not in (int, float) for k in числа)
            or параметры["normal"] is not None):
        _отказ("the native material uses a graph or texture; edit its available scalar properties "
               "or create and assign a new Blender node material")
    входы = {имя: параметры[ключ] for ключ, имя in _ВХОДЫ_ПРЕСЕТА.items() if параметры[ключ] is not None}
    входы["Alpha"] = float(цвет[3]) if len(цвет) >= 4 else 1.0
    входы["Emission Strength"] = 1.0
    return входы


def _новый_материал(мир, имя):
    с = _bpy(мир)
    имя = _уникальное(с.материалы, имя or "Material")
    с.материалы[имя] = _МатериалBpy(имя)
    return имя


def _грязный(с, материал, собранный=None):
    старый = материал.собранный
    if старый is not материал.исходный and с.материалы_либы.get(id(старый)) is материал:
        del с.материалы_либы[id(старый)]
    материал.собранный = собранный
    if собранный is not None:
        с.материалы_либы[id(собранный)] = материал
    с.dirty.add(материал.имя)


def _назначить_материалы(milieu, узел, только_новые=False, слоты=None):
    """Слоты объекта → материал узла (один — StandardMaterial…, несколько — MultiMaterial
    по material_index полигонов)."""
    мир = _мир(milieu)
    с = _bpy(мир)
    слоты = с.слоты.get(узел.id, []) if слоты is None else слоты
    мат = [_собрать_материал(milieu, x) if x else None for x in слоты]
    if только_новые:
        # Пока дерево не изменилось, сборка возвращает тот же материал.
        # В многоматериале сравниваются ссылки в порядке слотов.
        текущий = узел.material
        if len(мат) == 1 and текущий is мат[0]:
            return
        if len(мат) > 1 and isinstance(текущий, _m.MultiMaterial) and текущий.name == "slots" \
                and текущий.key == "material_id" \
                and текущий.submaterials == [m if m is not None else _m.DEFAULT_MATERIAL for m in мат]:
            return

    def назначить():
        # слоты → материал узла — общей либой масок (тот же код у тула assign_materials)
        _блендер.assign_materials(мир.сцена, узел, мат)
    _делать(milieu, назначить)
    с.слоты[узел.id] = слоты
    с.назначения[узел.id] = узел.material


def _освежить_материалы(milieu):
    """Перед рендером, видами, экспортом: пересобрать изменённые материалы на их объектах."""
    мир = _мир(milieu)
    if мир.bpy is None:
        return
    с = мир.bpy
    if с.dirty:
        грязные = с.dirty.copy()
        for nid, слоты in list(с.слоты.items()):
            if any(x in грязные for x in слоты if x):
                узел = _найти_узел(мир, nid)
                if узел is not None and с.назначения.get(nid) is узел.material:
                    _назначить_материалы(milieu, узел, только_новые=True)
        с.dirty.difference_update(грязные)
    _освежить_мир(milieu)


# ── сборка дерева в материал micro3d ──

def _значение(дерево, сокет, milieu, ожидание="color"):
    """Значение входа: константа или текстура (если к нему подключена нода)."""
    if дерево is None:
        return сокет.значение
    ист = дерево.источник(сокет)
    if ист is None:
        return сокет.значение
    return _выход_ноды(дерево, ист, milieu, ожидание)


def _лин_цвет(c):
    if c is None:
        return (0.8, 0.8, 0.8)
    if isinstance(c, (int, float)):
        return (float(c),) * 3
    return tuple(float(x) for x in c[:3])


def _выход_ноды(дерево, выход, milieu, ожидание):
    у = выход.узел
    т = у.тип
    if т == "ShaderNodeRGB":
        return tuple(у.выходы["Color"].значение)
    if т == "ShaderNodeValue":
        return float(у.выходы["Value"].значение)
    if т == "ShaderNodeBlackbody":
        return _m.kelvin_rgb(float(_значение(дерево, у.входы["Temperature"], milieu, "value")))
    if т in ("ShaderNodeTexImage", "ShaderNodeTexEnvironment"):
        к = у.свойства["image"]
        if к is None:
            return (1.0, 0.0, 1.0)              # как Blender без картинки — пурпур
        отобр = _m.DirectionMap("latlong") if т == "ShaderNodeTexEnvironment" else _проекция(дерево, у)
        with _процесс(milieu) as h:
            return _m.ImageTexture(к.картинка(milieu), wrap="clamp" if у.свойства["extension"] in
                                   ("EXTEND", "CLIP") else "repeat",
                                   filter="nearest" if у.свойства["interpolation"] == "Closest"
                                   else "trilinear",
                                   colorspace="linear" if к.colorspace == "Non-Color" else None,
                                   mapping=отобр, h=h)
    if т == "ShaderNodeTexChecker":
        a = _лин_цвет(_значение(дерево, у.входы["Color1"], milieu))
        b = _лин_цвет(_значение(дерево, у.входы["Color2"], milieu))
        return _m.Checker(color_a=a, color_b=b, scale=float(у.входы["Scale"].значение),
                          mapping=_проекция(дерево, у))
    if т == "ShaderNodeTexNoise":
        return _m.Noise(scale=float(у.входы["Scale"].значение),
                        octaves=max(1, int(float(у.входы["Detail"].значение)) + 1),
                        mapping=_проекция(дерево, у))
    if т == "ShaderNodeTexGradient":
        return _m.Gradient(kind="radial" if у.свойства["gradient_type"] in
                           ("RADIAL", "SPHERICAL") else "linear",
                           mapping=_проекция(дерево, у))
    if т == "ShaderNodeValToRGB":
        ист = дерево.источник(у.входы["Fac"])
        стопы = у.свойства["ramp"]
        a = _лин_цвет(стопы[0][1])
        b = _лин_цвет(стопы[-1][1])
        if ист is not None and ист.узел.тип in ("ShaderNodeTexNoise", "ShaderNodeTexChecker",
                                                "ShaderNodeTexGradient"):
            исходная = _выход_ноды(дерево, ист, milieu, "color")
            исходная.color_a = a if hasattr(исходная, "color_a") else None
            try:
                return type(исходная)(**dict(_параметры_текстуры(исходная), color_a=a,
                                             color_b=b))
            except TypeError:
                return исходная
        return a
    if т == "ShaderNodeNormalMap":
        ист = дерево.источник(у.входы["Color"])
        if ист is not None and ист.узел.тип == "ShaderNodeTexImage":
            текстура = _выход_ноды(дерево, ист, milieu, "color")
            if isinstance(текстура, _m.ImageTexture):
                return ("normal", текстура, float(у.входы["Strength"].значение))
        return None
    return None


def _параметры_текстуры(т):
    if isinstance(т, _m.Noise):
        return {"scale": т.scale, "seed": getattr(т, "seed", 1), "octaves": getattr(т, "octaves", 1),
                "mapping": getattr(т, "mapping", None)}
    if isinstance(т, _m.Checker):
        return {"scale": т.scale, "mapping": getattr(т, "mapping", None)}
    if isinstance(т, _m.Gradient):
        return {"kind": т.kind, "scale": т.scale, "mapping": getattr(т, "mapping", None)}
    return {}


def _преобразование_проекции(м, размерность):
    """Сокеты Mapping задают поворот в радианах, проекции micro3d — в градусах или кватернионом."""
    if м is None:
        return {}
    углы = м.входы["Rotation"].значение
    кв = {
        "tiling": tuple(float(x) for x in м.входы["Scale"].значение[:размерность]),
        "offset": tuple(float(x) for x in м.входы["Location"].значение[:размерность]),
    }
    if размерность == 3:
        кв["rotation"] = _кватернион_из_эйлера(углы)
    elif углы and углы[2]:
        кв["rotation"] = math.degrees(float(углы[2]))
    return кв


def _проекция(дерево, у):
    """Вход Vector текстуры: Texture Coordinate / Mapping → проекция micro3d."""
    вход = у.входы.get("Vector")
    ист = дерево.источник(вход) if вход is not None else None
    м = None
    if ист is not None and ист.узел.тип == "ShaderNodeMapping":
        м = ист.узел
        ист = дерево.источник(м.входы["Vector"])
    вид = ист.имя if ист is not None else None
    картинка = у.тип == "ShaderNodeTexImage"
    коробка = картинка and у.свойства.get("projection") == "BOX"
    if дерево.вид == "world":
        if вид not in (None, "Generated", "Normal", "Window"):
            _отказ("World texture coordinates %r are not available here. Use Generated, Normal or Window." % вид)
        if коробка:
            _отказ("World image textures use a directional or screen projection (set projection to FLAT)")
        if вид != "Window":
            if картинка:
                return _m.DirectionMap("latlong", **_преобразование_проекции(м, 2))
            return _m.DirectionMap("direction", **_преобразование_проекции(м, 3))

    if коробка:
        тип = _m.BoxMap
    elif вид == "Window":
        тип = _m.ScreenMap
    elif вид in ("Object", "Generated") or (вид is None and not картинка):
        тип = _m.XYZMap
    else:
        тип = _m.UVMap
    return тип(**_преобразование_проекции(м, тип.dims))


def _собрать_материал(milieu, имя, *, запомнить=True):
    с = _bpy(_мир(milieu))
    з = с.материалы.get(имя)
    if з is None:
        return None
    if з.собранный is not None:
        return з.собранный
    if not з.use_nodes or з.дерево is None:
        if з.исходный is not None:
            мат = з.исходный
        else:
            мат = _без_чужих_слов(_блендер.principled_material, имя,
                                  base_color=_лин_цвет(з.diffuse_color), metallic=float(з.metallic),
                                  roughness=float(з.roughness), alpha=з.diffuse_color[3],
                                  alpha_mode=_РЕЖИМ_АЛЬФЫ.get(з.blend_method))
    else:
        дерево = з.дерево
        выход = None
        for у in дерево.узлы:
            if у.тип == "ShaderNodeOutputMaterial":
                выход = у
        корень = дерево.источник(выход.входы["Surface"]) if выход is not None else None
        мат = _материал_из_шейдера(дерево, корень.узел if корень is not None else None, имя,
                                   milieu, з)
    if запомнить:
        з.собранный = мат
        с.материалы_либы[id(мат)] = з
    return мат


def _материал_из_шейдера(дерево, у, имя, milieu, з):
    if у is None:
        return _m.StandardMaterial(имя, base_color=(0.0, 0.0, 0.0))
    т = у.тип
    if т == "ShaderNodeMixShader":
        значение = _значение(дерево, у.входы["Fac"], milieu, "value")
        if type(значение) not in (int, float):
            _отказ("Mix Shader in ThreeD needs a constant Fac; use a native material graph for texture-driven blending")
        fac = float(значение)
        if 0.0 < fac < 1.0:
            сообщение = "material %r: Mix Shader Fac=%.6g selects the nearest branch in ThreeD" % (имя, fac)
            _мир(milieu).журнал.append(сообщение)
        ключ = "Shader_001" if fac >= 0.5 else "Shader"
        ист = дерево.источник(у.входы[ключ])
        return _материал_из_шейдера(дерево, ист.узел if ист is not None else None, имя,
                                    milieu, з)
    # Шейдеры Blender → материал micro3d — общей либой масок (тот же код у тула
    # set_material): здесь только чтение дерева нод.
    Б = _блендер
    if т == "ShaderNodeHoldout":
        return Б.shadow_catcher_material(имя)
    if т == "ShaderNodeEmission":
        return _без_чужих_слов(Б.emission_material, имя,
                               color=_цвет_или_текстура(_значение(дерево, у.входы["Color"],
                                                                   milieu)),
                               strength=float(у.входы["Strength"].значение))
    if т == "ShaderNodeBsdfGlass":
        return _без_чужих_слов(Б.glass_material, имя,
                               color=_цвет_или_текстура(_значение(дерево, у.входы["Color"],
                                                                   milieu)),
                               ior=float(у.входы["IOR"].значение),
                               roughness=float(у.входы["Roughness"].значение))
    if т == "ShaderNodeBsdfTransparent":
        return Б.transparent_material(имя)
    if т == "ShaderNodeBsdfDiffuse":
        return _без_чужих_слов(Б.diffuse_material, имя, color=_цвет_или_текстура(
            _значение(дерево, у.входы["Color"], milieu)))
    if т == "ShaderNodeBsdfGlossy":
        return _без_чужих_слов(Б.glossy_material, имя, color=_цвет_или_текстура(
            _значение(дерево, у.входы["Color"], milieu)),
            roughness=float(у.входы["Roughness"].значение))
    if т != "ShaderNodeBsdfPrincipled":
        return _m.StandardMaterial(имя)
    вх = у.входы

    def число(x):
        return x if isinstance(x, _m.Texture) else float(x)
    альфа = _значение(дерево, вх["Alpha"], milieu, "value")
    нормаль = _значение(дерево, вх["Normal"], milieu, "normal")
    основа = з.исходный if isinstance(з.исходный, _m.StandardMaterial) else None
    пропускание = float(вх["Transmission Weight"].значение)
    результат = _без_чужих_слов(
        Б.principled_material, имя,
        base_color=_цвет_или_текстура(_значение(дерево, вх["Base Color"], milieu)),
        metallic=число(_значение(дерево, вх["Metallic"], milieu, "value")),
        roughness=число(_значение(дерево, вх["Roughness"], milieu, "value")),
        ior=float(вх["IOR"].значение),
        alpha=float(альфа) if isinstance(альфа, (int, float)) else 1.0,
        transmission=пропускание if основа is None else 0.0,
        emission_color=_цвет_или_текстура(_значение(дерево, вх["Emission Color"], milieu)),
        emission_strength=float(вх["Emission Strength"].значение),
        normal=_m.NormalMap(нормаль[1], strength=нормаль[2])
        if isinstance(нормаль, tuple) and нормаль and нормаль[0] == "normal" else None,
        alpha_mode=_РЕЖИМ_АЛЬФЫ.get(getattr(з, "blend_method", None)))
    if основа is not None:
        результат.base = основа.base
        результат.alpha_cutoff = основа.alpha_cutoff
        результат.double_sided = основа.double_sided
        результат.params["ior"] = float(вх["IOR"].значение)
        if пропускание != 0.0 or основа.effective_params()["transmission"] is not None:
            результат.params["transmission"] = пропускание
        if "thin_walled" in основа.params:
            результат.params["thin_walled"] = основа.params["thin_walled"]
    return результат


_РЕЖИМ_АЛЬФЫ = {"BLEND": "BLEND", "CLIP": "CLIP", "HASHED": "CLIP", "OPAQUE": None}


def _цвет_или_текстура(c):
    """Значение входа цвета: текстура как есть, иначе 3–4 числа (одно число — серый)."""
    if isinstance(c, _m.Texture):
        return c
    if c is None or isinstance(c, (int, float)):
        return _лин_цвет(c)
    return tuple(float(x) for x in c[:4])


# ── фасады материала и нод ──

@typhon_type
class Material:
    """Материал Blender."""

    TYPHON_QUALNAME = "bpy.types.Material"

    @typhon_repr
    def _repr(self):
        self.milieu.organism.stress(1)
        return "bpy.data.materials[%r]" % self.name

    TYPHON_DESCRIPTION = (
        "A Blender material: use_nodes (set True), node_tree (nodes, links), and without "
        "nodes diffuse_color (RGBA), metallic, roughness. The usual way: mat.use_nodes = "
        "True; bsdf = mat.node_tree.nodes.get('Principled BSDF'); "
        "bsdf.inputs['Base Color'].default_value = (r, g, b, 1). Old and new socket names "
        "both work ('Emission' and 'Emission Color').")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._запись = None

    @property
    def _имя(self):
        return self._з().имя

    def _з(self):
        з = self._запись
        if з is None or _bpy(_мир(self.milieu)).материалы.get(з.имя) is not з:
            _отказ("this material was removed")
        return з

    @typhon_visible("Name of the material (writable).")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        return self._имя

    @name.setter
    def name(self, v):
        self.milieu.organism.stress(1)
        с = _bpy(_мир(self.milieu))
        з = self._з()
        новое = _строка(v, "name")
        старое = з.имя
        if новое == старое:
            return
        новое = _уникальное(с.материалы, новое or "Material")
        del с.материалы[старое]
        з.имя = новое
        с.материалы[новое] = з
        for слоты in с.слоты.values():
            for i, x in enumerate(слоты):
                if x == старое:
                    слоты[i] = новое
        с.dirty.discard(старое)
        if з.исходный is not None:
            основа = з.исходный
            аргументы = _сохраняемые_аргументы(основа)[0]
            з.исходный = type(основа)(**dict(аргументы, name=новое))
        _грязный(с, з)

    @typhon_visible("Use the node tree (writable; True creates Principled BSDF and Material "
                    "Output, as Blender does).")
    @property
    def use_nodes(self) -> bool:
        self.milieu.organism.stress(1)
        return self._з().use_nodes

    @use_nodes.setter
    def use_nodes(self, v):
        self.milieu.organism.stress(1)
        з = self._з()
        if _флаг(v, "use_nodes"):
            з.включить_ноды()
        else:
            з.use_nodes = False
        _грязный(_bpy(_мир(self.milieu)), з)

    @typhon_visible("The node tree: nodes and links.")
    @property
    def node_tree(self) -> "NodeTree":
        self.milieu.organism.stress(1)
        з = self._з()
        if з.дерево is None:
            з.включить_ноды()
            з.use_nodes = False
        д = NodeTree(self.milieu)
        д._дерево = з.дерево
        д._владелец = ("material", з)
        return д

    def _простое(self, поле, значение=None, ставить=False):
        self.milieu.organism.stress(1)
        з = self._з()
        if з.исходный is not None and not з.use_nodes:
            материал = з.исходный
            if поле == "blend_method":
                if not ставить:
                    return з.blend_method
                if значение not in _РЕЖИМ_АЛЬФЫ:
                    _отказ("blend_method is OPAQUE, BLEND, HASHED or CLIP")
                замена = {"alpha_mode": _РЕЖИМ_АЛЬФЫ[значение] or "OPAQUE"}
            else:
                ключ = {"diffuse_color": "color" if isinstance(материал, _m.GlassMaterial) else "base_color",
                        "metallic": "metallic", "roughness": "roughness"}[поле]
                параметры = материал.effective_params()
                if ключ not in параметры:
                    _отказ("%s has no editable %s field" % (type(материал).__name__, поле))
                if not ставить:
                    значение = параметры[ключ]
                    if поле == "diffuse_color" and isinstance(значение, (tuple, list)):
                        return (*значение, 1.0) if len(значение) == 3 else значение
                    if type(значение) not in (int, float):
                        _отказ("%s is driven by a native graph or texture" % поле)
                    return значение
                замена = {ключ: значение[:3] if ключ == "color" else значение}
            аргументы = _сохраняемые_аргументы(материал)[0]
            з.исходный = type(материал)(**dict(аргументы, name=з.имя, **замена))
            setattr(з, поле, значение)
            _грязный(_bpy(_мир(self.milieu)), з, з.исходный)
            return None
        if ставить:
            setattr(з, поле, значение)
            if з.дерево is not None:
                bsdf = з.дерево.узел("Principled BSDF")
                if bsdf is not None:
                    ключ = {"diffuse_color": "Base Color", "metallic": "Metallic",
                            "roughness": "Roughness"}.get(поле)
                    if ключ:
                        bsdf.входы[ключ].значение = значение
                    if поле == "diffuse_color":
                        bsdf.входы["Alpha"].значение = значение[3]
            _грязный(_bpy(_мир(self.milieu)), з)
            return None
        if з.исходный is not None and з.дерево is not None and з.use_nodes and поле != "blend_method":
            bsdf = з.дерево.узел("Principled BSDF")
            if bsdf is not None:
                if поле == "diffuse_color":
                    return (*bsdf.входы["Base Color"].значение[:3], bsdf.входы["Alpha"].значение)
                return bsdf.входы[{"metallic": "Metallic", "roughness": "Roughness"}[поле]].значение
        return getattr(з, поле)

    @typhon_visible("Colour without nodes, RGBA (writable).")
    @property
    def diffuse_color(self) -> tuple:
        return tuple(self._простое("diffuse_color"))

    @diffuse_color.setter
    def diffuse_color(self, v):
        c = tuple(_число(x, "diffuse_color") for x in (list(v) + [1.0])[:4])
        self._простое("diffuse_color", c, True)

    @typhon_visible("Metallic without nodes (writable).")
    @property
    def metallic(self) -> float:
        return float(self._простое("metallic"))

    @metallic.setter
    def metallic(self, v):
        self._простое("metallic", _число(v, "metallic"), True)

    @typhon_visible("Roughness without nodes (writable).")
    @property
    def roughness(self) -> float:
        return float(self._простое("roughness"))

    @roughness.setter
    def roughness(self, v):
        self._простое("roughness", _число(v, "roughness"), True)

    @typhon_visible("Blend method (writable: 'OPAQUE', 'BLEND', 'HASHED', 'CLIP').")
    @property
    def blend_method(self) -> str:
        return self._простое("blend_method")

    @blend_method.setter
    def blend_method(self, v):
        self._простое("blend_method", _строка(v, "blend_method"), True)

    @typhon_visible("Shadow method (writable; kept for scripts).")
    @property
    def shadow_method(self) -> str:
        self.milieu.organism.stress(1)
        return "OPAQUE"

    @shadow_method.setter
    def shadow_method(self, v):
        self.milieu.organism.stress(1)


@typhon_type
class NodeTree:
    """Дерево нод материала, мира или композитора."""

    TYPHON_QUALNAME = "bpy.types.NodeTree"

    TYPHON_DESCRIPTION = ("A node tree: nodes (get, new(type), remove, values) and links "
                          "(new(output_socket, input_socket), remove, clear).")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._дерево = None
        self._владелец = None

    def _грязь(self):
        вид, владелец = self._владелец
        if вид == "material":
            с = _bpy(_мир(self.milieu))
            if с.материалы.get(владелец.имя) is владелец:
                _грязный(с, владелец)

    @typhon_visible("Nodes: .get('Principled BSDF'), .new('ShaderNodeTexImage'), .values().")
    @property
    def nodes(self) -> "bpy_prop_collection":
        self.milieu.organism.stress(1)
        milieu = self.milieu
        дерево = self._дерево
        владелец = self

        def все():
            return [(у.имя, _фасад_ноды(milieu, у, владелец)) for у in дерево.узлы]

        def новый(type=None, **_):
            if type is None:
                _отказ("nodes.new needs a type, such as 'ShaderNodeTexImage'")
            тип = _ТИПЫ_НОД_ПО_ИМЕНИ.get(type, type)
            if дерево.вид == "compositor":
                тип = _проверить_ноду_композитора(тип)
                у = _УзелКомпозитора(тип, дерево.имя_для(тип))
                дерево.узлы.append(у)
            else:
                if тип not in _ОПИСАНИЯ_НОД:
                    _отказ("unsupported shader node %r; available types: %s"
                           % (type, ", ".join(sorted(_ОПИСАНИЯ_НОД))))
                у = дерево.новый(тип)
            владелец._грязь()
            return _фасад_ноды(milieu, у, владелец)

        def убрать(нода):
            у = нода._у
            дерево.узлы = [x for x in дерево.узлы if x is not у]
            дерево.связи = [с for с in дерево.связи if с[0].узел is not у and с[1].узел is not у]
            владелец._грязь()

        def очистить_все():
            pass
        к = _коллекция(milieu, все, new=новый, remove=убрать)
        _ = очистить_все
        return к

    @typhon_visible("Links: .new(from_socket, to_socket), .remove(link), .clear().")
    @property
    def links(self) -> "bpy_prop_collection":
        self.milieu.organism.stress(1)
        milieu = self.milieu
        дерево = self._дерево
        владелец = self

        def все():
            out = []
            for вых, вх in дерево.связи:
                л = NodeLink(milieu)
                л._связь = (вых, вх)
                out.append(("%s → %s" % (вых.узел.имя, вх.узел.имя), л))
            return out

        def новый(output=None, input=None, verify_limits=True, **_):
            if not isinstance(output, NodeSocket) or not isinstance(input, NodeSocket):
                _не_тот_тип("links.new takes two sockets: node.outputs['Color'], "
                            "node.inputs['Base Color']")
            вых, вх = output._с, input._с
            if not вых.выход and вх.выход:
                вых, вх = вх, вых
            if not (вых.поддержан and вх.поддержан):
                с = вых if not вых.поддержан else вх
                _отказ("socket %r on %s is not supported for links in ThreeD" % (с.имя, с.узел.тип))
            if вых not in вых.узел.выходы.values() or вх not in вх.узел.входы.values():
                _отказ("links.new needs one output socket and one input socket")
            if вых.узел not in дерево.узлы or вх.узел not in дерево.узлы:
                _отказ("links.new needs sockets from this node tree")
            if not verify_limits:
                _отказ("links.new supports one link per input; leave verify_limits at its default")
            if not _можно_связать(дерево, вых, вх):
                _отказ("ThreeD cannot link %s.%s to %s.%s"
                       % (вых.узел.тип, вых.имя, вх.узел.тип, вх.имя))
            дерево.связать(вых, вх)
            владелец._грязь()
            л = NodeLink(milieu)
            л._связь = (вых, вх)
            return л

        def убрать(л):
            дерево.связи = [с for с in дерево.связи if с != л._связь]
            владелец._грязь()
        return _коллекция(milieu, все, new=новый, remove=убрать)


def _фасад_ноды(milieu, у, дерево_ф):
    н = Node(milieu)
    н._у = у
    н._дерево = дерево_ф
    return н


@typhon_type
class Node:
    """Нода дерева."""

    TYPHON_QUALNAME = "bpy.types.Node"

    TYPHON_DESCRIPTION = (
        "A node: name, type (e.g. 'BSDF_PRINCIPLED'), bl_idname (e.g. "
        "'ShaderNodeBsdfPrincipled'), inputs and outputs by Blender 4.2 index or name: "
        "node.inputs['Base Color'].default_value = (1, 0, 0, 1); location; image (Image "
        "Texture, Environment Texture), interpolation, extension, projection ('FLAT', "
        "'BOX'); color_ramp.elements for Color Ramp; gradient_type.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._у = None
        self._дерево = None

    def _сокеты(self, словарь, выход):
        порядок = (_ПОРЯДОК_ВЫХОДОВ if выход else _ПОРЯДОК_ВХОДОВ).get(self._у.тип, tuple(словарь))
        def все():
            out = []
            for имя in порядок:
                с = словарь.get(имя)
                if с is None:
                    с = _СокетBpy(self._у, имя, None, выход, поддержан=False)
                ф = NodeSocket(self.milieu)
                ф._с = с
                ф._дерево = self._дерево
                out.append((ф._название(), ф))
            return out
        коллекция = _коллекция(self.milieu, все)
        коллекция._печать = self._у.имя + (".outputs" if выход else ".inputs")
        индексы = {имя: i for i, имя in enumerate(порядок)}
        коллекция._псевдонимы = индексы
        if not выход:
            коллекция._псевдонимы.update({старое: индексы[новое] for старое, новое in _СТАРЫЕ_СОКЕТЫ.items()
                                         if новое in индексы and старое not in индексы})
        return коллекция

    @typhon_visible("Input sockets by Blender index or name, e.g. inputs['Roughness'].default_value.")
    @property
    def inputs(self) -> "bpy_prop_collection":
        self.milieu.organism.stress(1)
        return self._сокеты(self._у.входы, False)

    @typhon_visible("Output sockets by Blender index or name, e.g. outputs['Color'].")
    @property
    def outputs(self) -> "bpy_prop_collection":
        self.milieu.organism.stress(1)
        return self._сокеты(self._у.выходы, True)

    @typhon_visible("Name of the node (writable).")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        return self._у.имя

    @name.setter
    def name(self, v):
        self.milieu.organism.stress(1)
        self._у.имя = _строка(v, "name")

    @typhon_visible("Blender class identifier, such as 'ShaderNodeBsdfPrincipled'.")
    @property
    def bl_idname(self) -> str:
        self.milieu.organism.stress(1)
        return ("ShaderNodeBsdfAnisotropic" if self._у.тип == "ShaderNodeBsdfGlossy" else self._у.тип)

    @typhon_visible("Blender type enum, such as 'BSDF_PRINCIPLED' or 'BACKGROUND'.")
    @property
    def type(self) -> str:
        self.milieu.organism.stress(1)
        return _ТИПЫ_BPY_НОД[self._у.тип]

    @typhon_visible("Position in the node editor (writable; no effect on the result).")
    @property
    def location(self) -> tuple:
        self.milieu.organism.stress(1)
        return self._у.location

    @location.setter
    def location(self, v):
        self.milieu.organism.stress(1)
        self._у.location = tuple(v)[:2]

    def _свойство(self, имя, значение=None, ставить=False):
        self.milieu.organism.stress(1)
        if ставить:
            self._у.свойства[имя] = значение
            self._дерево._грязь()
            return None
        return self._у.свойства.get(имя)

    @typhon_visible("The picture of an Image Texture node (writable: bpy.data.images.load(...)).")
    @property
    def image(self) -> "Image":
        к = self._свойство("image")
        if к is None:
            return None
        ф = Image(self.milieu)
        ф._к = к
        return ф

    @image.setter
    def image(self, v):
        if v is not None and not isinstance(v, Image):
            _не_тот_тип("image takes bpy.data.images.load(path)")
        self._свойство("image", None if v is None else v._к, True)

    @typhon_visible("Interpolation of an Image Texture: 'Linear', 'Closest' (writable).")
    @property
    def interpolation(self) -> str:
        return self._свойство("interpolation")

    @interpolation.setter
    def interpolation(self, v):
        self._свойство("interpolation", _строка(v, "interpolation"), True)

    @typhon_visible("Extension of an Image Texture: 'REPEAT', 'EXTEND', 'CLIP' (writable).")
    @property
    def extension(self) -> str:
        return self._свойство("extension")

    @extension.setter
    def extension(self, v):
        self._свойство("extension", _строка(v, "extension"), True)

    @typhon_visible("Projection of an Image Texture: 'FLAT' (UV) or 'BOX' (writable).")
    @property
    def projection(self) -> str:
        return self._свойство("projection")

    @projection.setter
    def projection(self, v):
        self._свойство("projection", _строка(v, "projection"), True)

    @typhon_visible("Gradient type of a Gradient Texture: 'LINEAR', 'RADIAL' (writable).")
    @property
    def gradient_type(self) -> str:
        return self._свойство("gradient_type")

    @gradient_type.setter
    def gradient_type(self, v):
        self._свойство("gradient_type", _строка(v, "gradient_type"), True)

    @typhon_visible("Colour ramp of a Color Ramp node: .elements (a list of stops with "
                    ".position and .color, writable).")
    @property
    def color_ramp(self) -> "ColorRamp":
        self.milieu.organism.stress(1)
        р = ColorRamp(self.milieu)
        р._нода = self
        return р

    @typhon_visible("Label of the node (writable).")
    @property
    def label(self) -> str:
        return self._свойство("label")

    @label.setter
    def label(self, v):
        self._свойство("label", _строка(v, "label"), True)

    @typhon_visible("Blend type of a Mix node (writable).")
    @property
    def blend_type(self) -> str:
        return self._свойство("blend_type")

    @blend_type.setter
    def blend_type(self, v):
        self._свойство("blend_type", _строка(v, "blend_type"), True)

    # композитор: параметры нод — как свойства
    @typhon_visible("Compositor Glare: 'BLOOM', 'STREAKS', 'FOG_GLOW', 'SIMPLE_STAR' (writable).")
    @property
    def glare_type(self) -> str:
        return self._свойство("glare_type") or "STREAKS"

    @glare_type.setter
    def glare_type(self, v):
        self._свойство("glare_type", _строка(v, "glare_type"), True)

    @typhon_visible("Compositor Glare threshold (writable).")
    @property
    def threshold(self) -> float:
        return float(self._свойство("threshold") or 1.0)

    @threshold.setter
    def threshold(self, v):
        self._свойство("threshold", _число(v, "threshold"), True)

    @typhon_visible("Compositor Glare / Filter size or strength (writable).")
    @property
    def size(self) -> float:
        return float(self._свойство("size") or 8)

    @size.setter
    def size(self, v):
        self._свойство("size", _число(v, "size"), True)

    @typhon_visible("Compositor Filter type: 'SHARPEN', 'SOFTEN'… (writable).")
    @property
    def filter_type(self) -> str:
        return self._свойство("filter_type") or "SOFTEN"

    @filter_type.setter
    def filter_type(self, v):
        self._свойство("filter_type", _строка(v, "filter_type"), True)


@typhon_type
class ColorRamp:
    """color_ramp ноды Color Ramp."""

    TYPHON_QUALNAME = "bpy.types.ColorRamp"

    TYPHON_DESCRIPTION = ("A colour ramp: elements — a list of stops (.position, .color "
                          "writable); elements_new(position) adds a stop.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._нода = None

    @typhon_visible("The stops of the ramp as a list.")
    @property
    def elements(self) -> list:
        self.milieu.organism.stress(1)
        стопы = self._нода._у.свойства["ramp"]
        out = []
        for i in range(len(стопы)):
            э = ColorRampElement(self.milieu)
            э._нода = self._нода
            э._i = i
            out.append(э)
        return out


@typhon_type
class ColorRampElement:
    """Стоп цветовой рампы."""

    TYPHON_QUALNAME = "bpy.types.ColorRampElement"

    TYPHON_DESCRIPTION = "A colour ramp stop: position (0..1) and color (RGBA), writable."

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._нода = None
        self._i = 0

    @typhon_visible("Position of the stop from 0 to 1 (writable).")
    @property
    def position(self) -> float:
        self.milieu.organism.stress(1)
        return self._нода._у.свойства["ramp"][self._i][0]

    @position.setter
    def position(self, v):
        self.milieu.organism.stress(1)
        стопы = self._нода._у.свойства["ramp"]
        стопы[self._i] = (_число(v, "position"), стопы[self._i][1])
        self._нода._дерево._грязь()

    @typhon_visible("Colour of the stop, RGBA (writable).")
    @property
    def color(self) -> tuple:
        self.milieu.organism.stress(1)
        return tuple(self._нода._у.свойства["ramp"][self._i][1])

    @color.setter
    def color(self, v):
        self.milieu.organism.stress(1)
        стопы = self._нода._у.свойства["ramp"]
        стопы[self._i] = (стопы[self._i][0], tuple(_число(x, "color") for x in
                                                   (list(v) + [1.0])[:4]))
        self._нода._дерево._грязь()


@typhon_type
class NodeSocket:
    """Сокет ноды."""

    TYPHON_QUALNAME = "bpy.types.NodeSocket"

    TYPHON_DESCRIPTION = ("A node socket: default_value (writable: a number or an RGBA "
                          "tuple), name, is_linked.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._с = None
        self._дерево = None

    def _проверить(self, запись=False):
        с = self._с
        if not с.поддержан or (запись and not с.выход and с.имя in _НЕ_НАСТРАИВАЮТСЯ.get(с.узел.тип, ())):
            _отказ("socket %r on %s is not supported for this operation in ThreeD" % (с.имя, с.узел.тип))

    @typhon_visible("The default value of a supported socket (writable when the renderer uses it).")
    @property
    def default_value(self) -> _ЗНАЧЕНИЕ:
        self.milieu.organism.stress(1)
        self._проверить()
        v = self._с.значение
        return tuple(v) if isinstance(v, (list, tuple)) else v

    @default_value.setter
    def default_value(self, v):
        self.milieu.organism.stress(1)
        self._проверить(запись=True)
        if hasattr(v, "_кортеж"):
            v = v._кортеж()
        if isinstance(v, (list, tuple)):
            v = tuple(_число(x, self._с.имя) for x in v)
            стар = self._с.значение
            if isinstance(стар, tuple) and len(стар) == 4 and len(v) == 3:
                v = v + (1.0,)
        elif v is not None:
            v = _число(v, self._с.имя)
        прежнее = self._с.значение
        if прежнее is None:
            _отказ("socket %r on %s is assigned by links" % (self._с.имя, self._с.узел.тип))
        if isinstance(прежнее, tuple):
            if not isinstance(v, tuple) or len(прежнее) != len(v):
                _не_тот_тип("socket %r needs %d components" % (self._с.имя, len(прежнее)))
        elif not isinstance(v, (int, float)):
            _не_тот_тип("socket %r needs a number" % self._с.имя)
        self._с.значение = v
        self._дерево._грязь()

    def _название(self):
        if self._с.узел.тип == "ShaderNodeMixShader" and self._с.имя == "Shader_001":
            return "Shader"
        return self._с.имя

    @typhon_visible("Display name of the socket.")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        return self._название()

    @typhon_visible("Socket identifier. For same-named inputs, use the index or distinct identifier.")
    @property
    def identifier(self) -> str:
        self.milieu.organism.stress(1)
        return self._с.имя

    @typhon_visible("Whether something is linked to this socket.")
    @property
    def is_linked(self) -> bool:
        self.milieu.organism.stress(1)
        д = self._дерево._дерево
        return any(с[1] is self._с or с[0] is self._с for с in д.связи)


@typhon_type
class NodeLink:
    """Связь нод."""

    TYPHON_QUALNAME = "bpy.types.NodeLink"

    TYPHON_DESCRIPTION = "A link between two node sockets: from_node, to_node."

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._связь = None

    @typhon_visible("Name of the node the link comes from.")
    @property
    def from_node(self) -> str:
        self.milieu.organism.stress(1)
        return self._связь[0].узел.имя

    @typhon_visible("Name of the node the link goes to.")
    @property
    def to_node(self) -> str:
        self.milieu.organism.stress(1)
        return self._связь[1].узел.имя


# ── картинки ──

class _КартинкаBpy:
    def __init__(self, имя, путь=None, данные=None):
        self.имя = имя
        self.путь = путь
        self.данные = данные
        self.colorspace = "sRGB"
        self._картинка = None
        self.кадр = None             # для «Render Result»

    def картинка(self, milieu):
        if self._картинка is None:
            if _мир(milieu).съёмка:
                _отказ("Load each texture with bpy.data.images.load() before publishing.")
            if self.данные is None:
                self.данные = _прочитать_файл(milieu, self.путь)
            with _процесс(milieu) as h:
                self._картинка = _без_чужих_слов(_m.decode_image, self.данные, h=h)
        return self._картинка


@typhon_type
class Image:
    """Картинка Blender."""

    TYPHON_QUALNAME = "bpy.types.Image"

    @typhon_repr
    def _repr(self):
        self.milieu.organism.stress(1)
        return "bpy.data.images[%r]" % self.name

    TYPHON_RETURNABLE = staticmethod(_снимок_кадра)
    TYPHON_DESCRIPTION = (
        "publish_result(bpy.data.images['Render Result']) sends the last completed frame as PNG "
        "without rendering. For a texture, publish its original bytes explicitly. Use "
        "save_render for other formats. "
        "A Blender image (bpy.data.images.load(path)): name, filepath, size, "
        "colorspace_settings.name ('sRGB' or 'Non-Color' — use Non-Color for normal and "
        "roughness maps); 'Render Result' has save_render(filepath).")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._к = None

    @typhon_visible("Name of the image.")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        return self._к.имя

    @typhon_visible("File path of the image.")
    @property
    def filepath(self) -> str:
        self.milieu.organism.stress(1)
        return self._к.путь or ""

    @typhon_visible("Width and height as a tuple.")
    @property
    def size(self) -> tuple:
        self.milieu.organism.stress(1)
        if self._к.кадр is not None:
            return (self._к.кадр.width, self._к.кадр.height)
        к = self._к.картинка(self.milieu)
        return (к.width, к.height)

    @typhon_visible("Colour space settings: .name is 'sRGB' or 'Non-Color' (writable).")
    @property
    def colorspace_settings(self) -> "ColorManagedInputColorspaceSettings":
        self.milieu.organism.stress(1)
        ц = ColorManagedInputColorspaceSettings(self.milieu)
        ц._к = self._к
        return ц

    @typhon_visible("Save the last render (only for 'Render Result'): the extension picks "
                    ".png, .exr or .hdr.")
    def save_render(self, filepath: str, scene: object = None) -> None:
        self.milieu.organism.stress(1)
        if self._к.кадр is None:
            _отказ("only 'Render Result' after bpy.ops.render.render() can be saved this way")
        _сохранить_кадр(self.milieu, self._к.кадр, _строка(filepath, "filepath"))

    @typhon_visible("Save the image to its filepath (Render Result: same as save_render).")
    def save(self) -> None:
        self.milieu.organism.stress(1)
        if self._к.кадр is not None and self._к.путь:
            _сохранить_кадр(self.milieu, self._к.кадр, self._к.путь)


@typhon_type
class ColorManagedInputColorspaceSettings:
    """colorspace_settings."""

    TYPHON_QUALNAME = "bpy.types.ColorManagedInputColorspaceSettings"

    TYPHON_DESCRIPTION = "Colour space of an image: name — 'sRGB' or 'Non-Color' (writable)."

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._к = None

    @typhon_visible("Colour space name (writable): 'sRGB' or 'Non-Color'.")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        return self._к.colorspace

    @name.setter
    def name(self, v):
        self.milieu.organism.stress(1)
        self._к.colorspace = _строка(v, "name")
        с = _bpy(_мир(self.milieu))
        for материал in с.материалы.values():
            _грязный(с, материал)


# ── мир ──

class _МирBpy:
    def __init__(self, имя, по_умолчанию=False):
        self.имя = имя
        self.use_nodes = False
        self.color = _блендер.BLENDER_WORLD_COLOR
        self.дерево = None
        # мир, который Blender даёт сам (scene.world без worlds.new): пока его не меняли, он
        # не «задан» — светит лайтбокс (решение владельца 12.11, отличие от Blender)
        self.по_умолчанию = по_умолчанию

    def включить_ноды(self):
        if self.дерево is None:
            self.дерево = _ДеревоBpy("world")
            фон = self.дерево.новый("ShaderNodeBackground")
            фон.входы["Color"].значение = tuple(self.color) + (1.0,)
            вых = self.дерево.новый("ShaderNodeOutputWorld")
            self.дерево.связать(фон.выходы["Background"], вых.входы["Surface"])
        self.use_nodes = True


def _освежить_мир(milieu, сцена=None):
    мир = _мир(milieu)
    с = _bpy(мир)
    if с.мир_сцены is None:
        return
    w = с.миры.get(с.мир_сцены)
    if w is None:
        return
    if w.по_умолчанию and not w.use_nodes and tuple(w.color[:3]) == \
            tuple(_блендер.BLENDER_WORLD_COLOR):
        return                    # мир не задан — лайтбокс (как у тула clear_world)
    if сцена is not None:
        _применить_мир(сцена, w, not с.рендер.get("film_transparent", False), milieu)
        return
    _делать(milieu, _применить_мир, мир.сцена, w, not с.рендер.get("film_transparent", False), milieu,
            менять=False)


def _применить_мир(сцена, w, видимый, milieu):
    поставить = _блендер.set_world
    if not w.use_nodes or w.дерево is None:
        поставить(сцена, color=tuple(w.color[:3]), strength=1.0, visible=видимый)
        return
    д = w.дерево
    выход = None
    for у in д.узлы:
        if у.тип == "ShaderNodeOutputWorld":
            выход = у
    ист = д.источник(выход.входы["Surface"]) if выход is not None else None
    if ист is None or ист.узел.тип != "ShaderNodeBackground":
        поставить(сцена, color=(0.0, 0.0, 0.0), visible=видимый)
        return
    фон = ист.узел
    цвет = _значение(д, фон.входы["Color"], milieu)
    сила = float(фон.входы["Strength"].значение)
    # мир Blender → окружение — общей либой масок (тот же код у тула set_world)
    if isinstance(цвет, _m.Texture):
        поставить(сцена, texture=цвет, strength=сила, visible=видимый)
    else:
        поставить(сцена, color=_лин_цвет(цвет), strength=сила, visible=видимый)


@typhon_type
class World:
    """Мир (окружение) Blender."""

    TYPHON_QUALNAME = "bpy.types.World"

    @typhon_repr
    def _repr(self):
        self.milieu.organism.stress(1)
        return "bpy.data.worlds[%r]" % self.name

    TYPHON_DESCRIPTION = (
        "The world (background light): color (writable), use_nodes, node_tree with "
        "'Background' (Color, Strength) — link an Environment Texture with an HDR image for "
        "image-based light. Procedural textures use the view direction by default or with "
        "Generated coordinates. Window coordinates follow the screen.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._имя = None

    def _w(self):
        return _bpy(_мир(self.milieu)).миры[self._имя]

    @typhon_visible("Name of the world.")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        return self._имя

    @typhon_visible("Background colour without nodes (writable).")
    @property
    def color(self) -> tuple:
        self.milieu.organism.stress(1)
        return tuple(self._w().color)

    @color.setter
    def color(self, v):
        self.milieu.organism.stress(1)
        self._w().color = tuple(_число(x, "color") for x in v)[:3]

    @typhon_visible("Use the node tree (writable; True creates Background and World Output).")
    @property
    def use_nodes(self) -> bool:
        self.milieu.organism.stress(1)
        return self._w().use_nodes

    @use_nodes.setter
    def use_nodes(self, v):
        self.milieu.organism.stress(1)
        if _флаг(v, "use_nodes"):
            self._w().включить_ноды()
        else:
            self._w().use_nodes = False

    @typhon_visible("The world's node tree.")
    @property
    def node_tree(self) -> "NodeTree":
        self.milieu.organism.stress(1)
        w = self._w()
        if w.дерево is None:
            w.включить_ноды()
        д = NodeTree(self.milieu)
        д._дерево = w.дерево
        д._владелец = ("world", self._имя)
        return д


# ═════════════════════════ bpy.ops ═════════════════════════
#
# Операторы возвращают {'FINISHED'}, как в Blender. Операторы правки меша работают над
# выделенными гранями активного объекта (после mode_set('EDIT') выделено всё, как у нового
# примитива Blender) — и напрямую по именам: faces=["7"] (сверх Blender).

_ГОТОВО = {"FINISHED"}


def _активный(мир):
    с = _bpy(мир)
    if с.активный is None:
        return None
    return _найти_узел(мир, с.активный)


def _сделать_активным(мир, узел):
    с = _bpy(мир)
    с.активный = узел.id
    с.выделенные = [узел.id]


def _поза_добавления(мир, узел, location, rotation, scale, align="WORLD"):
    п = _поза(мир, узел)
    if location is not None:
        п.loc = _к_вектору(location, "location")
    if rotation is not None:
        п.rot = _к_вектору(rotation, "rotation")
        if any(abs(a) > 2 * math.pi + 1e-9 for a in п.rot):
            мир.журнал.append('rotation of "%s" has angles above 2π — Blender angles are '
                              'radians: math.radians(45)' % узел.name)
    if scale is not None:
        п.scale = _вектор_или_число(scale if not hasattr(scale, "_кортеж") else scale._кортеж(),
                                    "scale")
    п.применить(мир.сцена)


def _добавить_примитив(milieu, тип, location, rotation, scale, **params):
    """Объект по типу Blender — общей либой масок (тот же код у тула create_object)."""
    мир = _войти_bpy(milieu)
    узел_ref = []

    def создать():
        узел = _учесть(мир, _блендер.create_object(мир.сцена, тип, **params))
        _поза_добавления(мир, узел, location, rotation, scale)
        _сделать_активным(мир, узел)
        узел_ref.append(узел)
    _делать(milieu, создать)
    return узел_ref[0]


def _войти_bpy(milieu):
    мир = _мир(milieu)
    _стартовая_сцена(milieu, мир)
    return мир


def _имена_выделенных_граней(мир, узел, faces=None):
    """Имена граней для операторов правки: явные faces=[…] или выделение edit-режима."""
    if faces is not None:
        if isinstance(faces, str):
            faces = [faces]
        return [_строка(f, "face name") for f in faces]
    имена = _имена_полигонов(мир, узел)
    выбор = _bpy(мир).грани.get(узел.id)
    if выбор is None:
        return [n for n in имена if n]
    return [имена[i] for i in sorted(выбор) if i < len(имена) and имена[i]]


def _рёбра_граней(мир, узел, имена_граней):
    """Рёбра (пары имён граней) между гранями из набора и их соседями."""
    pm = _полимеш(узел)
    имена = _имена_полигонов(мир, узел)
    набор = set(имена_граней)
    пары = set()
    if pm is None:
        return []
    for he in range(len(pm.he_face)):
        tw = pm.he_twin[he]
        if tw < 0:
            continue
        f1, f2 = pm.he_face[he], pm.he_face[tw]
        n1, n2 = имена[f1], имена[f2]
        if n1 is None or n2 is None or n1 == n2:
            continue
        if n1 in набор or n2 in набор:
            пары.add(tuple(sorted((n1, n2))))
    return sorted(пары)


def _операция_меша(milieu, оп, faces=None, edges=None, vertices=None, после=None):
    мир = _войти_bpy(milieu)
    узел = _активный(мир)
    if узел is None:
        _отказ("there is no active object; select one: "
               "bpy.context.view_layer.objects.active = obj")
    if isinstance(узел.payload, (_m.CADBody, _m.ModifiedObject, _m.MultiObject)):
        _отказ('"%s" has a modifier stack; convert it first: '
               'bpy.ops.object.convert(target="MESH")' % узел.name)

    def сделать():
        if edges is not None:
            мир.сцена.modify(узел, оп, edges=edges)
        elif vertices is not None:
            мир.сцена.modify(узел, оп, vertices=vertices)
        else:
            мир.сцена.modify(узел, оп, faces=faces)
        if после is not None:
            после(узел)
    _делать(milieu, сделать)
    return _ГОТОВО


def _центры_граней(мир, узел, имена_граней):
    """{имя: (центр, нормаль)} — чтобы после операции найти новые грани (выделение)."""
    pm = _полимеш(узел)
    имена = _имена_полигонов(мир, узел)
    out = {}
    p = pm.positions
    for i, n in enumerate(имена):
        if n in имена_граней:
            верш = pm.face_vertices(i)
            точки = [(p[3 * k], p[3 * k + 1], p[3 * k + 2]) for k in верш]
            c = tuple(sum(q[j] for q in точки) / len(точки) for j in range(3))
            nn = (0.0, 0.0, 0.0)
            for k in range(len(точки)):
                a, b = точки[k], точки[(k + 1) % len(точки)]
                nn = (nn[0] + (a[1] - b[1]) * (a[2] + b[2]), nn[1] + (a[2] - b[2]) * (a[0] + b[0]),
                      nn[2] + (a[0] - b[0]) * (a[1] + b[1]))
            L = _длина(nn) or 1.0
            out[n] = (c, (nn[0] / L, nn[1] / L, nn[2] / L), точки)
    return out


def _выделить_по_центрам(мир, узел, центры):
    """После операции: выделить грани, чьи центры совпали с ожидаемыми точками."""
    pm = _полимеш(узел)
    if pm is None:
        return
    p = pm.positions
    выбор = set()
    for i in range(len(pm.f_half)):
        верш = pm.face_vertices(i)
        c = tuple(sum(p[3 * k + j] for k in верш) / len(верш) for j in range(3))
        for ц in центры:
            if _длина(_разн(c, ц)) < 1e-4 * max(1.0, _длина(ц)):
                выбор.add(i)
                break
    _bpy(мир).грани[узел.id] = выбор


def _вписанный_радиус(точки, c):
    r = None
    for k in range(len(точки)):
        a, b = точки[k], точки[(k + 1) % len(точки)]
        ab = _разн(b, a)
        L = _длина(ab)
        if L < 1e-12:
            continue
        t = max(0.0, min(1.0, _скал(_разн(c, a), ab) / (L * L)))
        q = _сумма(a, ab, t)
        d = _длина(_разн(c, q))
        r = d if r is None or d < r else r
    return r or 1.0


@typhon_type
class BpyOpsMesh:
    """bpy.ops.mesh."""

    TYPHON_MODULE = "bpy.ops.mesh"

    TYPHON_DESCRIPTION = (
        "bpy.ops.mesh: primitive_cube_add, primitive_uv_sphere_add, primitive_ico_sphere_add, "
        "primitive_cylinder_add, primitive_cone_add, primitive_torus_add, primitive_plane_add, "
        "primitive_circle_add, primitive_grid_add; edit-mode operators on the selected faces "
        "of the active object: extrude_region_move, extrude_region_shrink_fatten, inset, "
        "bevel, bridge_edge_loops, remove_doubles (merge_by_distance), select_all, "
        "normals_make_consistent. Extra: faces=['7'] picks faces by name without edit mode.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    # ── примитивы ──

    @typhon_visible("Add a cube (size = edge length, 2 by default), as Blender's "
                    "primitive_cube_add.")
    def primitive_cube_add(self, size: float = 2.0, calc_uvs: bool = True,
                           enter_editmode: bool = False, align: str = "WORLD",
                           location: object = (0, 0, 0), rotation: object = (0, 0, 0),
                           scale: object = (1, 1, 1)) -> set:
        self.milieu.organism.stress(1)
        _добавить_примитив(self.milieu, "CUBE", location, rotation, scale, size=size)
        return _ГОТОВО

    @typhon_visible("Add a UV sphere (segments around, ring_count from pole to pole), as "
                    "Blender's primitive_uv_sphere_add.")
    def primitive_uv_sphere_add(self, segments: int = 32, ring_count: int = 16,
                                radius: float = 1.0, calc_uvs: bool = True,
                                enter_editmode: bool = False, align: str = "WORLD",
                                location: object = (0, 0, 0), rotation: object = (0, 0, 0),
                                scale: object = (1, 1, 1)) -> set:
        self.milieu.organism.stress(1)
        _добавить_примитив(self.milieu, "UV_SPHERE", location, rotation, scale,
                           segments=segments, ring_count=ring_count, radius=radius)
        return _ГОТОВО

    @typhon_visible("Add an ico sphere, as Blender's primitive_ico_sphere_add (subdivisions "
                    "1 — an icosahedron; more — a smoother sphere).")
    def primitive_ico_sphere_add(self, subdivisions: int = 2, radius: float = 1.0,
                                 calc_uvs: bool = True, enter_editmode: bool = False,
                                 align: str = "WORLD", location: object = (0, 0, 0),
                                 rotation: object = (0, 0, 0), scale: object = (1, 1, 1)) -> set:
        self.milieu.organism.stress(1)
        _добавить_примитив(self.milieu, "ICO_SPHERE", location, rotation, scale,
                           subdivisions=subdivisions, radius=radius)
        return _ГОТОВО

    @typhon_visible("Add a cylinder (vertices around, radius, depth = height), as "
                    "Blender's primitive_cylinder_add.")
    def primitive_cylinder_add(self, vertices: int = 32, radius: float = 1.0,
                               depth: float = 2.0, end_fill_type: str = "NGON",
                               calc_uvs: bool = True, enter_editmode: bool = False,
                               align: str = "WORLD", location: object = (0, 0, 0),
                               rotation: object = (0, 0, 0), scale: object = (1, 1, 1)) -> set:
        self.milieu.organism.stress(1)
        _добавить_примитив(self.milieu, "CYLINDER", location, rotation, scale,
                           vertices=vertices, radius=radius, depth=depth)
        return _ГОТОВО

    @typhon_visible("Add a cone (radius1 at the base, radius2 at the top, depth = height), as "
                    "Blender's primitive_cone_add.")
    def primitive_cone_add(self, vertices: int = 32, radius1: float = 1.0,
                           radius2: float = 0.0, depth: float = 2.0,
                           end_fill_type: str = "NGON", calc_uvs: bool = True,
                           enter_editmode: bool = False, align: str = "WORLD",
                           location: object = (0, 0, 0), rotation: object = (0, 0, 0),
                           scale: object = (1, 1, 1)) -> set:
        self.milieu.organism.stress(1)
        _добавить_примитив(self.milieu, "CONE", location, rotation, scale, vertices=vertices,
                           radius1=radius1, radius2=radius2, depth=depth)
        return _ГОТОВО

    @typhon_visible("Add a torus (major_radius of the ring, minor_radius of the tube), as "
                    "Blender's primitive_torus_add.")
    def primitive_torus_add(self, major_segments: int = 48, minor_segments: int = 12,
                            major_radius: float = 1.0, minor_radius: float = 0.25,
                            abso_major_rad: float = 1.25, abso_minor_rad: float = 0.75,
                            generate_uvs: bool = True, align: str = "WORLD",
                            location: object = (0, 0, 0), rotation: object = (0, 0, 0),
                            scale: object = (1, 1, 1)) -> set:
        self.milieu.organism.stress(1)
        _добавить_примитив(self.milieu, "TORUS", location, rotation, scale,
                           major_segments=major_segments, minor_segments=minor_segments,
                           major_radius=major_radius, minor_radius=minor_radius)
        return _ГОТОВО

    @typhon_visible("Add a plane (size = edge length), as Blender's primitive_plane_add.")
    def primitive_plane_add(self, size: float = 2.0, calc_uvs: bool = True,
                            enter_editmode: bool = False, align: str = "WORLD",
                            location: object = (0, 0, 0), rotation: object = (0, 0, 0),
                            scale: object = (1, 1, 1)) -> set:
        self.milieu.organism.stress(1)
        _добавить_примитив(self.milieu, "PLANE", location, rotation, scale, size=size)
        return _ГОТОВО

    @typhon_visible("Add a grid plane (x_subdivisions × y_subdivisions), as Blender's "
                    "primitive_grid_add.")
    def primitive_grid_add(self, x_subdivisions: int = 10, y_subdivisions: int = 10,
                           size: float = 2.0, calc_uvs: bool = True,
                           enter_editmode: bool = False, align: str = "WORLD",
                           location: object = (0, 0, 0), rotation: object = (0, 0, 0),
                           scale: object = (1, 1, 1)) -> set:
        self.milieu.organism.stress(1)
        _добавить_примитив(self.milieu, "GRID", location, rotation, scale,
                           x_subdivisions=x_subdivisions, y_subdivisions=y_subdivisions, size=size)
        return _ГОТОВО

    @typhon_visible("Add a filled circle (a flat n-gon disk), as Blender's "
                    "primitive_circle_add with fill_type='NGON'.")
    def primitive_circle_add(self, vertices: int = 32, radius: float = 1.0,
                             fill_type: str = "NOTHING", calc_uvs: bool = True,
                             enter_editmode: bool = False, align: str = "WORLD",
                             location: object = (0, 0, 0), rotation: object = (0, 0, 0),
                             scale: object = (1, 1, 1)) -> set:
        self.milieu.organism.stress(1)
        _добавить_примитив(self.milieu, "CIRCLE", location, rotation, scale,
                           vertices=vertices, radius=radius, fill_type=fill_type)
        return _ГОТОВО

    @typhon_visible("rare::The monkey head is not available here; use another primitive.")
    def primitive_monkey_add(self, size: float = 2.0, location: object = (0, 0, 0),
                             rotation: object = (0, 0, 0)) -> set:
        self.milieu.organism.stress(1)
        _отказ("the monkey head is not available here; for a test object use "
               "primitive_uv_sphere_add or the teapot: m3d does not need it, add a cube")

    # ── выделение ──

    @typhon_visible("Select all faces of the active object in edit mode: action 'SELECT', "
                    "'DESELECT', 'TOGGLE' or 'INVERT'.")
    def select_all(self, action: str = "TOGGLE") -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        узел = _активный(мир)
        if узел is None:
            return _ГОТОВО
        с = _bpy(мир)
        pm = _полимеш(узел)
        все = set(range(len(pm.f_half))) if pm is not None else set()
        выбор = с.грани.get(узел.id)
        текущий = все if выбор is None else set(выбор)
        if action == "SELECT":
            с.грани[узел.id] = None
        elif action == "DESELECT":
            с.грани[узел.id] = set()
        elif action == "INVERT":
            с.грани[узел.id] = все - текущий
        else:
            с.грани[узел.id] = set() if текущий else None
        return _ГОТОВО

    @typhon_visible("+::select faces of the active object by name "
                    "(from the picture or the report), or by direction: normal=(0, 0, 1) "
                    "takes the faces looking up.")
    def select_faces(self, names: list = None, extend: bool = False,
                     normal: tuple = None) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        узел = _активный(мир)
        if узел is None:
            _отказ("there is no active object")
        имена = _имена_полигонов(мир, узел)
        if normal is not None:
            н = _к_вектору(normal, "normal")
            дл = math.sqrt(sum(x * x for x in н)) or 1.0
            м = Mesh(self.milieu)
            м._узел = узел
            names = [p.m3d_name for p in м.polygons
                     if p.m3d_name and sum(a * b / дл for a, b in zip(p._нормаль, н)) > 0.5]
            if not names:
                _отказ("no faces look that way")
        if names is None:
            _отказ("give names=['7'] or normal=(0, 0, 1)")
        хотим = set(names if isinstance(names, (list, tuple)) else [names])
        нет = хотим - set(имена)
        if нет:
            _отказ("no faces named %s on this object" % ", ".join(sorted(нет)))
        выбор = {i for i, n in enumerate(имена) if n in хотим}
        с = _bpy(мир)
        if extend and с.грани.get(узел.id) is not None:
            выбор |= с.грани[узел.id]
        с.грани[узел.id] = выбор
        return _ГОТОВО

    # ── правка ──

    @typhon_visible(
        "Extrude the selected faces and move them by TRANSFORM_OT_translate={'value': (x, y, "
        "z)} (the distance along each face normal is used), as Blender's "
        "extrude_region_move. faces=['7'] extrudes named faces.")
    def extrude_region_move(self, MESH_OT_extrude_region: dict = None,
                            TRANSFORM_OT_translate: dict = None, faces: list = None) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        узел = _активный(мир)
        if узел is None:
            _отказ("there is no active object")
        имена = _имена_выделенных_граней(мир, узел, faces)
        if not имена:
            _отказ("no faces are selected; select some first (select_all, polygon.select) "
                   "or pass faces=['7']")
        сдвиг = (TRANSFORM_OT_translate or {}).get("value", (0.0, 0.0, 0.0))
        сдвиг = _к_вектору(сдвиг, "value")
        центры = _центры_граней(мир, узел, set(имена))
        фикс = _поза(мир, узел).фикс
        if фикс:
            сдвиг = _маски.mask_to_generator(сдвиг)
        n0 = next(iter(центры.values()))[1] if центры else (0.0, 0.0, 1.0)
        величина = _скал(сдвиг, n0)
        if abs(величина) < 1e-12:
            величина = _длина(сдвиг)
        цели = [_сумма(c, n, величина) for c, n, _ in центры.values()]
        return _операция_меша(self.milieu, _m.ExtrudeFaces(величина), faces=имена,
                              после=lambda у: _выделить_по_центрам(мир, у, цели))

    @typhon_visible("Extrude the selected faces along their normals by "
                    "TRANSFORM_OT_shrink_fatten={'value': d}, as Blender's "
                    "extrude_region_shrink_fatten.")
    def extrude_region_shrink_fatten(self, MESH_OT_extrude_region: dict = None,
                                     TRANSFORM_OT_shrink_fatten: dict = None,
                                     faces: list = None) -> set:
        self.milieu.organism.stress(1)
        d = _число((TRANSFORM_OT_shrink_fatten or {}).get("value", 0.0), "value")
        мир = _войти_bpy(self.milieu)
        узел = _активный(мир)
        имена = _имена_выделенных_граней(мир, узел, faces)
        центры = _центры_граней(мир, узел, set(имена))
        цели = [_сумма(c, n, d) for c, n, _ in центры.values()]
        return _операция_меша(self.milieu, _m.ExtrudeFaces(d), faces=имена,
                              после=lambda у: _выделить_по_центрам(мир, у, цели))

    @typhon_visible("Extrude each selected face on its own normal, as Blender's "
                    "extrude_faces_move.")
    def extrude_faces_move(self, MESH_OT_extrude_faces_indiv: dict = None,
                           TRANSFORM_OT_shrink_fatten: dict = None, faces: list = None) -> set:
        self.milieu.organism.stress(1)
        return self.extrude_region_shrink_fatten(None, TRANSFORM_OT_shrink_fatten, faces)

    @typhon_visible("Inset the selected faces by thickness, as Blender's inset (the new "
                    "inner faces stay selected).")
    def inset(self, thickness: float = 0.01, depth: float = 0.0,
              use_individual: bool = False, faces: list = None) -> set:
        self.milieu.organism.stress(1)
        t = _число(thickness, "thickness")
        мир = _войти_bpy(self.milieu)
        узел = _активный(мир)
        if узел is None:
            _отказ("there is no active object")
        имена = _имена_выделенных_граней(мир, узел, faces)
        if not имена:
            _отказ("no faces are selected")
        центры = _центры_граней(мир, узел, set(имена))
        доли = [t / _вписанный_радиус(точки, c) for c, _, точки in центры.values()]
        доля = sum(доли) / len(доли)
        if not 0 < доля < 1:
            _отказ("the inset thickness is larger than the face")
        цели = [c for c, _, _ in центры.values()]
        _операция_меша(self.milieu, _m.InsetFaces(доля), faces=имена,
                       после=lambda у: _выделить_по_центрам(мир, у, цели))
        if abs(_число(depth, "depth")) > 1e-12:
            self.extrude_region_shrink_fatten(None, {"value": depth}, None)
        return _ГОТОВО

    @typhon_visible("Bevel the edges of the selected faces (all edges when everything is "
                    "selected) by offset, as Blender's bevel; segments=1 here.")
    def bevel(self, offset_type: str = "OFFSET", offset: float = 0.0, segments: int = 1,
              profile: float = 0.5, affect: str = "EDGES", clamp_overlap: bool = False,
              faces: list = None, edges: list = None) -> set:
        self.milieu.organism.stress(1)
        if _целое(segments, "segments") > 1:
            _отказ("a bevel with several segments is not available here; segments=1 gives a "
                   "flat chamfer of the same width")
        if affect == "VERTICES":
            _отказ("beveling vertices is not available here; bevel edges")
        d = _число(offset, "offset")
        мир = _войти_bpy(self.milieu)
        узел = _активный(мир)
        if узел is None:
            _отказ("there is no active object")
        if edges is not None:
            пары = [tuple(_строка(x, "face name") for x in e) for e in edges]
        else:
            пары = _рёбра_граней(мир, узел, _имена_выделенных_граней(мир, узел, faces))
        if not пары:
            _отказ("no edges to bevel")
        return _операция_меша(self.milieu, _m.BevelEdges(d), edges=пары)

    @typhon_visible("Bridge two selected faces with a tube, as Blender's bridge_edge_loops "
                    "(faces=['7', '9'] names them).")
    def bridge_edge_loops(self, type: str = "SINGLE", use_merge: bool = False,
                          faces: list = None) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        узел = _активный(мир)
        имена = _имена_выделенных_граней(мир, узел, faces)
        if len(имена) != 2:
            _отказ("select exactly two faces with the same number of vertices to bridge")
        return _операция_меша(self.milieu, _m.BridgeFaces(), faces=имена)

    @typhon_visible("Merge vertices closer than threshold, as Blender's remove_doubles.")
    def remove_doubles(self, threshold: float = 0.0001, use_unselected: bool = False) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        узел = _активный(мир)
        if узел is None:
            _отказ("there is no active object")
        _делать(self.milieu, lambda: мир.сцена.weld(узел, tolerance=_число(threshold,
                                                                             "threshold")))
        return _ГОТОВО

    @typhon_visible("Merge vertices closer than threshold, as Blender's merge_by_distance.")
    def merge_by_distance(self, threshold: float = 0.0001) -> set:
        self.milieu.organism.stress(1)
        return self.remove_doubles(threshold)

    @typhon_visible("Make normals point outwards, as Blender's normals_make_consistent.")
    def normals_make_consistent(self, inside: bool = False) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        узел = _активный(мир)
        if узел is not None and isinstance(узел.payload, (_m.Mesh, _m.PolyMesh)):
            _делать(self.milieu, lambda: мир.сцена.compute_normals(узел))
        return _ГОТОВО

    @typhon_visible("Separate the active object into objects by loose parts, as Blender's "
                    "separate(type='LOOSE'); an object made by join splits back into the "
                    "objects joined.")
    def separate(self, type: str = "LOOSE") -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        узел = _активный(мир)
        if узел is None:
            _отказ("there is no active object; select one: "
                   "bpy.context.view_layer.objects.active = obj")
        новые = _делать(self.milieu, lambda: _блендер.separate(мир.сцена, узел, mode=type))
        for н in новые:
            _учесть(мир, н)
        _освежить_позы(мир, [узел])
        с = _bpy(мир)
        с.выделенные = [узел.id] + [н.id for н in новые]
        return _ГОТОВО

    @typhon_visible("rare::Deleting faces is not available here.")
    def delete(self, type: str = "VERT") -> set:
        self.milieu.organism.stress(1)
        _отказ("deleting faces is not available here; remove whole objects with "
               "bpy.data.objects.remove(obj), or cut with a boolean")

    @typhon_visible("rare::Subdividing faces is not available here.")
    def subdivide(self, number_cuts: int = 1, smoothness: float = 0.0) -> set:
        self.milieu.organism.stress(1)
        _отказ("subdivide is not available here; add segments to the primitive instead "
               "(x_subdivisions, segments, ring_count)")

    @typhon_visible("rare::Loop cuts are not available here.")
    def loopcut_slide(self, MESH_OT_loopcut: dict = None,
                      TRANSFORM_OT_edge_slide: dict = None) -> set:
        self.milieu.organism.stress(1)
        _отказ("loop cuts are not available here; use a primitive with more segments")


@typhon_type
class BpyOpsObject:
    """bpy.ops.object."""

    TYPHON_MODULE = "bpy.ops.object"

    TYPHON_DESCRIPTION = (
        "bpy.ops.object: select_all, delete, duplicate, join, mode_set('EDIT'/'OBJECT'), "
        "convert(target='MESH'), shade_smooth, shade_flat, shade_auto_smooth, "
        "modifier_add, modifier_apply, modifier_remove, modifier_move_up/down, light_add, "
        "camera_add, empty_add, text_add, transform_apply, origin_set.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    def _выделенные(self, мир):
        с = _bpy(мир)
        return [nd for nd in (_найти_узел(мир, i) for i in с.выделенные) if nd is not None]

    @typhon_visible("Select or deselect all objects: action 'SELECT', 'DESELECT', 'TOGGLE', "
                    "'INVERT'.")
    def select_all(self, action: str = "TOGGLE") -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        с = _bpy(мир)
        все = [nd.id for nd in мир.узлы() if nd.parent is мир.контейнер or True]
        if action == "SELECT":
            с.выделенные = list(все)
        elif action == "DESELECT":
            с.выделенные = []
        elif action == "INVERT":
            с.выделенные = [i for i in все if i not in с.выделенные]
        else:
            с.выделенные = [] if с.выделенные else list(все)
        return _ГОТОВО

    @typhon_visible("Delete the selected objects, as Blender's delete.")
    def delete(self, use_global: bool = False, confirm: bool = True) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        с = _bpy(мир)
        узлы = self._выделенные(мир)

        def удалить():
            for nd in узлы:
                if nd in мир.узлы():
                    # как в Blender: потомки остаются на своих местах (общая либа масок)
                    _блендер.delete(мир.сцена, nd, children=False)
                    if с.камера_сцены == nd.id:
                        с.камера_сцены = None
            с.выделенные = []
            if с.активный in [nd.id for nd in узлы]:
                с.активный = None
        _делать(self.milieu, удалить)
        return _ГОТОВО

    @typhon_visible("Copy the selected objects (the copies become selected), as Blender's "
                    "duplicate; duplicate_move also moves them.")
    def duplicate(self, linked: bool = False, mode: str = "TRANSLATION") -> set:
        self.milieu.organism.stress(1)
        return self.duplicate_move(None, None)

    @typhon_visible("Copy the selected objects and move the copies by "
                    "TRANSFORM_OT_translate={'value': (x, y, z)}.")
    def duplicate_move(self, OBJECT_OT_duplicate: dict = None,
                       TRANSFORM_OT_translate: dict = None) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        с = _bpy(мир)
        сдвиг = _к_вектору((TRANSFORM_OT_translate or {}).get("value", (0, 0, 0)), "value")
        новые = []

        def копировать():
            for nd in self._выделенные(мир):
                # общей либой масок (тот же код у тула duplicate); как в Blender —
                # копируются выделенные объекты, без невыделенных потомков
                н = _блендер.duplicate(мир.сцена, [nd], offset=сдвиг, children=False)[0]
                _учесть(мир, н)
                с.слоты[н.id] = list(_слоты_узла(мир, nd))
                с.назначения[н.id] = н.material
                for имя_д, д in list(с.лампы.items()) + list(с.камеры.items()):
                    if nd.id in д.узлы:
                        д.узлы.append(н.id)
                        знаки = getattr(с, "знаки_ламп" if д in с.лампы.values() else
                                        "знаки_камер", None)
                        if знаки is not None:
                            знаки[н.id] = имя_д
                новые.append(н.id)
            с.выделенные = новые
            if новые:
                с.активный = новые[0]
        _делать(self.milieu, копировать)
        return _ГОТОВО

    @typhon_visible("Join the selected objects into the active one, as Blender's join.")
    def join(self) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        с = _bpy(мир)
        цель = _активный(мир)
        if цель is None:
            _отказ("there is no active object to join into")

        def слить():
            # общей либой масок (тот же код у тула join)
            _блендер.join(мир.сцена, цель, [nd for nd in self._выделенные(мир)
                                             if nd is not цель])
            с.выделенные = [цель.id]
        _делать(self.milieu, слить)
        _освежить_позы(мир, [цель])
        return _ГОТОВО

    @typhon_visible("Switch the active object to 'EDIT' or 'OBJECT' mode, as Blender's "
                    "mode_set (entering edit mode selects all faces).")
    def mode_set(self, mode: str = "OBJECT", toggle: bool = False) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        с = _bpy(мир)
        if mode not in ("OBJECT", "EDIT", "SCULPT", "VERTEX_PAINT", "WEIGHT_PAINT",
                        "TEXTURE_PAINT", "POSE"):
            _отказ("mode is 'OBJECT' or 'EDIT'")
        if mode not in ("OBJECT", "EDIT"):
            _отказ("only 'OBJECT' and 'EDIT' modes exist here")
        узел = _активный(мир)
        if mode == "EDIT" and узел is not None and с.режим != "EDIT":
            if узел.id not in с.грани:
                с.грани[узел.id] = None
        с.режим = mode
        return _ГОТОВО

    @typhon_visible("Toggle edit mode of the active object.")
    def editmode_toggle(self) -> set:
        self.milieu.organism.stress(1)
        с = _bpy(_войти_bpy(self.milieu))
        return self.mode_set("OBJECT" if с.режим == "EDIT" else "EDIT")

    @typhon_visible("Convert the selected objects to plain meshes, applying their modifier "
                    "stack (3ds Max Collapse), as Blender's convert(target='MESH').")
    def convert(self, target: str = "MESH", keep_original: bool = False) -> set:
        self.milieu.organism.stress(1)
        if target not in ("MESH", "CURVE"):
            _отказ("target is 'MESH'")
        мир = _войти_bpy(self.milieu)
        узлы = self._выделенные(мир) or [n for n in [_активный(мир)] if n is not None]

        def превратить():
            for nd in узлы:
                if isinstance(nd.payload, (_m.GeneratedObject, _m.ModifiedObject, _m.CADBody,
                                           _m.MultiObject)):
                    _блендер.apply_modifiers(мир.сцена, nd) if _блендер.stack_of(nd) \
                        is not None else мир.сцена.to_poly(nd)
        _делать(self.milieu, превратить)
        return _ГОТОВО

    @typhon_visible("Smooth shading of the selected objects, as Blender's shade_smooth.")
    def shade_smooth(self, use_auto_smooth: bool = False, keep_sharp_edges: bool = True) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        for nd in self._выделенные(мир):
            _сгладить(self.milieu, nd, 180.0)
        return _ГОТОВО

    @typhon_visible("Flat shading of the selected objects, as Blender's shade_flat.")
    def shade_flat(self, keep_sharp_edges: bool = True) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        for nd in self._выделенные(мир):
            _сгладить(self.milieu, nd, 0.0)
        return _ГОТОВО

    @typhon_visible("Smooth by angle (radians), as Blender's shade_auto_smooth / "
                    "shade_smooth_by_angle.")
    def shade_auto_smooth(self, use_auto_smooth: bool = True, angle: float = 0.523599) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        for nd in self._выделенные(мир):
            _сгладить(self.milieu, nd, math.degrees(_число(angle, "angle")))
        return _ГОТОВО

    @typhon_visible("Smooth by angle (radians), as Blender 4.1's shade_smooth_by_angle.")
    def shade_smooth_by_angle(self, angle: float = 0.523599, keep_sharp_edges: bool = True) -> set:
        self.milieu.organism.stress(1)
        return self.shade_auto_smooth(True, angle)

    @typhon_visible("Add a modifier to the active object, as Blender's modifier_add(type=...).")
    def modifier_add(self, type: str = "BEVEL") -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        узел = _активный(мир)
        if узел is None:
            _отказ("there is no active object")
        _новый_модификатор(self.milieu, узел, type.title().replace("_", ""), type)
        return _ГОТОВО

    @typhon_visible(
        "Apply a modifier of the active object: the stack up to it is collapsed into the "
        "mesh; a BOOLEAN modifier does its cut or join now. As Blender's modifier_apply.")
    def modifier_apply(self, modifier: str = "", report: bool = False,
                       merge_customdata: bool = True, single_user: bool = False) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        узел = _активный(мир)
        if узел is None:
            _отказ("there is no active object")
        с = _bpy(мир)
        for д in list(с.доп_моды.get(узел.id, [])):
            if д["name"] == modifier:
                return _применить_доп(self.milieu, узел, д)
        стек = _стек_узла(узел)
        if стек is None or not any(_имя_модификатора(э, i) == modifier
                                   for i, э in enumerate(стек)):
            _отказ('the active object has no modifier "%s"' % modifier)

        def схлопнуть():
            _блендер.apply_modifiers(мир.сцена, узел)
        _делать(self.milieu, схлопнуть)
        _освежить_позы(мир, [узел])
        return _ГОТОВО

    @typhon_visible("Remove a modifier from the active object by name.")
    def modifier_remove(self, modifier: str = "") -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        узел = _активный(мир)
        мод = _модификаторы(self.milieu, узел).get(modifier)
        if мод is None:
            _отказ('no modifier "%s"' % modifier)
        мод._убрать()
        return _ГОТОВО

    def _двинуть_мод(self, modifier, шаг):
        мир = _войти_bpy(self.milieu)
        узел = _активный(мир)
        стек = _стек_узла(узел)
        if стек is None:
            _отказ("the active object has no modifier stack")
        for i, э in enumerate(стек):
            if _имя_модификатора(э, i) == modifier:
                j = i + шаг if шаг in (-1, 1) else шаг
                j = max(0, min(len(стек) - 1, j))
                стек.insert(j, стек.pop(i))
                м = Modifier(self.milieu)
                м._узел = узел
                м._элемент = э
                м._перестроить()
                return _ГОТОВО
        _отказ('no modifier "%s"' % modifier)

    @typhon_visible("Move a modifier one step down the stack (it runs earlier).")
    def modifier_move_up(self, modifier: str = "") -> set:
        self.milieu.organism.stress(1)
        return self._двинуть_мод(modifier, -1)

    @typhon_visible("Move a modifier one step up the stack (it runs later).")
    def modifier_move_down(self, modifier: str = "") -> set:
        self.milieu.organism.stress(1)
        return self._двинуть_мод(modifier, 1)

    @typhon_visible("Move a modifier to a position in the stack.")
    def modifier_move_to_index(self, modifier: str = "", index: int = 0) -> set:
        self.milieu.organism.stress(1)
        return self._двинуть_мод(modifier, _целое(index, "index") + 10 ** 6 * 0)

    @typhon_visible("Add a light: type 'POINT', 'SUN', 'SPOT', 'AREA', as Blender's light_add.")
    def light_add(self, type: str = "POINT", radius: float = 1.0, align: str = "WORLD",
                  location: object = (0, 0, 0), rotation: object = (0, 0, 0),
                  scale: object = (1, 1, 1)) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        с = _bpy(мир)
        имя = {"POINT": "Point", "SUN": "Sun", "SPOT": "Spot", "AREA": "Area"}.get(type)
        if имя is None:
            _отказ("light types: 'POINT', 'SUN', 'SPOT', 'AREA'")
        имя_д = _уникальное(с.лампы, имя)
        д = _ДанныеЛампы(имя_д, type)
        д.shadow_soft_size = _число(radius, "radius") * 0.25 if type != "SUN" else 0.25
        с.лампы[имя_д] = д

        def создать():
            узел = _учесть(мир, _новый_объект_лампы(мир, имя, д))
            _поза_добавления(мир, узел, location, rotation, scale)
            _сделать_активным(мир, узел)
        _делать(self.milieu, создать)
        return _ГОТОВО

    @typhon_visible("Add a camera, as Blender's camera_add (it looks along its -Z).")
    def camera_add(self, enter_editmode: bool = False, align: str = "VIEW",
                   location: object = (0, 0, 0), rotation: object = (0, 0, 0),
                   scale: object = (1, 1, 1)) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        с = _bpy(мир)
        имя_д = _уникальное(с.камеры, "Camera")
        д = _ДанныеКамеры(имя_д)
        с.камеры[имя_д] = д

        def создать():
            узел = _учесть(мир, _новый_объект_камеры(мир, "Camera", д))
            _поза_добавления(мир, узел, location, rotation, scale)
            _сделать_активным(мир, узел)
            if с.камера_сцены is None:
                _назначить_камеру(мир, узел)
        _делать(self.milieu, создать)
        return _ГОТОВО

    @typhon_visible("Add an empty, as Blender's empty_add.")
    def empty_add(self, type: str = "PLAIN_AXES", radius: float = 1.0, align: str = "WORLD",
                  location: object = (0, 0, 0), rotation: object = (0, 0, 0),
                  scale: object = (1, 1, 1)) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)

        def создать():
            узел = _учесть(мир, _блендер.create_object(мир.сцена, "EMPTY"))
            _поза_добавления(мир, узел, location, rotation, scale)
            _сделать_активным(мир, узел)
        _делать(self.milieu, создать)
        return _ГОТОВО

    @typhon_visible("Add a 3D text object ('Text' — change data.body, data.extrude, "
                    "data.size), as Blender's text_add.")
    def text_add(self, radius: float = 1.0, enter_editmode: bool = False, align: str = "WORLD",
                 location: object = (0, 0, 0), rotation: object = (0, 0, 0),
                 scale: object = (1, 1, 1)) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)

        def создать():
            узел = _учесть(мир, _блендер.create_object(мир.сцена, "TEXT", size=radius))
            _поза_добавления(мир, узел, location, rotation, scale)
            _сделать_активным(мир, узел)
        _делать(self.milieu, создать)
        return _ГОТОВО

    @typhon_visible("Bake selected transform components into plain mesh geometry, preserving its world "
                    "positions. Edit the parameters or CAD history on a live object.")
    def transform_apply(self, location: bool = True, rotation: bool = True,
                        scale: bool = True, properties: bool = True) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        узлы = self._выделенные(мир)
        if not узлы:
            _отказ("transform_apply needs a selected mesh")

        def применить():
            сцена = мир.сцена
            h = сцена.h
            обновления = []
            for узел in узлы:
                h.stress()
                текущая = _m.Mat4.from_trs(узел.translation, узел.rotation, узел.scale)
                t = _m.Vec3(0, 0, 0) if location else узел.translation
                q = _m.Quat(0, 0, 0, 1) if rotation else узел.rotation
                s = _m.Vec3(1, 1, 1) if scale else узел.scale
                остаток = _m.Mat4.from_trs(t, q, s)
                if остаток.m == текущая.m:
                    continue
                меш = узел.payload
                if not isinstance(меш, (_m.Mesh, _m.PolyMesh)):
                    _отказ("transform_apply on %r needs a plain mesh; edit its live parameters "
                           "or convert it explicitly" % узел.name)
                if узел.children or узел._constraint is not None or any(v <= 0 for v in _v3(узел.scale)):
                    _отказ("transform_apply on %r needs a leaf mesh with positive scale and no constraint" % узел.name)
                if any(меш.channel(key) is not None or key in меш.corners.keys() for key in ("normal", "tangent")):
                    # The normal/tangent fields are discarded by with_positions on deformation.
                    _отказ("transform_apply on %r would discard explicit normals or tangents" % узел.name)
                матрица = _m.Mat4(_mat4_inverse(остаток.m)) @ текущая
                позиции = меш.positions
                h.charge(len(позиции) * 4)
                h.stress_amount(меш.vertex_count / 128)
                новые = _array.array("f")
                for i in range(0, len(позиции), 3):
                    новые.extend(матрица.transform_point(позиции[i], позиции[i + 1], позиции[i + 2]))
                обновления.append((узел, меш.with_positions(новые, h), t, q, s))
            for узел, меш, t, q, s in обновления:
                узел.payload = меш
                сцена.set_transform(узел, translation=t, rotation=q, scale=s)

        режимы = {узел.id for узел in узлы if _поза(мир, узел).quat is not None}
        with мир.сцена.edit():
            _делать(self.milieu, применить)
        _освежить_позы(мир, узлы)
        for узел in узлы:
            if узел.id in режимы:
                п = _поза(мир, узел)
                п.quat = п.поворот_маски()
        return _ГОТОВО

    @typhon_visible("Origin editing is unavailable. Use local coordinates in Mesh.from_pydata "
                    "when constructing a mesh.")
    def origin_set(self, type: str = "ORIGIN_GEOMETRY", center: str = "MEDIAN") -> set:
        self.milieu.organism.stress(1)
        _отказ("origin_set is unavailable in ThreeD; use the intended origin in local mesh coordinates")

    @typhon_visible("Parent the selected objects to the active one, as Blender's parent_set: "
                    "they stay where they are in the world.")
    def parent_set(self, type: str = "OBJECT", keep_transform: bool = False) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        цель = _активный(мир)
        if цель is None:
            _отказ("there is no active object to parent to")
        дети = [nd for nd in self._выделенные(мир) if nd is not цель]
        for nd in дети:
            # как Ctrl+P в Blender: объект остаётся на месте в мире (общая либа масок)
            _делать(self.milieu, lambda nd=nd: _блендер.set_parent(мир.сцена, nd, цель,
                                                                   keep_world=True))
        _освежить_позы(мир, дети)
        return _ГОТОВО

    @typhon_visible("Clear the parent of the selected objects, as Blender's parent_clear: "
                    "type 'CLEAR' (the object jumps to its local pose in the world) or "
                    "'CLEAR_KEEP_TRANSFORM' (it stays where it is).")
    def parent_clear(self, type: str = "CLEAR") -> set:
        self.milieu.organism.stress(1)
        if type not in ("CLEAR", "CLEAR_KEEP_TRANSFORM", "CLEAR_INVERSE"):
            _отказ("type is 'CLEAR' or 'CLEAR_KEEP_TRANSFORM'")
        мир = _войти_bpy(self.milieu)
        узлы = self._выделенные(мир)
        for nd in узлы:
            _делать(self.milieu, lambda nd=nd: _блендер.set_parent(
                мир.сцена, nd, None, keep_world=type == "CLEAR_KEEP_TRANSFORM"))
        _освежить_позы(мир, узлы)
        return _ГОТОВО


def _уникальное(словарь, основа):
    имя = основа
    k = 1
    while имя in словарь:
        имя = "%s.%03d" % (основа, k)
        k += 1
    return имя


def _применить_доп(milieu, узел, д):
    """modifier_apply для BOOLEAN / WELD / TRIANGULATE."""
    мир = _мир(milieu)
    с = _bpy(мир)
    с.доп_моды[узел.id].remove(д)
    if д["type"] == "WELD":
        _делать(milieu, lambda: мир.сцена.weld(узел, tolerance=float(д["merge_threshold"])))
        return _ГОТОВО
    if д["type"] == "TRIANGULATE":
        return _ГОТОВО
    о = д.get("object")
    if о is None:
        _отказ("the BOOLEAN modifier has no object; set mod.object = cutter")
    другой = _узел(мир, о)
    op = {"DIFFERENCE": "difference", "UNION": "union", "INTERSECT": "intersection"}[д["operation"]]

    def булеан():
        копия = мир.сцена.add(_копия(milieu, другой.payload),
                              parent=другой.parent, name=мир.имя("cutter"))
        мир.объекты[копия.id] = _Поза(копия, _поза(мир, другой).фикс)
        п = _поза(мир, другой)
        пк = мир.объекты[копия.id]
        пк.loc, пк.rot, пк.scale, пк.quat = п.loc, п.rot, п.scale, п.quat
        пк.применить(мир.сцена)
        for nd in (узел, копия):
            if not isinstance(nd.payload, _m.PolyMesh):
                мир.сцена.to_poly(nd)
        мир.сцена.boolean(узел, копия, op)
    _делать(milieu, булеан)
    return _ГОТОВО


# ═════════════════════════ bpy: сцена, настройки, рендер ═════════════════════════

_ДВИЖКИ = {"BLENDER_WORKBENCH": "projection", "BLENDER_EEVEE": "gpu",
           "BLENDER_EEVEE_NEXT": "gpu", "CYCLES": "pathtrace"}
_СВОИ_РЕНДЕРЕРЫ = {"PROJECTION": "projection", "GPU": "gpu", "RAYCAST": "raycast", "RAYTRACE": "raytrace",
                   "PATHTRACE": "pathtrace", "PROGRESSIVE": "progressive"}


@typhon_type
class PropertyGroup:
    """Группа настроек (render, cycles, eevee, display, view_settings, image_settings, m3d)."""

    TYPHON_QUALNAME = "bpy.types.PropertyGroup"

    TYPHON_DESCRIPTION = (
        "A group of Blender settings with writable fields: scene.render (engine, "
        "resolution_x, resolution_y, resolution_percentage, filepath, film_transparent, "
        "use_freestyle, line_thickness, image_settings.file_format), scene.cycles (samples, seed, "
        "time_limit, max_bounces, use_denoising, device='CPU'), scene.eevee (use_bloom), "
        "scene.view_settings (auto_exposure, exposure in stops), "
        "and, additionally available, scene.m3d (mode 'SHADED'/'FACES'/'MATERIALS', renderer).")

    _ПОЛЯ = {
        "render": {"engine": "engine", "resolution_x": "resolution_x",
                   "resolution_y": "resolution_y",
                   "resolution_percentage": "resolution_percentage", "filepath": "filepath",
                   "film_transparent": "film_transparent", "use_freestyle": "use_freestyle",
                   "line_thickness": "line_thickness", "use_file_extension": "use_file_extension",
                   "fps": None, "frame_map_old": None, "use_motion_blur": None,
                   "use_border": None, "dither_intensity": None, "filter_size": None},
        "cycles": {"samples": "cycles_samples", "seed": "cycles_seed", "time_limit": "cycles_time_limit",
                   "max_bounces": "cycles_max_bounces", "use_denoising": "cycles_denoise",
                   "device": "cycles_device", "use_adaptive_sampling": None, "adaptive_threshold": None,
                   "preview_samples": None, "diffuse_bounces": None, "glossy_bounces": None,
                   "transmission_bounces": None, "sample_clamp_indirect": None,
                   "denoiser": None, "use_preview_denoising": None, "caustics_reflective": None,
                   "caustics_refractive": None},
        "eevee": {"taa_render_samples": "eevee_samples", "use_bloom": "use_bloom",
                  "use_gtao": None, "use_ssr": None, "use_soft_shadows": None,
                  "use_raytracing": None, "shadow_cube_size": None, "taa_samples": None},
        "view_settings": {"auto_exposure": "auto_exposure", "exposure": "exposure", "gamma": None,
                          "view_transform": None, "look": None},
        "image_settings": {"file_format": "file_format", "color_mode": "color_mode",
                           "color_depth": None, "compression": None, "quality": None},
        "display_shading": {"light": "shading_light", "color_type": None, "studio_light": None,
                            "show_shadows": None, "show_cavity": None},
        "m3d": {"mode": "m3d_mode", "renderer": "m3d_renderer"},
    }

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._группа = "render"

    def _ключ(self, имя):
        поля = self._ПОЛЯ[self._группа]
        if имя not in поля:
            _отказ("scene.%s has no setting %r here; settings: %s" % (
                self._группа, имя, ", ".join(sorted(поля))))
        return поля[имя]

    def _р(self):
        return _bpy(_войти_bpy(self.milieu)).рендер

    def _прочитать(self, ключ, default=None):
        if ключ == "cycles_device":
            return "CPU"
        if ключ in ("exposure", "auto_exposure"):
            сцена = _войти_bpy(self.milieu).сцена
            return сцена.auto_exposure if ключ == "auto_exposure" else сцена.exposure_compensation
        return self._р().get(ключ, default)

    @typhon_visible("Read a setting by name (the same as the attribute).")
    def get(self, name: str, default: object = None) -> _ЗНАЧЕНИЕ:
        self.milieu.organism.stress(1)
        ключ = self._ПОЛЯ[self._группа].get(name)
        return self._прочитать(ключ, default) if ключ else default


def _настройка(имя, группа, тип=None):
    """Свойство группы настроек: чтение и запись в общий словарь рендера."""
    def взять(self):
        self.milieu.organism.stress(1)
        if self._группа != группа:
            _отказ("scene.%s has no setting %r" % (self._группа, имя))
        ключ = self._ключ(имя)
        if ключ is None:
            return None
        return self._прочитать(ключ)
    взять.__annotations__["return"] = _ЗНАЧЕНИЕ

    def поставить(self, значение):
        self.milieu.organism.stress(1)
        if self._группа != группа:
            _отказ("scene.%s has no setting %r" % (self._группа, имя))
        ключ = self._ключ(имя)
        if ключ is None:
            _отказ("scene.%s.%s is unavailable in ThreeD; see the settings section of ThreeD"
                   % (группа, имя))
        if ключ == "cycles_device":
            if значение != "CPU":
                _отказ("CYCLES uses the CPU path tracer in ThreeD; select BLENDER_EEVEE_NEXT for GPU raster")
            return
        if ключ == "cycles_seed":
            значение = _зерно_выборок(значение)
        elif тип is int:
            значение = _целое(значение, имя)
        elif тип is float:
            значение = _число(значение, имя)
        elif тип is bool:
            значение = _флаг(значение, имя)
        elif тип is str:
            значение = _строка(значение, имя)
        if ключ == "engine" and значение not in _ДВИЖКИ:
            _отказ("render engines: 'BLENDER_EEVEE_NEXT' (or 'BLENDER_EEVEE'), 'CYCLES', "
                   "'BLENDER_WORKBENCH'")
        if ключ == "m3d_mode" and значение not in ("SHADED", "FACES", "MATERIALS"):
            _отказ("scene.m3d.mode is 'SHADED', 'FACES' or 'MATERIALS'")
        if ключ == "m3d_renderer" and значение is not None and значение not in _СВОИ_РЕНДЕРЕРЫ:
            _отказ("scene.m3d.renderer is 'PROJECTION', 'RAYCAST', 'RAYTRACE', 'PATHTRACE' or "
                   "'PROGRESSIVE'")
        if ключ == "file_format" and значение not in ("PNG", "OPEN_EXR", "HDR",
                                                      "OPEN_EXR_MULTILAYER"):
            _отказ("render files are 'PNG', 'OPEN_EXR' or 'HDR' here")
        if ключ == "auto_exposure":
            _войти_bpy(self.milieu).сцена.auto_exposure = значение
            return
        if ключ == "exposure":
            if not -64 <= значение <= 64:
                _отказ("view_settings.exposure: -64 to +64 stops")
            _войти_bpy(self.milieu).сцена.exposure_compensation = значение
            return
        self._р()[ключ] = значение
        if ключ == "film_transparent":
            _освежить_мир(self.milieu)
    return property(взять, поставить)


# поля групп — как свойства одного класса (у каждой группы свой набор, чужие — отказ)
for _группа_имя, _поля in PropertyGroup._ПОЛЯ.items():
    for _поле in _поля:
        _тип = {"resolution_x": int, "resolution_y": int, "resolution_percentage": int,
                "samples": int, "max_bounces": int, "taa_render_samples": int,
                "auto_exposure": bool, "time_limit": float, "exposure": float, "gamma": float, "line_thickness": float,
                "film_transparent": bool, "use_freestyle": bool, "use_denoising": bool,
                "use_bloom": bool, "use_gtao": bool, "use_file_extension": bool}.get(_поле)
        if hasattr(PropertyGroup, _поле):
            continue
        _свойство = _настройка(_поле, _группа_имя, _тип)
        _описание = ("unavailable in ThreeD" if _поля[_поле] is None else "writable where available")
        setattr(PropertyGroup, _поле, typhon_visible(
            "settings::Setting %s of scene.%s (%s)." % (_поле, _группа_имя, _описание))(_свойство))


def _настройки(milieu, группа):
    н = PropertyGroup(milieu)
    н._группа = группа
    return н


@typhon_type
class ImageFormatSettings:
    """scene.render.image_settings — отдельный объект ради точечной записи."""

    TYPHON_QUALNAME = "bpy.types.ImageFormatSettings"

    TYPHON_DESCRIPTION = "Holder of render.image_settings (file_format, color_mode)."

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None


@typhon_type
class Scene:
    """bpy.context.scene."""

    TYPHON_QUALNAME = "bpy.types.Scene"

    @typhon_repr
    def _repr(self):
        self.milieu.organism.stress(1)
        return "bpy.data.scenes[%r]" % self.name

    TYPHON_RETURNABLE = staticmethod(_снимок_модели)
    TYPHON_DESCRIPTION = (
        "print(scene) previews the entire shared M3D scene locally. publish_result(scene) sends "
        "it to the caller, including objects from every mask. Finish edits first. After "
        "restore, fetch bpy.context.scene again. "
        "The scene: render, cycles, eevee, view_settings, display.shading, m3d (settings "
        "groups); camera (writable), world (writable), objects (a collection), collection "
        "(objects.link), frame_set(n), use_nodes and node_tree (compositor: Glare, Denoise, "
        "Lens Distortion, Color Balance, RGB Curves, Hue Saturation Value, Bright/Contrast, "
        "Filter, Scale).")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._исходная = weakref.ref(_мир(milieu).сцена)

    def _мир(self):
        return _войти_bpy(self.milieu)

    @typhon_visible("Name of the scene.")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        return "Scene"

    @typhon_visible("Render settings: engine, resolution, filepath, image_settings…")
    @property
    def render(self) -> "RenderSettings":
        self.milieu.organism.stress(1)
        р = RenderSettings(self.milieu)
        р._группа = "render"
        return р

    @typhon_visible("Cycles settings: samples, seed (0…2147483647), time_limit, max_bounces, use_denoising.")
    @property
    def cycles(self) -> "PropertyGroup":
        self.milieu.organism.stress(1)
        return _настройки(self.milieu, "cycles")

    @typhon_visible("EEVEE settings: taa_render_samples, use_bloom, use_gtao.")
    @property
    def eevee(self) -> "PropertyGroup":
        self.milieu.organism.stress(1)
        return _настройки(self.milieu, "eevee")

    @typhon_visible("Colour management: exposure, gamma, view_transform, look.")
    @property
    def view_settings(self) -> "PropertyGroup":
        self.milieu.organism.stress(1)
        return _настройки(self.milieu, "view_settings")

    @typhon_visible("Workbench display settings: display.shading.light.")
    @property
    def display(self) -> "View3DShading":
        self.milieu.organism.stress(1)
        return View3DShading(self.milieu)

    @typhon_visible("+::scene.m3d.mode = 'FACES' renders the face markup "
                    "(every face in its colour with its name), 'MATERIALS' — material "
                    "markup; scene.m3d.renderer picks any renderer: 'PROJECTION', 'RAYCAST', "
                    "'RAYTRACE', 'PATHTRACE', 'PROGRESSIVE'.")
    @property
    def m3d(self) -> "PropertyGroup":
        self.milieu.organism.stress(1)
        return _настройки(self.milieu, "m3d")

    @typhon_visible(
        "The camera used for renders (writable). Assign a camera in this scene to select "
        "the active camera used by m3d and saved in checkpoints. Assign None to clear the "
        "live bpy selection. The native active camera remains available to m3d and is "
        "restored as the bpy camera when a checkpoint replaces the scene.")
    @property
    def camera(self) -> "Object":
        self.milieu.organism.stress(1)
        мир = self._мир()
        с = _bpy(мир)
        if с.камера_сцены is None:
            return None
        nd = _найти_узел(мир, с.камера_сцены)
        return _объект(self.milieu, nd) if nd is not None else None

    @camera.setter
    def camera(self, obj):
        self.milieu.organism.stress(1)
        мир = self._мир()
        if obj is None:
            _bpy(мир).камера_сцены = None
            return

        def назначить():
            узел = _узел(мир, obj)
            if not isinstance(узел.payload, _m.Camera):
                _отказ("scene.camera takes a camera object")
            if _найти_узел(мир, узел.id) is not узел:
                _отказ("scene.camera requires a live camera from the current scene")
            _назначить_камеру(мир, узел)
        _делать(self.milieu, назначить, менять=False)

    @typhon_visible("The world (background light), writable.")
    @property
    def world(self) -> "World":
        self.milieu.organism.stress(1)
        мир = self._мир()
        с = _bpy(мир)
        if с.мир_сцены is None:
            с.миры["World"] = _МирBpy("World", по_умолчанию=True)
            с.мир_сцены = "World"
        w = World(self.milieu)
        w._имя = с.мир_сцены
        return w

    @world.setter
    def world(self, w):
        self.milieu.organism.stress(1)
        if not isinstance(w, World):
            _не_тот_тип("scene.world takes bpy.data.worlds.new(...)")
        _bpy(self._мир()).мир_сцены = w._имя
        _освежить_мир(self.milieu)

    @typhon_visible("All objects of the scene (a collection: .values(), .get(name)).")
    @property
    def objects(self) -> "bpy_prop_collection":
        self.milieu.organism.stress(1)
        return _объекты(self.milieu)

    @typhon_visible("The scene's main collection: collection.objects.link(obj).")
    @property
    def collection(self) -> "Collection":
        self.milieu.organism.stress(1)
        return Collection(self.milieu)

    @typhon_visible("Go to frame n (there is no animation here; frame 1 is the scene).")
    def frame_set(self, frame: int, subframe: float = 0.0) -> None:
        self.milieu.organism.stress(1)
        _bpy(self._мир()).рендер["frame_current"] = _целое(frame, "frame")

    @typhon_visible("Current frame (writable; there is no animation here).")
    @property
    def frame_current(self) -> int:
        self.milieu.organism.stress(1)
        return _bpy(self._мир()).рендер["frame_current"]

    @frame_current.setter
    def frame_current(self, v):
        self.milieu.organism.stress(1)
        _bpy(self._мир()).рендер["frame_current"] = _целое(v, "frame_current")

    @typhon_visible("Use the current Blender compositor tree. Saved native effects can be edited with "
                    "m3d.postprocess() and m3d.set_postprocess(...). Setting False clears scene effects.")
    @property
    def use_nodes(self) -> bool:
        self.milieu.organism.stress(1)
        return _bpy(self._мир()).рендер["use_nodes"]

    @use_nodes.setter
    def use_nodes(self, v):
        self.milieu.organism.stress(1)
        мир = self._мир()
        с = _bpy(мир)
        вкл = _флаг(v, "use_nodes")
        if вкл and с.композитор is None:
            if мир.сцена.postprocess:
                _отказ("the scene has native effects; edit them with m3d.postprocess() and m3d.set_postprocess(...)")
            с.композитор = _ДеревоКомпозитора()
        if not вкл:
            _делать(self.milieu, мир.сцена.set_postprocess, (), менять=False)
        с.рендер["use_nodes"] = вкл

    @typhon_visible("Compositor node tree: nodes.new('CompositorNodeGlare'), links.new(...).")
    @property
    def node_tree(self) -> "NodeTree":
        self.milieu.organism.stress(1)
        мир = self._мир()
        с = _bpy(мир)
        if с.композитор is None:
            if мир.сцена.postprocess:
                _отказ("the scene has native effects; edit them with m3d.postprocess() and m3d.set_postprocess(...)")
            с.композитор = _ДеревоКомпозитора()
        д = NodeTree(self.milieu)
        д._дерево = с.композитор
        д._владелец = ("compositor", None)
        return д

    @typhon_visible("Unit settings: system, scale_length (kept for scripts).")
    @property
    def unit_settings(self) -> "UnitSettings":
        self.milieu.organism.stress(1)
        return UnitSettings(self.milieu)


@typhon_type
class RenderSettings(PropertyGroup):
    """scene.render — с image_settings."""

    TYPHON_QUALNAME = "bpy.types.RenderSettings"

    TYPHON_DESCRIPTION = ("Render settings: engine, resolution_x, resolution_y, "
                          "resolution_percentage, filepath, film_transparent, use_freestyle, "
                          "line_thickness, image_settings (file_format 'PNG', 'OPEN_EXR', "
                          "'HDR').")

    @typhon_visible("Image file settings: file_format, color_mode (writable).")
    @property
    def image_settings(self) -> "PropertyGroup":
        self.milieu.organism.stress(1)
        return _настройки(self.milieu, "image_settings")


@typhon_type
class View3DShading:
    """scene.display."""

    TYPHON_QUALNAME = "bpy.types.View3DShading"

    TYPHON_DESCRIPTION = "Workbench display settings: shading (light, color_type)."

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("Workbench shading settings: light ('STUDIO', 'FLAT'), color_type.")
    @property
    def shading(self) -> "PropertyGroup":
        self.milieu.organism.stress(1)
        return _настройки(self.milieu, "display_shading")


@typhon_type
class UnitSettings:
    """scene.unit_settings."""

    TYPHON_QUALNAME = "bpy.types.UnitSettings"

    TYPHON_DESCRIPTION = "Unit settings: system ('METRIC'), scale_length, length_unit."

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("Scale of one unit in metres (writable).")
    @property
    def scale_length(self) -> float:
        self.milieu.organism.stress(1)
        return float(_мир(self.milieu).сцена.unit)

    @scale_length.setter
    def scale_length(self, v):
        self.milieu.organism.stress(1)
        _мир(self.milieu).сцена.unit = _число(v, "scale_length")

    @typhon_visible("Unit system (writable; metric here).")
    @property
    def system(self) -> str:
        self.milieu.organism.stress(1)
        return "METRIC"

    @system.setter
    def system(self, v):
        self.milieu.organism.stress(1)

    @typhon_visible("Length unit name (writable; kept for scripts).")
    @property
    def length_unit(self) -> str:
        self.milieu.organism.stress(1)
        return "METERS"

    @length_unit.setter
    def length_unit(self, v):
        self.milieu.organism.stress(1)


@typhon_type
class Collection:
    """Коллекция сцены (bpy.types.Collection)."""

    TYPHON_QUALNAME = "bpy.types.Collection"

    @typhon_repr
    def _repr(self):
        self.milieu.organism.stress(1)
        return "bpy.data.collections[%r]" % self.name

    TYPHON_DESCRIPTION = ("A scene collection: objects (link(obj), unlink(obj), values()), "
                          "children (link(collection)), name.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._узел = None          # пустышка-группа или None — главная коллекция

    @typhon_visible("Name of the collection.")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        return self._узел.name if self._узел is not None else "Scene Collection"

    @typhon_visible("Objects of the collection: link(obj), unlink(obj), values().")
    @property
    def objects(self) -> "bpy_prop_collection":
        self.milieu.organism.stress(1)
        milieu = self.milieu
        мир = _войти_bpy(milieu)
        группа = self._узел or мир.контейнер

        def все():
            return [(nd.name, _объект(milieu, nd)) for nd in группа.children]

        # коллекция Blender не двигает объекты: родитель меняется с сохранением места
        # (общая либа масок)
        def связать(obj):
            узел = _узел(мир, obj)
            if узел.parent is not группа:
                _делать(milieu, lambda: _блендер.set_parent(
                    мир.сцена, узел, None if группа is мир.контейнер else группа,
                    keep_world=True))
                _освежить_позы(мир, [узел])

        def отвязать(obj):
            узел = _узел(мир, obj)
            if группа is not мир.контейнер:
                _делать(milieu, lambda: _блендер.set_parent(мир.сцена, узел, None,
                                                            keep_world=True))
                _освежить_позы(мир, [узел])
        return _коллекция(milieu, все, link=связать, unlink=отвязать)

    @typhon_visible("Child collections: link(collection).")
    @property
    def children(self) -> "bpy_prop_collection":
        self.milieu.organism.stress(1)
        milieu = self.milieu
        мир = _войти_bpy(milieu)
        группа = self._узел or мир.контейнер

        def все():
            out = []
            for nd in группа.children:
                if isinstance(nd.payload, _m.Empty):
                    к = Collection(milieu)
                    к._узел = nd
                    out.append((nd.name, к))
            return out

        def связать(к):
            if not isinstance(к, Collection) or к._узел is None:
                _не_тот_тип("children.link takes bpy.data.collections.new(name)")
            _делать(milieu, lambda: мир.сцена.set_parent(к._узел, группа))
        return _коллекция(milieu, все, link=связать)


# ── композитор → цепочка постпроцесса micro3d ──

_НОДЫ_КОМПОЗИТОРА = {
    "CompositorNodeRLayers": "Render Layers", "CompositorNodeComposite": "Composite",
    "CompositorNodeViewer": "Viewer", "CompositorNodeGlare": "Glare",
    "CompositorNodeDenoise": "Denoise", "CompositorNodeLensdist": "Lens Distortion",
    "CompositorNodeColorBalance": "Color Balance", "CompositorNodeCurveRGB": "RGB Curves",
    "CompositorNodeHueSat": "Hue Saturation Value", "CompositorNodeBrightContrast": "Bright/Contrast",
    "CompositorNodeFilter": "Filter", "CompositorNodeScale": "Scale",
    "CompositorNodeExposure": "Exposure", "CompositorNodeGamma": "Gamma",
}
_ВХОДЫ_КОМПОЗИТОРА = {
    "CompositorNodeGlare": {"Image": None},
    "CompositorNodeDenoise": {"Image": None, "Normal": None, "Albedo": None},
    "CompositorNodeLensdist": {"Image": None, "Distortion": 0.0, "Dispersion": 0.0},
    "CompositorNodeColorBalance": {"Image": None, "Fac": 1.0},
    "CompositorNodeCurveRGB": {"Image": None, "Fac": 1.0},
    "CompositorNodeHueSat": {"Image": None, "Hue": 0.5, "Saturation": 1.0, "Value": 1.0,
                             "Fac": 1.0},
    "CompositorNodeBrightContrast": {"Image": None, "Bright": 0.0, "Contrast": 0.0},
    "CompositorNodeFilter": {"Image": None, "Fac": 1.0},
    "CompositorNodeScale": {"Image": None, "X": 1.0, "Y": 1.0},
    "CompositorNodeExposure": {"Image": None, "Exposure": 0.0},
    "CompositorNodeGamma": {"Image": None, "Gamma": 1.0},
    "CompositorNodeComposite": {"Image": None, "Alpha": 1.0},
    "CompositorNodeViewer": {"Image": None, "Alpha": 1.0},
    "CompositorNodeRLayers": {},
}


class _УзелКомпозитора(_УзелBpy):
    def __init__(self, тип, имя):
        self.тип = тип
        self.имя = имя
        self.входы = {k: _СокетBpy(self, k, v) for k, v in _ВХОДЫ_КОМПОЗИТОРА[тип].items()}
        выходы = {"Image": None} if тип != "CompositorNodeComposite" else {}
        if тип == "CompositorNodeRLayers":
            выходы = {"Image": None, "Alpha": None, "Depth": None, "Normal": None}
        self.выходы = {k: _СокетBpy(self, k, v, True) for k, v in выходы.items()}
        self.location = (0.0, 0.0)
        self.свойства = {"glare_type": "STREAKS", "threshold": 1.0, "size": 8,
                         "filter_type": "SOFTEN", "label": "", "image": None}


def _проверить_ноду_композитора(тип):
    if тип in _НОДЫ_КОМПОЗИТОРА:
        return тип
    по_имени = {v: k for k, v in _НОДЫ_КОМПОЗИТОРА.items()}
    if тип in по_имени:
        return по_имени[тип]
    _отказ("compositor nodes here: %s" % ", ".join(sorted(_НОДЫ_КОМПОЗИТОРА)))


class _ДеревоКомпозитора(_ДеревоBpy):
    def __init__(self):
        super().__init__("compositor")
        rl = _УзелКомпозитора("CompositorNodeRLayers", "Render Layers")
        comp = _УзелКомпозитора("CompositorNodeComposite", "Composite")
        self.узлы = [rl, comp]
        self.связи = [(rl.выходы["Image"], comp.входы["Image"])]

    def имя_для(self, тип):
        основа = _НОДЫ_КОМПОЗИТОРА[тип]
        имя = основа
        k = 1
        while self.узел(имя) is not None:
            имя = "%s.%03d" % (основа, k)
            k += 1
        return имя


def _цепочка_композитора(с):
    """Узлы от Render Layers до Composite → звенья постпроцесса micro3d по порядку."""
    д = с.композитор
    if д is None or not с.рендер["use_nodes"]:
        return []
    comp = None
    for у in д.узлы:
        if у.тип == "CompositorNodeComposite":
            comp = у
    if comp is None:
        _отказ("the compositor needs a Composite output connected to Render Layers")
    цепь = []
    у = comp
    встречались = {comp}
    while True:
        ист = д.источник(у.входы.get("Image")) if "Image" in у.входы else None
        if ист is None:
            _отказ("the compositor Image chain is disconnected at %r" % у.имя)
        у = ист.узел
        if у.тип == "CompositorNodeRLayers":
            break
        if у in встречались:
            _отказ("the compositor Image chain has a cycle at %r" % у.имя)
        if len(цепь) >= _МАКС_ЭФФЕКТОВ_СЦЕНЫ:
            _отказ("the compositor Image chain supports up to %d effects" % _МАКС_ЭФФЕКТОВ_СЦЕНЫ)
        встречались.add(у)
        цепь.append(у)
    цепь.reverse()
    звенья = []
    for у in цепь:
        т, св, вх = у.тип, у.свойства, у.входы
        if т == "CompositorNodeGlare":
            if св["glare_type"] in ("BLOOM", "FOG_GLOW"):
                звенья.append(_m.Bloom(threshold=float(св["threshold"]), intensity=0.15,
                                       radius=int(max(4, float(св["size"]) * 2))))
            else:
                звенья.append(_m.Glare(threshold=float(св["threshold"]), intensity=0.1,
                                       streaks=6 if св["glare_type"] == "SIMPLE_STAR" else 4))
        elif т == "CompositorNodeDenoise":
            звенья.append(_m.Denoise())
        elif т == "CompositorNodeLensdist":
            звенья.append(_m.ChromaticAberration(pixels=float(вх["Dispersion"].значение) * 20.0))
        elif т == "CompositorNodeHueSat":
            звенья.append(_m.Saturation(s=float(вх["Saturation"].значение)))
        elif т == "CompositorNodeBrightContrast":
            звенья.append(_m.Contrast(c=1.0 + float(вх["Contrast"].значение) / 100.0))
        elif т == "CompositorNodeFilter":
            if св["filter_type"] != "SHARPEN":
                _отказ("the compositor Filter supports SHARPEN here")
            звенья.append(_m.Sharpen(amount=float(вх["Fac"].значение)))
        elif т == "CompositorNodeExposure":
            k = 2.0 ** float(вх["Exposure"].значение)
            звенья.append(_m.Levels(in_white=1.0 / k))
        elif т == "CompositorNodeGamma":
            звенья.append(_m.Levels(gamma=1.0 / max(1e-3, float(вх["Gamma"].значение))))
        elif т == "CompositorNodeScale":
            звенья.append(_m.Resample(scale=float(вх["X"].значение)))
        else:
            _отказ("the compositor cannot translate %s in the Image chain" % т)
    return звенья


def _сохранить_композитор(milieu, мир, сцена=None):
    с = мир.bpy
    if с is not None and с.рендер["use_nodes"]:
        цепь = _цепочка_композитора(с)
        if any(isinstance(звено, _m.Resample) for звено in цепь):
            _отказ("compositor Scale changes output size; set resolution on the render request to save the scene")
        if сцена is None:
            _делать(milieu, мир.сцена.set_postprocess, цепь, менять=False)
        else:
            сцена.set_postprocess(цепь)


def _рендер_bpy(milieu, путь=None):
    """bpy.ops.render.render: камера сцены, движок → рендерер, композитор → постпроцесс."""
    мир = _войти_bpy(milieu)
    с = _bpy(мир)
    _освежить_материалы(milieu)
    р = с.рендер
    k = р["resolution_percentage"] / 100.0
    w = max(1, int(round(р["resolution_x"] * k)))
    h = max(1, int(round(р["resolution_y"] * k)))
    кам_узел = _найти_узел(мир, с.камера_сцены) if с.камера_сцены is not None else None
    if кам_узел is None:
        _отказ("there is no camera: add one with bpy.ops.object.camera_add(...) and set "
               "bpy.context.scene.camera = obj")
    рендерер = _СВОИ_РЕНДЕРЕРЫ.get(р["m3d_renderer"]) if р["m3d_renderer"] else \
        _ДВИЖКИ[р["engine"]]
    samples = None
    seconds = None
    passes = None
    seed = None
    пост = list(_цепочка_композитора(с))
    if р["engine"] == "CYCLES" and рендерер in ("pathtrace", "progressive"):
        n = max(1, int(р["cycles_samples"]))
        samples = max(1, min(64, int(math.ceil(math.sqrt(n)))))
        seed = р["cycles_seed"]
        if р["cycles_time_limit"] and р["cycles_time_limit"] > 0:
            рендерер = "progressive"
            seconds = float(р["cycles_time_limit"])
            samples = 1
        if р["cycles_denoise"]:
            пост.insert(0, _m.Denoise())
        if samples > 8 and рендерер == "pathtrace":
            мир.журнал.append("render: %d Cycles samples → %d×%d per pixel here; for a quick "
                              "look set scene.cycles.samples = 16" % (n, samples, samples))
    elif рендерер == "raytrace" and р.get("eevee_samples", 64) > 16:
        samples = 2
    if р["use_bloom"]:
        пост.append(_m.Bloom())
    режим = {"FACES": _m.face_markup(), "MATERIALS": _m.material_markup()}.get(р["m3d_mode"])
    background = (0.0, 0.0, 0.0, 0.0) if р["film_transparent"] else None
    lighting = "default" if р["engine"] == "BLENDER_WORKBENCH" else None
    стекло = None
    with _ВызовРендера("bpy.ops.render.render"):
        кадр, _ = _кадр_сцены(milieu, мир, рендерер, None, кам_узел, (w, h), режим, samples,
                              пост or None, None, lighting, стекло, background, р["cycles_max_bounces"]
                              if рендерер in ("pathtrace", "raytrace", "progressive") else None,
                              seconds, passes, seed=seed, use_scene_exposure=р["engine"] != "BLENDER_WORKBENCH",
                              use_scene_postprocess=False if р["use_nodes"] else None)
    # Загруженная текстура может иметь то же имя. Сохранить её запись и все
    # ссылки на неё. Повторный рендер обновляет только настоящий буфер кадра.
    имя = "Render Result"
    rr = с.картинки.get(имя)
    if rr is None or rr.кадр is None:
        if rr is not None:
            milieu.organism.stress(1 + len(с.картинки))
            rr.имя = _уникальное(с.картинки, имя)
            с.картинки[rr.имя] = rr
        rr = с.картинки[имя] = _КартинкаBpy(имя)
    с.последний_кадр = rr.кадр = кадр
    if путь is not None:
        _сохранить_кадр(milieu, кадр, путь, _формат_файла(р))
    if р["use_freestyle"] and путь is not None:
        _делать(milieu, lambda: None, менять=False)
        svg = M3dModule(milieu).svg(size=(w, h), stroke_width=float(р["line_thickness"]))
        _записать_файл(milieu, путь.rsplit(".", 1)[0] + ".svg", svg.encode("utf-8"))
        мир.журнал.append("render: Freestyle lines were saved as %s next to the picture" %
                          (путь.rsplit(".", 1)[0] + ".svg"))
    return кадр


def _формат_файла(р):
    return {"PNG": "png", "OPEN_EXR": "exr", "OPEN_EXR_MULTILAYER": "exr",
            "HDR": "hdr"}.get(р["file_format"], "png")


def _путь_рендера(р):
    путь = р["filepath"] or "/tmp/"
    if путь.startswith("//"):
        путь = путь[2:]
    if путь.endswith("/") or путь.endswith("\\"):
        путь = путь + "%04d" % р["frame_current"]
    if р.get("use_file_extension", True) and not _расширение(путь):
        путь += "." + _формат_файла(р)
    return путь


@typhon_type
class BpyOpsRender:
    """bpy.ops.render."""

    TYPHON_MODULE = "bpy.ops.render"

    TYPHON_DESCRIPTION = (
        "bpy.ops.render.render(write_still=True) renders the scene camera to "
        "scene.render.filepath with the chosen engine: BLENDER_WORKBENCH — fast "
        "projection, BLENDER_EEVEE(_NEXT) — on the video card (shadows, reflections), CYCLES "
        "— path tracing (scene.cycles.samples and scene.cycles.seed). The result is also "
        "bpy.data.images.get('Render Result').")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("Render the scene; write_still=True saves it to scene.render.filepath.")
    def render(self, animation: bool = False, write_still: bool = False,
               use_viewport: bool = False, layer: str = "", scene: str = "") -> set:
        self.milieu.organism.stress(1)
        if animation:
            _отказ("there is no animation here; render one frame with write_still=True")
        мир = _войти_bpy(self.milieu)
        р = _bpy(мир).рендер
        путь = _путь_рендера(р) if write_still else None
        _рендер_bpy(self.milieu, путь)
        return _ГОТОВО

    @typhon_visible("Viewport render — the same as render with the Workbench look here.")
    def opengl(self, animation: bool = False, write_still: bool = False,
               view_context: bool = True) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        р = _bpy(мир).рендер
        старый = р["engine"]
        р["engine"] = "BLENDER_WORKBENCH"
        try:
            self.render(False, write_still)
        finally:
            р["engine"] = старый
        return _ГОТОВО


# ── экспорт и импорт: старые и новые имена ──

def _выбранные_для_экспорта(мир, use_selection):
    if not use_selection:
        return None
    с = _bpy(мир)
    узлы = [nd for nd in (_найти_узел(мир, i) for i in с.выделенные) if nd is not None]
    if not узлы:
        _отказ("nothing is selected to export; select objects or set use_selection=False")
    return узлы


def _оси_файла(forward, up, scale=1.0):
    if (forward, up) not in (("Y", "Z"), ("NEGATIVE_Z", "Y"), ("-Z", "Y")):
        _отказ("supported forward/up pairs: Y/Z, NEGATIVE_Z/Y")
    if _число(scale, "global_scale") != 1.0:
        _отказ("global_scale must be 1. Apply the desired scale to the objects before export.")
    return up


def _без_опций(options):
    if options:
        _отказ("unsupported file options: %s" % ", ".join(sorted(options)[:32]))


def _экспорт_bpy(milieu, путь, use_selection=False, up="Z", расширение=None, **options):
    if расширение is not None:
        if not _расширение(путь):
            путь += расширение
        elif _расширение(путь) != расширение:
            _отказ("use the %s extension with this exporter" % расширение)
    мир = _войти_bpy(milieu)
    _освежить_материалы(milieu)
    узлы = _выбранные_для_экспорта(мир, _флаг(use_selection, "use_selection"))
    if up == "Y" and _расширение(путь) in (".obj", ".stl", ".ply"):
        with _маски.in_lib_axes(мир.сцена, мир.контейнер, axes="file"):
            отчёт = _экспорт(milieu, мир, путь, узлы, **options)
    else:
        отчёт = _экспорт(milieu, мир, путь, узлы, **options)
    мир.журнал.append(отчёт)
    return _ГОТОВО


def _импорт_bpy(milieu, путь, расширения, up=None):
    if _расширение(путь) not in расширения:
        _отказ("this importer reads %s" % ", ".join(расширения))
    мир = _войти_bpy(milieu)
    узлы = _импорт(milieu, мир, путь, up=up)
    с = _bpy(мир)
    с.выделенные = [nd.id for nd in узлы]
    if узлы:
        с.активный = узлы[0].id
    return _ГОТОВО


@typhon_type
class BpyOpsIO:
    """Импорт и экспорт bpy.ops.wm / export_scene / import_scene / export_mesh / import_mesh."""

    TYPHON_MODULE = "bpy.ops"

    TYPHON_DESCRIPTION = (
        "File operators under their Blender names, old and new: wm.stl_export / "
        "export_mesh.stl, wm.stl_import / import_mesh.stl, wm.obj_export / export_scene.obj, "
        "wm.obj_import / import_scene.obj, export_scene.gltf (export_format 'GLB' or "
        "'GLTF_SEPARATE'), import_scene.gltf, wm.ply_export / export_mesh.ply, wm.ply_import "
        "/ import_mesh.ply, export_mesh.threemf / import_mesh.threemf, "
        "import_scene.autodesk_3ds, import_scene.dxf. use_selection exports only the "
        "selected objects.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._пространство = "wm"

    def _нет(self, что):
        _отказ(что)

    # wm — новые имена
    @typhon_visible("Binary STL with evaluated modifiers. Scale 1. Forward/up Y/Z or NEGATIVE_Z/Y.")
    def stl_export(self, filepath: str = "", export_selected_objects: bool = False,
                   ascii_format: bool = False, global_scale: float = 1.0,
                   forward_axis: str = "Y", up_axis: str = "Z", apply_modifiers: bool = True) -> set:
        self.milieu.organism.stress(1)
        if ascii_format or not apply_modifiers:
            _отказ("STL is binary with modifiers applied. Use ascii_format=False and apply_modifiers=True.")
        return _экспорт_bpy(self.milieu, _строка(filepath, "filepath"), export_selected_objects,
                            _оси_файла(forward_axis, up_axis, global_scale), ".stl")

    @typhon_visible("Import STL (Blender 4.1+ name).")
    def stl_import(self, filepath: str = "", global_scale: float = 1.0,
                   forward_axis: str = "Y", up_axis: str = "Z") -> set:
        self.milieu.organism.stress(1)
        return _импорт_bpy(self.milieu, _строка(filepath, "filepath"), (".stl",),
                           _оси_файла(forward_axis, up_axis, global_scale).lower())

    @typhon_visible("Export OBJ with MTL (Blender 4 name; Y up by default, as Blender).")
    def obj_export(self, filepath: str = "", export_selected_objects: bool = False,
                   forward_axis: str = "NEGATIVE_Z", up_axis: str = "Y",
                   export_materials: bool = True, apply_modifiers: bool = True,
                   global_scale: float = 1.0) -> set:
        self.milieu.organism.stress(1)
        if not export_materials or not apply_modifiers:
            _отказ("OBJ requires export_materials=True and apply_modifiers=True.")
        return _экспорт_bpy(self.milieu, _строка(filepath, "filepath"), export_selected_objects,
                            _оси_файла(forward_axis, up_axis, global_scale), ".obj")

    @typhon_visible("Import OBJ (Blender 4 name; Y up by default, as Blender).")
    def obj_import(self, filepath: str = "", forward_axis: str = "NEGATIVE_Z",
                   up_axis: str = "Y", global_scale: float = 1.0) -> set:
        self.milieu.organism.stress(1)
        return _импорт_bpy(self.milieu, _строка(filepath, "filepath"), (".obj",),
                           _оси_файла(forward_axis, up_axis, global_scale).lower())

    @typhon_visible("PLY with polygons. ascii_format=True writes text. Forward/up Y/Z or NEGATIVE_Z/Y.")
    def ply_export(self, filepath: str = "", export_selected_objects: bool = False,
                   ascii_format: bool = False, forward_axis: str = "Y",
                   up_axis: str = "Z") -> set:
        self.milieu.organism.stress(1)
        return _экспорт_bpy(self.milieu, _строка(filepath, "filepath"), export_selected_objects,
                            _оси_файла(forward_axis, up_axis), ".ply", binary=not _флаг(ascii_format, "ascii_format"))

    @typhon_visible("Import PLY (Blender 4 name).")
    def ply_import(self, filepath: str = "", forward_axis: str = "Y", up_axis: str = "Z") -> set:
        self.milieu.organism.stress(1)
        return _импорт_bpy(self.milieu, _строка(filepath, "filepath"), (".ply",),
                           _оси_файла(forward_axis, up_axis).lower())

    @typhon_visible("rare::.blend files are not available here; the lossless file is .m3d "
                    "(m3d.save).")
    def save_as_mainfile(self, filepath: str = "", check_existing: bool = True,
                         copy: bool = False) -> set:
        self.milieu.organism.stress(1)
        _отказ(_НЕТ_ФОРМАТА[".blend"])

    @typhon_visible("rare::.blend files are not available here; save with m3d.save('scene.m3d').")
    def save_mainfile(self, filepath: str = "") -> set:
        self.milieu.organism.stress(1)
        _отказ(_НЕТ_ФОРМАТА[".blend"])

    @typhon_visible("rare::.blend files are not available here; load .m3d with m3d.load or "
                    ".glb with import_scene.gltf.")
    def open_mainfile(self, filepath: str = "") -> set:
        self.milieu.organism.stress(1)
        _отказ(_НЕТ_ФОРМАТА[".blend"])

    @typhon_visible("Start from an empty scene (use_empty=True) or from the default cube, "
                    "camera and light.")
    def read_homefile(self, use_empty: bool = False, app_template: str = "") -> set:
        self.milieu.organism.stress(1)
        return _сброс_сцены(self.milieu, _флаг(use_empty, "use_empty"))

    @typhon_visible("Start from an empty scene (use_empty=True) or from the factory scene.")
    def read_factory_settings(self, use_empty: bool = False) -> set:
        self.milieu.organism.stress(1)
        return _сброс_сцены(self.milieu, _флаг(use_empty, "use_empty"))

    # старые имена (export_scene / import_scene / export_mesh / import_mesh)
    @typhon_visible("Export glTF: export_format 'GLB' (one file) or 'GLTF_SEPARATE' (.gltf + "
                    ".bin + pictures). Y up. Geometry includes evaluated modifiers, materials, lights and cameras.")
    def gltf(self, filepath: str = "", export_format: str = "GLB", use_selection: bool = False,
             export_yup: bool = True, export_apply: bool = False, export_materials: str = "EXPORT",
             export_cameras: bool = True, export_lights: bool = True, **kw) -> set:
        self.milieu.organism.stress(1)
        _без_опций(kw)
        путь = _строка(filepath, "filepath")
        if self._пространство == "import_scene":
            return _импорт_bpy(self.milieu, путь, (".glb", ".gltf"))
        if export_format not in ("GLB", "GLTF_SEPARATE"):
            _отказ("export_format is GLB or GLTF_SEPARATE (.gltf plus resources)")
        if not export_yup or not export_cameras or not export_lights or export_materials != "EXPORT":
            _отказ("glTF uses Y up and exports materials, lights and cameras. Limit objects with use_selection.")
        return _экспорт_bpy(self.milieu, путь, use_selection,
                            расширение=".glb" if export_format == "GLB" else ".gltf")

    @typhon_visible("Export / import OBJ (old name export_scene.obj / import_scene.obj).")
    def obj(self, filepath: str = "", use_selection: bool = False, axis_forward: str = "-Z",
            axis_up: str = "Y", use_materials: bool = True, **kw) -> set:
        self.milieu.organism.stress(1)
        _без_опций(kw)
        путь = _строка(filepath, "filepath")
        if not use_materials:
            _отказ("OBJ requires use_materials=True")
        up = _оси_файла(axis_forward, axis_up)
        if self._пространство.startswith("import"):
            return _импорт_bpy(self.milieu, путь, (".obj",), up.lower())
        return _экспорт_bpy(self.milieu, путь, use_selection, up, ".obj")

    @typhon_visible("Export / import STL (old name export_mesh.stl / import_mesh.stl).")
    def stl(self, filepath: str = "", use_selection: bool = False, ascii: bool = False,
            global_scale: float = 1.0, axis_forward: str = "Y", axis_up: str = "Z", **kw) -> set:
        self.milieu.organism.stress(1)
        _без_опций(kw)
        путь = _строка(filepath, "filepath")
        if ascii:
            _отказ("binary STL only. Use ascii=False.")
        up = _оси_файла(axis_forward, axis_up, global_scale)
        if self._пространство.startswith("import"):
            return _импорт_bpy(self.milieu, путь, (".stl",), up.lower())
        return _экспорт_bpy(self.milieu, путь, use_selection, up, ".stl")

    @typhon_visible("Export / import PLY (old name export_mesh.ply / import_mesh.ply).")
    def ply(self, filepath: str = "", use_selection: bool = False, **kw) -> set:
        self.milieu.organism.stress(1)
        _без_опций(kw)
        путь = _строка(filepath, "filepath")
        up = "Z"
        if self._пространство.startswith("import"):
            return _импорт_bpy(self.milieu, путь, (".ply",), up.lower())
        return _экспорт_bpy(self.milieu, путь, use_selection, up, ".ply")

    @typhon_visible("Export / import 3MF (3MF add-on names export_mesh.threemf / "
                    "import_mesh.threemf).")
    def threemf(self, filepath: str = "", use_selection: bool = False, **kw) -> set:
        self.milieu.organism.stress(1)
        _без_опций(kw)
        путь = _строка(filepath, "filepath")
        up = "Z"
        if self._пространство.startswith("import"):
            return _импорт_bpy(self.milieu, путь, (".3mf",), None)
        return _экспорт_bpy(self.milieu, путь, use_selection, up, ".3mf")

    @typhon_visible("Import 3DS (import_scene.autodesk_3ds / import_scene.max3ds).")
    def autodesk_3ds(self, filepath: str = "", **kw) -> set:
        self.milieu.organism.stress(1)
        if not self._пространство.startswith("import"):
            _отказ("3DS can be read here but not written; export .obj or .glb")
        _без_опций(kw)
        return _импорт_bpy(self.milieu, _строка(filepath, "filepath"), (".3ds",), "z")

    @typhon_visible("Import 3DS (newer add-on name).")
    def max3ds(self, filepath: str = "", **kw) -> set:
        self.milieu.organism.stress(1)
        return self.autodesk_3ds(filepath, **kw)

    @typhon_visible("Import DXF outlines (import_scene.dxf).")
    def dxf(self, filepath: str = "", **kw) -> set:
        self.milieu.organism.stress(1)
        _без_опций(kw)
        путь = _строка(filepath, "filepath")
        up = "Z"
        if self._пространство.startswith("import"):
            return _импорт_bpy(self.milieu, путь, (".dxf",), up.lower())
        return _экспорт_bpy(self.milieu, путь, False, up, ".dxf")

    @typhon_visible("rare::FBX is not available here; export glTF: export_scene.gltf.")
    def fbx(self, filepath: str = "", **kw) -> set:
        self.milieu.organism.stress(1)
        _отказ(_НЕТ_ФОРМАТА[".fbx"])

    @typhon_visible("rare::USD is not available here; export glTF: export_scene.gltf.")
    def usd_export(self, filepath: str = "", **kw) -> set:
        self.milieu.organism.stress(1)
        _отказ(_НЕТ_ФОРМАТА[".usd"])

    @typhon_visible("rare::Collada is not available here; export glTF: export_scene.gltf.")
    def collada_export(self, filepath: str = "", **kw) -> set:
        self.milieu.organism.stress(1)
        _отказ(_НЕТ_ФОРМАТА[".dae"])


def _пространство_io(milieu, имя):
    о = BpyOpsIO(milieu)
    о._пространство = имя
    return о


def _сброс_сцены(milieu, пустая):
    мир = _мир(milieu)
    def сбросить():
        было = _маски.scene_inventory(мир.сцена, мир.контейнер)
        новая = _Сцена(мир.учёт)
        новая.check.on_render = False
        контейнер = _маски.container(новая)
        оси = _маски.prepare(новая)
        мир.сцена = новая
        мир.контейнер = контейнер
        мир.оси = оси
        мир.единицы = None
        мир.bpy = None
        мир.объекты.clear()
        мир.имена.clear()
        мир.знаки.clear()
        return было

    было = _делать(milieu, сбросить, менять=False)
    if пустая:
        _bpy(мир).стартовая = True
    else:
        _стартовая_сцена(milieu, мир)
    стало = _делать(milieu, _маски.scene_inventory, мир.сцена, мир.контейнер, менять=False)
    мир.журнал.append(_маски.assembly_text("empty scene" if пустая else "factory scene", было, стало))
    return _ГОТОВО


@typhon_type
class BpyOpsUV:
    """bpy.ops.uv."""

    TYPHON_MODULE = "bpy.ops.uv"

    TYPHON_DESCRIPTION = ("UV projections for image textures of the selected objects: "
                          "smart_project, cube_project, cylinder_project, sphere_project, unwrap.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    def _проекция(self, вид):
        мир = _войти_bpy(self.milieu)
        с = _bpy(мир)
        for nid in с.выделенные or ([с.активный] if с.активный else []):
            с.проекции[nid] = вид
        for материал in с.материалы.values():
            _грязный(с, материал)
        return _ГОТОВО

    @typhon_visible("Smart UV project (a box projection here).")
    def smart_project(self, angle_limit: float = 1.15, island_margin: float = 0.0,
                      **kw) -> set:
        self.milieu.organism.stress(1)
        return self._проекция("box")

    @typhon_visible("Cube projection, as Blender's cube_project.")
    def cube_project(self, cube_size: float = 2.0, **kw) -> set:
        self.milieu.organism.stress(1)
        return self._проекция("box")

    @typhon_visible("Cylinder projection, as Blender's cylinder_project.")
    def cylinder_project(self, **kw) -> set:
        self.milieu.organism.stress(1)
        return self._проекция("cylinder")

    @typhon_visible("Sphere projection, as Blender's sphere_project.")
    def sphere_project(self, **kw) -> set:
        self.milieu.organism.stress(1)
        return self._проекция("sphere")

    @typhon_visible("Unwrap: primitives already have UVs here; this keeps them.")
    def unwrap(self, method: str = "ANGLE_BASED", margin: float = 0.001, **kw) -> set:
        self.milieu.organism.stress(1)
        return self._проекция("uv")


@typhon_type
class BpyOpsTransform:
    """bpy.ops.transform."""

    TYPHON_MODULE = "bpy.ops.transform"

    TYPHON_DESCRIPTION = ("Transform the selected objects: translate(value=(x, y, z)), "
                          "rotate(value=angle, orient_axis='Z'), resize(value=(sx, sy, sz)).")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    def _все(self, мир):
        с = _bpy(мир)
        return [nd for nd in (_найти_узел(мир, i) for i in с.выделенные) if nd is not None]

    @typhon_visible("Move the selected objects by value, as Blender's transform.translate.")
    def translate(self, value: object = (0, 0, 0), **kw) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        if _bpy(мир).режим == "EDIT":
            _отказ("moving parts of a mesh in edit mode is not available here; use "
                   "extrude_region_move, or move the whole object in object mode")
        v = _к_вектору(value, "value")
        for nd in self._все(мир):
            п = _поза(мир, nd)
            п.loc = _сумма(п.loc, v)
            _делать(self.milieu, lambda п=п: п.применить(мир.сцена))
        return _ГОТОВО

    @typhon_visible("Turn the selected objects by value radians about orient_axis, as "
                    "Blender's transform.rotate.")
    def rotate(self, value: float = 0.0, orient_axis: str = "Z", **kw) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        ось = _ОСИ.get(orient_axis.upper())
        if ось is None:
            _отказ("orient_axis is 'X', 'Y' or 'Z'")
        q = _m.Quat.from_axis_angle(_m.Vec3(*ось), _число(value, "value"))
        for nd in self._все(мир):
            п = _поза(мир, nd)
            п.quat = _умн(q, п.поворот_маски())
            _делать(self.milieu, lambda п=п: п.применить(мир.сцена))
        return _ГОТОВО

    @typhon_visible("Scale the selected objects by value, as Blender's transform.resize.")
    def resize(self, value: object = (1, 1, 1), **kw) -> set:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        k = _вектор_или_число(value if not hasattr(value, "_кортеж") else value._кортеж(),
                              "value")
        for nd in self._все(мир):
            п = _поза(мир, nd)
            п.scale = tuple(п.scale[i] * k[i] for i in range(3))
            _делать(self.milieu, lambda п=п: п.применить(мир.сцена))
        return _ГОТОВО


@typhon_type
class BpyOpsM3d:
    """bpy.ops.m3d — сверх Blender."""

    TYPHON_MODULE = "bpy.ops.m3d"

    TYPHON_DESCRIPTION = ("bpy.ops.m3d (additionally available): report() — what the last actions "
                          "did to faces; bpy.ops.m3d.views(path='check.png') — the 9-view face "
                          "markup picture.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("The action report, as m3d.report().")
    def report(self) -> str:
        self.milieu.organism.stress(1)
        _освежить_материалы(self.milieu)
        return M3dModule(self.milieu).report()

    @typhon_visible("The 9-view markup picture, as m3d.views(); returns its path.")
    def views(self, path: str = "views.png", mode: str = "faces") -> str:
        self.milieu.organism.stress(1)
        _освежить_материалы(self.milieu)
        M3dModule(self.milieu).views(path=path, mode=mode)
        return path


# ═════════════════════════ bpy: данные ламп и камер (фасады) ═════════════════════════

def _фасад_лампы(milieu, д):
    ф = Light(milieu)
    ф._д = д
    return ф


def _поле_данных(имя, тип, обновить):
    def взять(self):
        self.milieu.organism.stress(1)
        v = getattr(self._д, имя)
        return tuple(v) if isinstance(v, list) else v
    взять.__annotations__["return"] = _ЗНАЧЕНИЕ

    def поставить(self, значение):
        self.milieu.organism.stress(1)
        if hasattr(значение, "_кортеж"):
            значение = значение._кортеж()
        if тип is float:
            значение = _число(значение, имя)
        elif тип is bool:
            значение = _флаг(значение, имя)
        elif тип is str:
            значение = _строка(значение, имя)
        elif тип is tuple:
            значение = tuple(_число(x, имя) for x in значение)
        # проверка и перевод — общей либой масок (те же правила у тулов модуля)
        _без_чужих_слов(self._д.set, **{имя: значение})
        обновить(self)
    return property(взять, поставить)


def _обновить_лампу_ф(self):
    мир = _мир(self.milieu)
    _делать(self.milieu, lambda: _обновить_лампу(мир, self._д))


def _обновить_камеру_ф(self):
    мир = _мир(self.milieu)

    def обновить():
        for nid in self._д.узлы:
            nd = _найти_узел(мир, nid)
            if nd is not None:
                nd.payload = self._д.камера()
                мир.сцена.set_transform(nd)
    _делать(self.milieu, обновить)


@typhon_type
class Light:
    """Данные лампы."""

    TYPHON_QUALNAME = "bpy.types.Light"

    @typhon_repr
    def _repr(self):
        self.milieu.organism.stress(1)
        return "bpy.data.lights[%r]" % self.name

    TYPHON_DESCRIPTION = (
        "Light data (obj.data of a light): type ('POINT', 'SUN', 'SPOT', 'AREA'), energy "
        "(watts; sun — strength in W/m²), color, use_shadow, shadow_soft_size, spot_size and "
        "spot_blend (spot), size, size_y and shape (area), angle (sun) — writable.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._д = None

    @typhon_visible("Name of the light data.")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        return self._д.name


for _имя_п, _тип_п in (("type", str), ("energy", float), ("color", tuple), ("use_shadow", bool),
                       ("shadow_soft_size", float), ("spot_size", float),
                       ("spot_blend", float), ("size", float), ("size_y", float),
                       ("shape", str), ("angle", float)):
    setattr(Light, _имя_п, typhon_visible("Light setting %s (writable)." % _имя_п)(
        _поле_данных(_имя_п, _тип_п, _обновить_лампу_ф)))


@typhon_type
class Camera:
    """Данные камеры."""

    TYPHON_QUALNAME = "bpy.types.Camera"

    @typhon_repr
    def _repr(self):
        self.milieu.organism.stress(1)
        return "bpy.data.cameras[%r]" % self.name

    TYPHON_DESCRIPTION = (
        "Camera data (obj.data of a camera): type ('PERSP', 'ORTHO', 'PANO'), lens (mm), "
        "sensor_width, sensor_height, sensor_fit, shift_x, shift_y, clip_start, clip_end, "
        "ortho_scale, panorama_type ('EQUIRECTANGULAR', 'FISHEYE_EQUIDISTANT', "
        "'FISHEYE_EQUISOLID'), fisheye_fov, angle, dof (use_dof, focus_distance, "
        "aperture_fstop) — writable.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._д = None

    @typhon_visible("Name of the camera data.")
    @property
    def name(self) -> str:
        self.milieu.organism.stress(1)
        return self._д.name

    @typhon_visible("Depth of field settings: use_dof, focus_distance, aperture_fstop.")
    @property
    def dof(self) -> "Camera":
        self.milieu.organism.stress(1)
        return self

    @typhon_visible("Lens angle in radians (writable; sets the lens).")
    @property
    def angle(self) -> float:
        self.milieu.organism.stress(1)
        return 2.0 * math.atan(self._д.sensor_width / (2.0 * self._д.lens))

    @angle.setter
    def angle(self, v):
        self.milieu.organism.stress(1)
        a = _число(v, "angle")
        self._д.lens = self._д.sensor_width / (2.0 * math.tan(a / 2.0))
        _обновить_камеру_ф(self)


for _имя_п, _тип_п in (("type", str), ("lens", float), ("sensor_width", float),
                       ("sensor_height", float), ("sensor_fit", str), ("shift_x", float),
                       ("shift_y", float), ("clip_start", float), ("clip_end", float),
                       ("ortho_scale", float), ("panorama_type", str), ("fisheye_fov", float),
                       ("use_dof", bool), ("focus_distance", float), ("aperture_fstop", float)):
    setattr(Camera, _имя_п, typhon_visible("Camera setting %s (writable)." % _имя_п)(
        _поле_данных(_имя_п, _тип_п, _обновить_камеру_ф)))


# ═════════════════════════ bpy.data, bpy.context ═════════════════════════

def _объекты(milieu):
    мир = _войти_bpy(milieu)
    с = _bpy(мир)

    def все():
        return [(nd.name, _объект(milieu, nd)) for nd in мир.узлы()]

    def новый(name="Object", object_data=None):
        имя = _строка(name, "name")
        узел_ref = []

        def создать():
            if object_data is None:
                узел = мир.сцена.add_empty(name=мир.имя(имя), parent=мир.контейнер)
            elif isinstance(object_data, Light):
                узел = _новый_объект_лампы(мир, имя, object_data._д)
            elif isinstance(object_data, Camera):
                узел = _новый_объект_камеры(мир, имя, object_data._д)
                if с.камера_сцены is None:
                    _назначить_камеру(мир, узел)
            elif isinstance(object_data, Mesh):
                исходный = object_data._узел
                if исходный.name.startswith("__mesh_data__"):
                    узел = исходный
                    узел.name = мир.имя(имя)
                    мир.сцена.set_parent(узел, мир.контейнер)
                else:
                    узел = мир.сцена.add(_копия(milieu, исходный.payload),
                                         parent=мир.контейнер, name=мир.имя(имя))
                    мир.объекты[узел.id] = _Поза(узел, _поза(мир, исходный).фикс)
            else:
                _не_тот_тип("objects.new takes mesh, light or camera data, or None")
            _поза(мир, узел)
            узел_ref.append(узел)
        _делать(milieu, создать)
        return _объект(milieu, узел_ref[0])

    def убрать(obj):
        узел = _узел(мир, obj)

        def удалить():
            # как в Blender: потомки остаются на своих местах (общая либа масок)
            _блендер.delete(мир.сцена, узел, children=False)
            if узел.id in с.выделенные:
                с.выделенные.remove(узел.id)
            if с.активный == узел.id:
                с.активный = None
            if с.камера_сцены == узел.id:
                с.камера_сцены = None
        _делать(milieu, удалить)
    return _коллекция(milieu, все, new=новый, remove=убрать)


@typhon_type
class BlendData:
    """bpy.data."""

    TYPHON_QUALNAME = "bpy.types.BlendData"

    TYPHON_DESCRIPTION = (
        "Blender data: objects, meshes, materials, lights, cameras, images, worlds, "
        "collections, scenes — each a collection with get(name), values(), new(...), "
        "remove(item); images.load(path); fonts.load(path) or fonts[family].")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("All objects: get('Cube'), values(), new(name, data), remove(obj).")
    @property
    def objects(self) -> "bpy_prop_collection":
        self.milieu.organism.stress(1)
        return _объекты(self.milieu)

    @typhon_visible("Mesh data: new(name) gives empty mesh data for from_pydata().")
    @property
    def meshes(self) -> "bpy_prop_collection":
        self.milieu.organism.stress(1)
        milieu = self.milieu
        мир = _войти_bpy(milieu)

        def все():
            out = []
            for nd in мир.узлы():
                if _тип_объекта(nd) == "MESH":
                    м = Mesh(milieu)
                    м._узел = nd
                    out.append((_bpy(мир).меши_узлов.get(nd.id, nd.name), м))
            return out

        def новый(name="Mesh"):
            узел_ref = []

            def создать():
                узел = мир.сцена.add_empty(name="__mesh_data__" + _строка(name, "name"),
                                           parent=мир.сцена.root)
                мир.объекты[узел.id] = _Поза(узел, False)
                _bpy(мир).меши_узлов[узел.id] = name
                узел_ref.append(узел)
            _делать(milieu, создать, менять=False)
            м = Mesh(milieu)
            м._узел = узел_ref[0]
            return м

        def убрать(м):
            if isinstance(м, Mesh) and м._узел in list(мир.сцена.iter_nodes()):
                _делать(milieu, lambda: мир.сцена.remove_node(м._узел))
        return _коллекция(milieu, все, new=новый, remove=убрать)

    @typhon_visible("Materials: new(name='Mat') — then use_nodes = True.")
    @property
    def materials(self) -> "bpy_prop_collection":
        self.milieu.organism.stress(1)
        milieu = self.milieu
        мир = _войти_bpy(milieu)
        с = _bpy(мир)

        for узел in мир.узлы():
            _слоты_узла(мир, узел)

        def все():
            return [(имя, _фасад_материала(milieu, имя)) for имя in с.материалы]

        def новый(name="Material"):
            имя = _новый_материал(мир, _строка(name, "name"))
            return _фасад_материала(milieu, имя)

        def убрать(mat):
            if isinstance(mat, Material) and mat._имя in с.материалы:
                del с.материалы[mat._имя]
                for nid, слоты in с.слоты.items():
                    if mat._имя in слоты:
                        с.слоты[nid] = [x if x != mat._имя else None for x in слоты]
                        nd = _найти_узел(мир, nid)
                        if nd is not None:
                            _назначить_материалы(milieu, nd)
        return _коллекция(milieu, все, new=новый, remove=убрать)

    @typhon_visible("Light data: new(name, type='POINT'), then bpy.data.objects.new(name, data).")
    @property
    def lights(self) -> "bpy_prop_collection":
        self.milieu.organism.stress(1)
        milieu = self.milieu
        с = _bpy(_войти_bpy(milieu))

        def все():
            return [(k, _фасад_лампы(milieu, д)) for k, д in с.лампы.items()]

        def новый(name="Light", type="POINT"):
            if type not in ("POINT", "SUN", "SPOT", "AREA"):
                _отказ("light types: 'POINT', 'SUN', 'SPOT', 'AREA'")
            имя = _уникальное(с.лампы, _строка(name, "name"))
            с.лампы[имя] = _ДанныеЛампы(имя, type)
            return _фасад_лампы(milieu, с.лампы[имя])
        return _коллекция(milieu, все, new=новый)

    @typhon_visible("Camera data: new(name), then bpy.data.objects.new(name, data).")
    @property
    def cameras(self) -> "bpy_prop_collection":
        self.milieu.organism.stress(1)
        milieu = self.milieu
        с = _bpy(_войти_bpy(milieu))

        def все():
            out = []
            for k, д in с.камеры.items():
                ф = Camera(milieu)
                ф._д = д
                out.append((k, ф))
            return out

        def новый(name="Camera"):
            имя = _уникальное(с.камеры, _строка(name, "name"))
            с.камеры[имя] = _ДанныеКамеры(имя)
            ф = Camera(milieu)
            ф._д = с.камеры[имя]
            return ф
        return _коллекция(milieu, все, new=новый)

    @typhon_visible("Outline fonts: load(filepath) or look up a family such as fonts['serif'].")
    @property
    def fonts(self) -> "BlendDataFonts":
        self.milieu.organism.stress(1)
        return BlendDataFonts(self.milieu)

    @typhon_visible("Images: load(filepath) reads PNG, JPEG, HDR or EXR; get('Render Result') "
                    "after a render.")
    @property
    def images(self) -> "BlendDataImages":
        self.milieu.organism.stress(1)
        return BlendDataImages(self.milieu)

    @typhon_visible("Worlds: new(name); assign with scene.world = w.")
    @property
    def worlds(self) -> "bpy_prop_collection":
        self.milieu.organism.stress(1)
        milieu = self.milieu
        с = _bpy(_войти_bpy(milieu))

        def все():
            out = []
            for k in с.миры:
                w = World(milieu)
                w._имя = k
                out.append((k, w))
            return out

        def новый(name="World"):
            имя = _уникальное(с.миры, _строка(name, "name"))
            с.миры[имя] = _МирBpy(имя)
            w = World(milieu)
            w._имя = имя
            return w
        return _коллекция(milieu, все, new=новый)

    @typhon_visible("Collections (groups of objects): new(name), then "
                    "scene.collection.children.link(col) and col.objects.link(obj).")
    @property
    def collections(self) -> "bpy_prop_collection":
        self.milieu.organism.stress(1)
        milieu = self.milieu
        мир = _войти_bpy(milieu)

        def все():
            out = []
            for nd in мир.узлы():
                if isinstance(nd.payload, _m.Empty):
                    к = Collection(milieu)
                    к._узел = nd
                    out.append((nd.name, к))
            return out

        def новый(name="Collection"):
            узел_ref = []
            _делать(milieu, lambda: узел_ref.append(мир.сцена.add_empty(
                name=мир.имя(_строка(name, "name")), parent=мир.контейнер)))
            к = Collection(milieu)
            к._узел = узел_ref[0]
            _поза(мир, узел_ref[0])
            return к
        return _коллекция(milieu, все, new=новый)

    @typhon_visible("Scenes: there is one, 'Scene'.")
    @property
    def scenes(self) -> "bpy_prop_collection":
        self.milieu.organism.stress(1)
        milieu = self.milieu
        return _коллекция(milieu, lambda: [("Scene", Scene(milieu))])




def _сортированная_коллекция(имя, печать):
    """bpy.data.<имя>: по имени и с печатью Blender (`<bpy_collection[3], BlendDataObjects>`)."""
    старое = BlendData.__dict__[имя]
    f = старое.fget

    def получить(self):
        к = f(self)
        if isinstance(к, bpy_prop_collection):
            к._сорт = True
            к._печать = печать
        return к
    получить.__name__ = f.__name__
    получить.__qualname__ = f.__qualname__
    получить.__annotations__ = dict(f.__annotations__)
    получить.__dict__.update(f.__dict__)
    setattr(BlendData, имя, property(получить))


for _имя, _печать in (("objects", "BlendDataObjects"), ("meshes", "BlendDataMeshes"),
                      ("materials", "BlendDataMaterials"), ("lights", "BlendDataLights"),
                      ("cameras", "BlendDataCameras"), ("worlds", "BlendDataWorlds"),
                      ("collections", "BlendDataCollections"), ("scenes", "BlendDataScenes")):
    if isinstance(BlendData.__dict__.get(_имя), property):
        _сортированная_коллекция(_имя, _печать)

@typhon_type
class BlendDataImages:
    """bpy.data.images."""

    TYPHON_QUALNAME = "bpy.types.BlendDataImages"

    TYPHON_DESCRIPTION = ("Images: load(filepath), images['Render Result'], get(name), "
                          "len(images), for img in images, values(), keys().")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    def _с(self):
        return _bpy(_войти_bpy(self.milieu))

    def _ф(self, к):
        ф = Image(self.milieu)
        ф._к = к
        return ф

    @typhon_visible("Read an image file (PNG, JPEG, HDR, EXR), as images.load.")
    def load(self, filepath: str, check_existing: bool = False) -> "Image":
        self.milieu.organism.stress(1)
        с = self._с()
        путь = _строка(filepath, "filepath")
        имя = путь.replace("\\", "/").rsplit("/", 1)[-1]
        if check_existing:
            for к in с.картинки.values():
                if к.путь == путь:
                    return self._ф(к)
        к = _КартинкаBpy(_уникальное(с.картинки, имя), путь)
        к.картинка(self.milieu)
        с.картинки[к.имя] = к
        return self._ф(к)

    @typhon_visible("The image with this name or default.")
    def get(self, key: str, default: object = None) -> "Image":
        self.milieu.organism.stress(1)
        к = self._с().картинки.get(key)
        return self._ф(к) if к is not None else default

    @typhon_visible("All images as a list.")
    def values(self) -> list:
        self.milieu.organism.stress(1)
        return [self._ф(к) for к in self._с().картинки.values()]

    @typhon_visible("Names of the images.")
    def keys(self) -> list:
        self.milieu.organism.stress(1)
        return list(self._с().картинки)

    @typhon_getitem
    def _взять_по(self, key):
        self.milieu.organism.stress(1)
        все = list(self._с().картинки.values())
        if isinstance(key, str):
            к = self._с().картинки.get(key)
            if к is None:
                _отказ("bpy_prop_collection[key]: key not found; the names are in .keys()")
            return self._ф(к)
        if isinstance(key, bool) or not isinstance(key, int):
            _не_тот_тип("bpy_prop_collection[key]: invalid key, must be a string or an int, "
                        "not %s" % type(key).__name__)
        if not -len(все) <= key < len(все):
            _отказ("bpy_prop_collection[index]: index out of range, size %d" % len(все))
        return self._ф(все[key])

    @typhon_len
    def _длина(self):
        self.milieu.organism.stress(1)
        return len(self._с().картинки)

    @typhon_iter
    def _перебор(self):
        self.milieu.organism.stress(1)
        return self.values()

    @typhon_contains
    def _есть(self, key):
        self.milieu.organism.stress(1)
        return isinstance(key, str) and key in self._с().картинки

    @typhon_visible("rare::Blank images cannot be painted here; load a file or render.")
    def new(self, name: str, width: int, height: int, alpha: bool = False) -> "Image":
        self.milieu.organism.stress(1)
        _отказ("blank images are not available here; load a picture with images.load(path)")


@typhon_type
class ViewLayer:
    """bpy.context.view_layer."""

    TYPHON_QUALNAME = "bpy.types.ViewLayer"

    TYPHON_DESCRIPTION = ("The view layer: objects.active (writable — the active object), "
                          "update() (nothing to do here).")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("Objects of the layer: .active (writable).")
    @property
    def objects(self) -> "LayerObjects":
        self.milieu.organism.stress(1)
        return LayerObjects(self.milieu)

    @typhon_visible("Update the scene (nothing to do here — changes apply at once).")
    def update(self) -> None:
        self.milieu.organism.stress(1)


@typhon_type
class LayerObjects:
    """view_layer.objects."""

    TYPHON_QUALNAME = "bpy.types.LayerObjects"

    TYPHON_DESCRIPTION = ("view_layer.objects: active (writable), get(name), values().")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("The active object (writable).")
    @property
    def active(self) -> "Object":
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        узел = _активный(мир)
        return _объект(self.milieu, узел) if узел is not None else None

    @active.setter
    def active(self, obj):
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        if obj is None:
            _bpy(мир).активный = None
            return
        _bpy(мир).активный = _узел(мир, obj).id

    @typhon_visible("The object with this name, or default.")
    def get(self, key: str, default: object = None) -> "Object":
        self.milieu.organism.stress(1)
        return _объекты(self.milieu).get(key, default)

    @typhon_visible("All objects as a list.")
    def values(self) -> list:
        self.milieu.organism.stress(1)
        return _объекты(self.milieu).values()


@typhon_type
class Context:
    """bpy.context."""

    TYPHON_QUALNAME = "bpy.types.Context"

    TYPHON_DESCRIPTION = (
        "Blender context: object / active_object (the active object), selected_objects, "
        "scene, view_layer (objects.active is writable), collection (objects.link), mode.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("The active object.")
    @property
    def object(self) -> "Object":
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        узел = _активный(мир)
        return _объект(self.milieu, узел) if узел is not None else None

    @typhon_visible("The active object (same as context.object).")
    @property
    def active_object(self) -> "Object":
        return self.object

    @typhon_visible("Selected objects as a list.")
    @property
    def selected_objects(self) -> list:
        self.milieu.organism.stress(1)
        мир = _войти_bpy(self.milieu)
        с = _bpy(мир)
        return [_объект(self.milieu, nd) for nd in (_найти_узел(мир, i) for i in с.выделенные)
                if nd is not None]

    @typhon_visible("The scene.")
    @property
    def scene(self) -> "Scene":
        self.milieu.organism.stress(1)
        _войти_bpy(self.milieu)
        return Scene(self.milieu)

    @typhon_visible("The view layer (objects.active).")
    @property
    def view_layer(self) -> "ViewLayer":
        self.milieu.organism.stress(1)
        return ViewLayer(self.milieu)

    @typhon_visible("The scene collection: collection.objects.link(obj).")
    @property
    def collection(self) -> "Collection":
        self.milieu.organism.stress(1)
        return Collection(self.milieu)

    @typhon_visible("Current mode: 'OBJECT' or 'EDIT_MESH'.")
    @property
    def mode(self) -> str:
        self.milieu.organism.stress(1)
        return "EDIT_MESH" if _bpy(_войти_bpy(self.milieu)).режим == "EDIT" else "OBJECT"

    @typhon_visible("The object in edit mode, or None.")
    @property
    def edit_object(self) -> "Object":
        self.milieu.organism.stress(1)
        if _bpy(_войти_bpy(self.milieu)).режим != "EDIT":
            return None
        return self.object

    @typhon_visible("The evaluated dependency graph (the scene itself here).")
    def evaluated_depsgraph_get(self) -> "Scene":
        self.milieu.organism.stress(1)
        return Scene(self.milieu)


@typhon_type
class BpyApp:
    """bpy.app."""

    TYPHON_MODULE = "bpy.app"

    TYPHON_DESCRIPTION = "Blender version info: version (4, 2, 0), version_string."

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("Blender version as a tuple.")
    @property
    def version(self) -> tuple:
        self.milieu.organism.stress(1)
        return (4, 2, 0)

    @typhon_visible("Blender version as text.")
    @property
    def version_string(self) -> str:
        self.milieu.organism.stress(1)
        return "4.2.0"


@typhon_type
class BpyOps:
    """bpy.ops."""

    TYPHON_MODULE = "bpy.ops"

    TYPHON_DESCRIPTION = ("Blender operators: mesh, object, render, wm, export_scene, "
                          "import_scene, export_mesh, import_mesh, uv, transform, m3d.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("Mesh operators: primitives and edit-mode modelling.")
    @property
    def mesh(self) -> "BpyOpsMesh":
        self.milieu.organism.stress(1)
        return BpyOpsMesh(self.milieu)

    @typhon_visible("Object operators: select, delete, modifiers, lights, cameras, text.")
    @property
    def object(self) -> "BpyOpsObject":
        self.milieu.organism.stress(1)
        return BpyOpsObject(self.milieu)

    @typhon_visible("Render operators: render(write_still=True).")
    @property
    def render(self) -> "BpyOpsRender":
        self.milieu.organism.stress(1)
        return BpyOpsRender(self.milieu)

    @typhon_visible("Window manager operators: stl/obj/ply import and export, read_homefile.")
    @property
    def wm(self) -> "BpyOpsIO":
        self.milieu.organism.stress(1)
        return _пространство_io(self.milieu, "wm")

    @typhon_visible("Scene export: gltf, obj (old name).")
    @property
    def export_scene(self) -> "BpyOpsIO":
        self.milieu.organism.stress(1)
        return _пространство_io(self.milieu, "export_scene")

    @typhon_visible("Scene import: gltf, obj (old name), autodesk_3ds, dxf.")
    @property
    def import_scene(self) -> "BpyOpsIO":
        self.milieu.organism.stress(1)
        return _пространство_io(self.milieu, "import_scene")

    @typhon_visible("Mesh export: stl, ply (old names), threemf.")
    @property
    def export_mesh(self) -> "BpyOpsIO":
        self.milieu.organism.stress(1)
        return _пространство_io(self.milieu, "export_mesh")

    @typhon_visible("Mesh import: stl, ply (old names), threemf.")
    @property
    def import_mesh(self) -> "BpyOpsIO":
        self.milieu.organism.stress(1)
        return _пространство_io(self.milieu, "import_mesh")

    @typhon_visible("UV projections: smart_project, cube_project, cylinder_project.")
    @property
    def uv(self) -> "BpyOpsUV":
        self.milieu.organism.stress(1)
        return BpyOpsUV(self.milieu)

    @typhon_visible("Transform operators: translate, rotate, resize.")
    @property
    def transform(self) -> "BpyOpsTransform":
        self.milieu.organism.stress(1)
        return BpyOpsTransform(self.milieu)

    @typhon_visible("+::report() and views() of the agent loop.")
    @property
    def m3d(self) -> "BpyOpsM3d":
        self.milieu.organism.stress(1)
        return BpyOpsM3d(self.milieu)


@typhon_type
class BpyModule:
    """Вход bpy."""

    TYPHON_MODULE = "bpy"

    TYPHON_DESCRIPTION = (
        "Blender 4.2 bpy (`import bpy`): bpy.ops (operators), bpy.data (objects, materials, "
        "lights, cameras, images, worlds), bpy.context (object, scene, view_layer). The scene "
        "starts like 'blender -b': a 2 m Cube, a Camera and a 1000 W point Light (only when "
        "the scene is empty). Z up, metres, angles in RADIANS. bpy.data.objects['Cube'], "
        "for o in bpy.data.objects, len(...), 'Cube' in bpy.data.objects.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("Operators: bpy.ops.mesh, object, render, wm, export_scene, import_scene…")
    @property
    def ops(self) -> "BpyOps":
        self.milieu.organism.stress(1)
        return BpyOps(self.milieu)

    @typhon_visible("Data: bpy.data.objects, materials, lights, cameras, images, worlds…")
    @property
    def data(self) -> "BlendData":
        self.milieu.organism.stress(1)
        return BlendData(self.milieu)

    @typhon_visible("Context: bpy.context.object, scene, view_layer, selected_objects.")
    @property
    def context(self) -> "Context":
        self.milieu.organism.stress(1)
        return Context(self.milieu)

    @typhon_visible("Version info: bpy.app.version.")
    @property
    def app(self) -> "BpyApp":
        self.milieu.organism.stress(1)
        return BpyApp(self.milieu)


# ═════════════════════════ bmesh ═════════════════════════

@typhon_type
class BMesh:
    """bmesh.new() — копия геометрии объекта для правки и to_mesh."""

    TYPHON_QUALNAME = "bmesh.types.BMesh"

    TYPHON_DESCRIPTION = (
        "A BMesh (bmesh.new(), bm.from_mesh(obj.data)): bm.faces, bm.verts, bm.edges — "
        "for f in bm.faces, bm.faces[0], len(bm.faces), bm.faces.ensure_lookup_table(); each "
        "face has .index, .normal, .calc_center_median(). Edit with bmesh.ops and write back "
        "with bm.to_mesh(obj.data); bm.free().")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._узел = None

    @typhon_visible("Take the geometry of mesh data (obj.data), as bm.from_mesh.")
    def from_mesh(self, mesh: object) -> None:
        self.milieu.organism.stress(1)
        if not isinstance(mesh, Mesh):
            _не_тот_тип("from_mesh takes obj.data of a mesh object")
        self._узел = mesh._узел

    @typhon_visible("Take the geometry of an object (evaluated), as bm.from_object.")
    def from_object(self, obj: object, depsgraph: object = None) -> None:
        self.milieu.organism.stress(1)
        self._узел = _узел(_мир(self.milieu), obj)

    @typhon_visible("Write back to mesh data (the edits were applied to the object already).")
    def to_mesh(self, mesh: object) -> None:
        self.milieu.organism.stress(1)

    @typhon_visible("Free the BMesh (nothing to free here).")
    def free(self) -> None:
        self.milieu.organism.stress(1)

    def _данные(self):
        if self._узел is None:
            _отказ("this BMesh is empty: call bm.from_mesh(obj.data) first")
        м = Mesh(self.milieu)
        м._узел = self._узел
        return м

    @typhon_visible("The faces: for f in bm.faces, bm.faces[i], len(bm.faces).")
    @property
    def faces(self) -> "BMElemSeq":
        self.milieu.organism.stress(1)
        return BMElemSeq._из(self.milieu, self._данные().polygons, "BMFaceSeq")

    @typhon_visible("The vertices: for v in bm.verts, bm.verts[i], len(bm.verts).")
    @property
    def verts(self) -> "BMElemSeq":
        self.milieu.organism.stress(1)
        return BMElemSeq._из(self.milieu, self._данные().vertices, "BMVertSeq")

    @typhon_visible("The edges (vertex index pairs): for e in bm.edges, len(bm.edges).")
    @property
    def edges(self) -> "BMElemSeq":
        self.milieu.organism.stress(1)
        return BMElemSeq._из(self.milieu, self._данные().edges, "BMEdgeSeq")


@typhon_type
class BMElemSeq:
    """bm.faces / bm.verts / bm.edges: скобки, длина, перебор."""

    TYPHON_QUALNAME = "bmesh.types.BMElemSeq"
    TYPHON_DESCRIPTION = ("bm.faces, bm.verts or bm.edges: for f in bm.faces, bm.faces[i], "
                          "len(bm.faces), bm.faces[:], ensure_lookup_table(), index_update().")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._элементы = []
        self._вид = "BMElemSeq"

    @classmethod
    def _из(cls, milieu, элементы, вид):
        с = cls(milieu)
        с._элементы = list(элементы)
        с._вид = вид
        return с

    @typhon_visible("Make bm.faces[i] work — call it before indexing, as in Blender.")
    def ensure_lookup_table(self) -> None:
        self.milieu.organism.stress(1)

    @typhon_visible("Renumber .index of the elements, as in Blender.")
    def index_update(self) -> None:
        self.milieu.organism.stress(1)

    @typhon_getitem
    def _взять_по(self, i):
        self.milieu.organism.stress(1)
        if isinstance(i, slice):
            return self._элементы[i]
        if isinstance(i, bool) or not isinstance(i, int):
            _не_тот_тип("%s[index]: index must be an int, not %s" % (
                self._вид, type(i).__name__))
        if not -len(self._элементы) <= i < len(self._элементы):
            _отказ("%s[index]: index out of range" % self._вид)
        return self._элементы[i]

    @typhon_len
    def _длина(self):
        self.milieu.organism.stress(1)
        return len(self._элементы)

    @typhon_iter
    def _перебор(self):
        self.milieu.organism.stress(1)
        return list(self._элементы)

    @typhon_repr
    def _repr(self):
        self.milieu.organism.stress(1)
        return "<%s>" % self._вид

    @typhon_exclude
    def __iter__(self):
        return iter(self._элементы)

    @typhon_exclude
    def __len__(self):
        return len(self._элементы)

    @typhon_exclude
    def __getitem__(self, i):
        return self._элементы[i]


@typhon_type
class BmeshOps:
    """bmesh.ops."""

    TYPHON_MODULE = "bmesh.ops"

    TYPHON_DESCRIPTION = (
        "bmesh.ops on a BMesh with faces from bm.faces: extrude_face_region(bm, geom=faces) "
        "then translate along normals via extrude_discrete_faces / inset_region(bm, "
        "faces=faces, thickness=t, depth=d), bevel(bm, geom=edges_or_faces, offset=d), "
        "bridge_loops(bm, edges=...), remove_doubles(bm, verts=..., dist=d), "
        "recalc_face_normals(bm, faces=...).")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    def _грани(self, bm, список):
        if not isinstance(bm, BMesh) or bm._узел is None:
            _не_тот_тип("the first argument is the BMesh (bm.from_mesh(obj.data) first)")
        имена = []
        if isinstance(список, BMElemSeq):
            список = список._элементы
        for f in список or []:
            if isinstance(f, MeshPolygon) and f._имя:
                имена.append(f._имя)
        return имена

    def _на_активном(self, bm, работа):
        мир = _мир(self.milieu)
        с = _bpy(мир)
        было = с.активный
        с.активный = bm._узел.id
        try:
            return работа()
        finally:
            с.активный = было

    @typhon_visible("Extrude faces as one region (move them after with translate or use "
                    "extrude_discrete_faces); returns {'faces': new top faces}.")
    def extrude_face_region(self, bm: object, geom: list = None, **kw) -> dict:
        self.milieu.organism.stress(1)
        имена = self._грани(bm, geom)
        мир = _мир(self.milieu)
        мир.журнал.append("bmesh.extrude_face_region: extruded by 0 — give the distance with "
                          "bmesh.ops.translate or use bpy.ops.mesh.extrude_region_move(faces=[…])")
        return {"geom": list(geom or []), "faces": list(geom or []), "names": имена}

    @typhon_visible("Inset faces by thickness (and depth), as bmesh.ops.inset_region.")
    def inset_region(self, bm: object, faces: list = None, thickness: float = 0.0,
                     depth: float = 0.0, **kw) -> dict:
        self.milieu.organism.stress(1)
        имена = self._грани(bm, faces)
        self._на_активном(bm, lambda: BpyOpsMesh(self.milieu).inset(thickness, depth, False,
                                                                     имена))
        return {"faces": []}

    @typhon_visible("Inset each face on its own, as bmesh.ops.inset_individual.")
    def inset_individual(self, bm: object, faces: list = None, thickness: float = 0.0,
                         depth: float = 0.0, **kw) -> dict:
        self.milieu.organism.stress(1)
        return self.inset_region(bm, faces, thickness, depth)

    @typhon_visible("Extrude each face on its own, as bmesh.ops.extrude_discrete_faces; "
                    "+::distance= also moves the new faces along their normals in the same call.")
    def extrude_discrete_faces(self, bm: object, faces: list = None, distance: float = 0.0,
                               **kw) -> dict:
        self.milieu.organism.stress(1)
        имена = self._грани(bm, faces)
        d = _число(distance, "distance")
        self._на_активном(bm, lambda: BpyOpsMesh(self.milieu).extrude_region_shrink_fatten(
            None, {"value": d}, имена))
        return {"faces": []}

    @typhon_visible("Bevel the edges of the given faces by offset, as bmesh.ops.bevel.")
    def bevel(self, bm: object, geom: list = None, offset: float = 0.0, segments: int = 1,
              affect: str = "EDGES", **kw) -> dict:
        self.milieu.organism.stress(1)
        имена = self._грани(bm, geom)
        self._на_активном(bm, lambda: BpyOpsMesh(self.milieu).bevel("OFFSET", offset, segments,
                                                                     0.5, affect, False,
                                                                     имена or None))
        return {"faces": []}

    @typhon_visible("Merge vertices closer than dist, as bmesh.ops.remove_doubles.")
    def remove_doubles(self, bm: object, verts: list = None, dist: float = 0.0001) -> dict:
        self.milieu.organism.stress(1)
        self._на_активном(bm, lambda: BpyOpsMesh(self.milieu).remove_doubles(dist))
        return {}

    @typhon_visible("Make face normals point outwards, as bmesh.ops.recalc_face_normals.")
    def recalc_face_normals(self, bm: object, faces: list = None) -> dict:
        self.milieu.organism.stress(1)
        return {}

    @typhon_visible("Bridge two faces with a tube, as bmesh.ops.bridge_loops (give the two "
                    "faces as edges=).")
    def bridge_loops(self, bm: object, edges: list = None, **kw) -> dict:
        self.milieu.organism.stress(1)
        имена = self._грани(bm, edges)
        self._на_активном(bm, lambda: BpyOpsMesh(self.milieu).bridge_edge_loops("SINGLE",
                                                                                 False, имена))
        return {}

    @typhon_visible("rare::Deleting geometry is not available here.")
    def delete(self, bm: object, geom: list = None, context: str = "VERTS") -> dict:
        self.milieu.organism.stress(1)
        _отказ("deleting faces is not available here; remove whole objects with "
               "bpy.data.objects.remove(obj)")

    @typhon_visible("rare::Creating loose geometry is not available here; build it with "
                    "mesh.from_pydata(verts, edges, faces).")
    def create_vert(self, bm: object, co: tuple = (0, 0, 0)) -> dict:
        self.milieu.organism.stress(1)
        _отказ("build new geometry with obj.data.from_pydata(vertices, [], faces)")


@typhon_type
class BmeshModule:
    """Вход bmesh."""

    TYPHON_MODULE = "bmesh"

    TYPHON_DESCRIPTION = (
        "bmesh (`import bmesh`): bm = bmesh.new(); bm.from_mesh(obj.data); faces = [f for f "
        "in bm.faces if f.normal.z > 0.5]; bmesh.ops.inset_region(bm, faces=faces, "
        "thickness=0.1); bm.to_mesh(obj.data); bm.free().")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("A new empty BMesh, as bmesh.new().")
    def new(self) -> "BMesh":
        self.milieu.organism.stress(1)
        return BMesh(self.milieu)

    @typhon_visible("bmesh operators: inset_region, bevel, extrude_discrete_faces, "
                    "remove_doubles, bridge_loops.")
    @property
    def ops(self) -> "BmeshOps":
        self.milieu.organism.stress(1)
        return BmeshOps(self.milieu)

    @typhon_visible("The BMesh of an object in edit mode, as bmesh.from_edit_mesh(obj.data).")
    def from_edit_mesh(self, mesh: object) -> "BMesh":
        self.milieu.organism.stress(1)
        bm = BMesh(self.milieu)
        bm.from_mesh(mesh)
        return bm

    @typhon_visible("Update the edit mesh (nothing to do here).")
    def update_edit_mesh(self, mesh: object, loop_triangles: bool = True,
                         destructive: bool = True) -> None:
        self.milieu.organism.stress(1)


# ═════════════════════════ маска trimesh ═════════════════════════
#
# Объект trimesh — указатель на узел под контейнером, как у остальных масок. Оси — Z вверх,
# единицы — «как есть». Операнды булеана и concatenate уходят из сцены (в trimesh исходные
# меши живут отдельно от результата; в общей сцене их видно бы было поверх результата), а при
# новом обращении к такому мешу он возвращается в сцену своей копией.

def _вычесть(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _тм_узел_живой(тм):
    """Узел меша trimesh в сцене; ушедший операнд возвращается копией."""
    мир = _мир(тм.milieu)
    if тм._cq is not None:
        тм._узел = тм._cq._т.узел
    узел = тм._узел
    if узел is not None and узел in мир.узлы():
        return узел
    тм._cq = None
    if тм._запас is None:
        _отказ("this mesh is empty")
    начинка, поза = тм._запас

    def вернуть():
        нов = мир.сцена.add(_копия(тм.milieu, начинка), parent=мир.контейнер,
                            name=мир.имя(тм._имя or "mesh"))
        п = _Поза(нов, поза[0])
        п.loc, п.quat, п.scale = поза[1], поза[2], поза[3]
        мир.объекты[нов.id] = п
        п.применить(мир.сцена)
        тм._узел = нов
    _делать(тм.milieu, вернуть, менять=False)
    return тм._узел


def _тм_увести(тм):
    """Убрать меш из сцены, запомнив его начинку и позу (операнд булеана, concatenate)."""
    мир = _мир(тм.milieu)
    узел = тм._узел
    if узел is None or узел not in мир.узлы():
        return
    п = _поза(мир, узел)
    тм._запас = (_копия(тм.milieu, узел.payload),
                 (п.фикс, п.loc, п.поворот_маски(), п.scale))
    if тм._cq is None:
        мир.сцена.remove_node(узел)
    тм._cq = None
    тм._узел = None


def _тм_новый(milieu, начинка, имя="mesh", фикс=False, loc=(0.0, 0.0, 0.0), quat=None):
    мир = _мир(milieu)
    мир.единицы_от("trimesh")
    тм = Trimesh(milieu)
    тм._имя = имя

    def создать():
        узел = мир.сцена.add(начинка, parent=мир.контейнер, name=мир.имя(имя))
        п = _Поза(узел, фикс)
        п.loc = tuple(loc)
        п.quat = quat
        мир.объекты[узел.id] = п
        п.применить(мир.сцена)
        тм._узел = узел
    _делать(milieu, создать)
    return тм


def _тм_из_cq(milieu, w, имя):
    """Меш trimesh поверх детали CadQuery: точный CAD-булеан вместо полигонального."""
    _мир(milieu).единицы_от("trimesh")
    тм = Trimesh(milieu)
    тм._cq = w
    тм._узел = w._т.узел
    тм._имя = имя
    return тм


def _тм_без_cq(тм):
    """Дальше — как обычный меш (операция, которой у CAD-детали нет)."""
    if тм._cq is not None:
        _тм_узел_живой(тм)
        тм._cq = None


def _тм_cq_трансформ(тм, M):
    """4×4 над CAD-деталью: поворот и сдвиг — CadQuery; масштаб или сдвиг формы — None."""
    под = _подобие(M)
    if под is None or abs(под[1] - 1.0) > 1e-12:
        return False
    q = под[0]
    w = тм._cq
    s = math.sqrt(max(0.0, 1.0 - q.w * q.w))
    угол = 2.0 * math.degrees(math.acos(max(-1.0, min(1.0, q.w))))
    if s > 1e-9 and abs(угол) > 1e-9:
        w = w.rotate((0.0, 0.0, 0.0), (q.x / s, q.y / s, q.z / s), угол)
    d = (M[0][3], M[1][3], M[2][3])
    if any(abs(c) > 1e-15 for c in d):
        w = w.translate(d)
    тм._cq = w
    тм._узел = w._т.узел
    return True


def _тм_из_узла(milieu, узел):
    тм = Trimesh(milieu)
    тм._узел = узел
    тм._имя = узел.name
    return тм


def _тм_геометрия(тм):
    """(вершины мира [(x,y,z)], треугольники [(a,b,c)]) — в осях маски."""
    мир = _мир(тм.milieu)
    узел = _тм_узел_живой(тм)

    def взять():
        with мир.сцена.edit():
            g = узел.payload.provide(["triangles", "positions"])
        M = узел.world_matrix()
        поз = g["positions"]
        тр = g["triangles"]
        верш = [M.transform_point(поз[3 * i], поз[3 * i + 1], поз[3 * i + 2])
                for i in range(len(поз) // 3)]
        грани = [(тр[3 * i], тр[3 * i + 1], тр[3 * i + 2]) for i in range(len(тр) // 3)]
        return верш, грани
    return _делать(тм.milieu, взять, менять=False)


def _тм_габарит(верш):
    if not верш:
        return [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]
    lo = [min(v[i] for v in верш) for i in range(3)]
    hi = [max(v[i] for v in верш) for i in range(3)]
    return [lo, hi]


def _матрица(m, что="matrix"):
    """4×4 списками (или объект с to_list) → список списков чисел."""
    if hasattr(m, "_m") and isinstance(getattr(m, "_m"), list):
        m = m._m
    if not isinstance(m, (list, tuple)) or len(m) != 4 or any(
            not isinstance(r, (list, tuple)) or len(r) != 4 for r in m):
        _не_тот_тип("%s is a 4×4 list of rows" % что)
    return [[_число(x, что) for x in r] for r in m]


def _подобие(M):
    """3×3 часть M — поворот·равный масштаб? → (Quat, s) или None."""
    cols = [(M[0][j], M[1][j], M[2][j]) for j in range(3)]
    s = [math.sqrt(sum(c * c for c in col)) for col in cols]
    if min(s) < 1e-12 or max(s) - min(s) > 1e-9 * max(s):
        return None
    k = s[0]
    x, y, z = [tuple(c / k for c in col) for col in cols]
    for a, b in ((x, y), (y, z), (x, z)):
        if abs(sum(p * q for p, q in zip(a, b))) > 1e-9:
            return None
    det = (x[0] * (y[1] * z[2] - y[2] * z[1]) - y[0] * (x[1] * z[2] - x[2] * z[1]) +
           z[0] * (x[1] * y[2] - x[2] * y[1]))
    if det < 0:
        return None
    return _кватернион_из_осей(x, y, z), k


def _тм_трансформ(тм, M):
    """Применить 4×4 к мешу: подобие — в позу (параметры генератора живы), иначе — запечь."""
    if тм._cq is not None:
        _тм_узел_живой(тм)
        if тм._cq is not None and _тм_cq_трансформ(тм, M):
            return
        _тм_без_cq(тм)
    мир = _мир(тм.milieu)
    узел = _тм_узел_живой(тм)
    п = _поза(мир, узел)
    под = _подобие(M)

    def точка(p):
        return tuple(M[i][0] * p[0] + M[i][1] * p[1] + M[i][2] * p[2] + M[i][3]
                     for i in range(3))

    def сделать():
        if под is not None:
            q, k = под
            п.loc = точка(п.loc)
            п.quat = _умн(q, п.поворот_маски())
            п.scale = tuple(c * k for c in п.scale)
            п.применить(мир.сцена)
            return
        pm = _меш_в_мире(мир, узел, None)
        поз = pm.positions
        новые = []
        for i in range(pm.vertex_count):
            новые.extend(точка((поз[3 * i], поз[3 * i + 1], поз[3 * i + 2])))
        узел.payload = pm.with_positions(новые)
        нп = _Поза(узел, False)
        мир.объекты[узел.id] = нп
        нп.применить(мир.сцена)
    _делать(тм.milieu, сделать)


def _тм_список(meshes, что):
    if isinstance(meshes, Trimesh):
        return [meshes]
    if not isinstance(meshes, (list, tuple)) or not meshes:
        _не_тот_тип("%s takes a list of meshes" % что)
    for m in meshes:
        if not isinstance(m, Trimesh):
            _не_тот_тип("%s takes trimesh meshes" % что)
    return list(meshes)


def _тм_булеан(milieu, meshes, op, engine=None, check_volume=True, **options):
    """Булеан списка мешей слева направо; результат — новый меш, операнды уходят из сцены."""
    if engine not in (None, "micro3d"):
        _отказ("trimesh.boolean engine %r is unavailable here; use engine='micro3d' "
               "or omit engine to select the built-in operation" % engine)
    if not check_volume:
        _отказ("the built-in Boolean handles geometry validity internally; omit check_volume")
    if options:
        _отказ("unsupported Boolean options: %s" % ", ".join(sorted(options)[:32]))
    сп = _тм_список(meshes, op)
    if len(сп) < 2:
        _отказ("a boolean needs two meshes or more")
    мир = _мир(milieu)
    узлы = [_тм_узел_живой(m) for m in сп]
    if len(set(узлы)) != len(узлы):
        _отказ("a Boolean needs distinct operands")

    def построить():
        with мир.сцена._process() as h, ExitStack() as подготовка:
            h.stress()
            h.charge(256 * len(узлы))
            снятие = _подготовить_операнды(мир, подготовка, узлы)
            запасы = []
            for меш, у in zip(сп, узлы):
                меш._объёмное()
                п = _поза(мир, у)
                запасы.append((у.payload, (п.фикс, п.loc, п.поворот_маски(), п.scale)))
            результат = _результат_мешей(узлы, op, h)
            h.stress()
            итог = _тм_новый(milieu, результат, op)
            for меш, запас, группа in zip(сп, запасы, снятие):
                мир.сцена._remove_prepared_nodes(группа)
                меш._запас, меш._узел, меш._cq = запас, None, None
            return итог
    return _делать(milieu, построить)


def _тм_склеить(milieu, meshes):
    """concatenate: один меш из нескольких (вершины мира, без слияния)."""
    сп = _тм_список(meshes, "concatenate")
    позиции, грани, сдвиг = [], [], 0
    for m in сп:
        в, г = _тм_геометрия(m)
        for v in в:
            позиции.extend(v)
        грани.extend([(a + сдвиг, b + сдвиг, c + сдвиг) for a, b, c in г])
        сдвиг += len(в)
    мир = _мир(milieu)
    def собрать():
        with мир.сцена.edit():
            return _m.PolyMesh.from_faces(мир.сцена.h, позиции, сдвиг, [list(f) for f in грани])
    pm = _делать(milieu, собрать, менять=False)
    итог = _тм_новый(milieu, pm, "concatenated")
    цвета = [мир.знаки.get(("цвет_тм", m._узел.id)) for m in сп if m._узел is not None]
    цвета = [c for c in цвета if c]
    if цвета:                                   # цвет по граням: здесь один на меш — первый
        итог.visual.face_colors = цвета[0]
    for m in сп:
        _делать(milieu, lambda m=m: _тм_увести(m), менять=False)
    return итог


def _тм_из_списков(milieu, vertices, faces, имя="mesh"):
    if not isinstance(vertices, (list, tuple)) or not isinstance(faces, (list, tuple)):
        _не_тот_тип("Trimesh takes vertices=[[x, y, z], …] and faces=[[a, b, c], …]")
    позиции = []
    for v in vertices:
        позиции.extend(_к_вектору(v, "vertex"))
    n = len(vertices)
    грани = []
    for f in faces:
        if not isinstance(f, (list, tuple)) or len(f) < 3:
            _отказ("each face is a list of 3 vertex indices")
        ff = [_целое(i, "face index") for i in f]
        if any(i < 0 or i >= n for i in ff):
            _отказ("a face uses a vertex index out of range (0..%d)" % (n - 1))
        грани.append(ff)
    if not грани:
        _отказ("a mesh needs faces; a point cloud is not available here")
    мир = _мир(milieu)
    def собрать():
        with мир.сцена.edit():
            return _m.PolyMesh.from_faces(мир.сцена.h, позиции, n, грани)
    pm = _делать(milieu, собрать, менять=False)
    return _тм_новый(milieu, pm, имя)


_ТМ_ЦВЕТА_ИМЕНА = {}


def _тм_цвет(c):
    """[r, g, b(, a)] 0–255 или 0–1 → (r, g, b) 0–1."""
    if hasattr(c, "_кортеж"):
        c = c._кортеж()
    if not isinstance(c, (list, tuple)) or len(c) < 3:
        _не_тот_тип("a colour is [r, g, b] or [r, g, b, a] (0–255)")
    v = [_число(x, "colour") for x in c[:4]]
    if any(x > 1.0 for x in v):
        v = [x / 255.0 for x in v]
    return tuple(v[:3]), (v[3] if len(v) > 3 else 1.0)


# ───────────────────────── объекты ─────────────────────────

@typhon_type
class Trimesh:
    """trimesh.Trimesh."""

    TYPHON_QUALNAME = "trimesh.base.Trimesh"

    TYPHON_RETURNABLE = staticmethod(_снимок_модели)
    TYPHON_DESCRIPTION = (
        "publish_result(mesh) sends a live mesh as M3D, retaining CAD where present. Publish "
        "before a Boolean or keep mesh.copy(). Use export for exchange formats. "
        "A triangle mesh (trimesh.Trimesh): vertices, faces, face_normals, bounds, extents, "
        "centroid, apply_translation / apply_scale / apply_transform, union / difference / "
        "intersection, export(path) or export(file_type='stl') → bytes, visual.face_colors, "
        "ray.intersects_location, copy(). Z up.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._узел = None
        self._запас = None
        self._имя = None
        self._cq = None

    @typhon_constructor
    def _создать(self, vertices: list = None, faces: list = None, process: bool = True,
                 face_colors: list = None, **kw) -> None:
        _усыновить(self, TrimeshModule(self.milieu)._Trimesh(vertices, faces, process,
                                                             face_colors))

    @typhon_repr
    def _repr(self):
        self.milieu.organism.stress(1)
        в, г = self._геом()[:2]
        return "<trimesh.Trimesh(vertices.shape=(%d, 3), faces.shape=(%d, 3))>" % (
            len(в), len(г))

    def _геом(self):
        return _тм_геометрия(self)

    # ── данные ──

    @typhon_visible("Vertices as a list of [x, y, z] (world coordinates).")
    @property
    def vertices(self) -> list:
        self.milieu.organism.stress(1)
        return [list(v) for v in self._геом()[0]]

    @typhon_visible("Triangles as a list of [a, b, c] vertex indices.")
    @property
    def faces(self) -> list:
        self.milieu.organism.stress(1)
        return [list(f) for f in self._геом()[1]]

    @typhon_visible("Normal of every triangle, a list of [x, y, z].")
    @property
    def face_normals(self) -> list:
        self.milieu.organism.stress(1)
        в, г = self._геом()
        out = []
        for a, b, c in г:
            n = _вект(_вычесть(в[b], в[a]), _вычесть(в[c], в[a]))
            L = _длина(n)
            out.append([x / L for x in n] if L > 1e-15 else [0.0, 0.0, 1.0])
        return out

    @typhon_visible("Normal at every vertex (average of the triangles around it).")
    @property
    def vertex_normals(self) -> list:
        self.milieu.organism.stress(1)
        в, г = self._геом()
        acc = [[0.0, 0.0, 0.0] for _ in в]
        for a, b, c in г:
            n = _вект(_вычесть(в[b], в[a]), _вычесть(в[c], в[a]))
            for i in (a, b, c):
                for k in range(3):
                    acc[i][k] += n[k]
        out = []
        for n in acc:
            L = _длина(n)
            out.append([x / L for x in n] if L > 1e-15 else [0.0, 0.0, 1.0])
        return out

    @typhon_visible("Bounding box as [[xmin, ymin, zmin], [xmax, ymax, zmax]]; "
                    "lo, hi = mesh.bounds works.")
    @property
    def bounds(self) -> list:
        self.milieu.organism.stress(1)
        return _тм_габарит(self._геом()[0])

    @typhon_visible("Size of the bounding box [dx, dy, dz].")
    @property
    def extents(self) -> list:
        self.milieu.organism.stress(1)
        lo, hi = _тм_габарит(self._геом()[0])
        return [hi[i] - lo[i] for i in range(3)]

    @typhon_visible("Diagonal length of the bounding box.")
    @property
    def scale(self) -> float:
        self.milieu.organism.stress(1)
        lo, hi = _тм_габарит(self._геом()[0])
        return math.sqrt(sum((hi[i] - lo[i]) ** 2 for i in range(3)))

    @typhon_visible("Centre of the surface (area-weighted average of the triangles).")
    @property
    def centroid(self) -> list:
        self.milieu.organism.stress(1)
        в, г = self._геом()
        sw, acc = 0.0, [0.0, 0.0, 0.0]
        for a, b, c in г:
            w = _длина(_вект(_вычесть(в[b], в[a]), _вычесть(в[c], в[a])))
            sw += w
            for k in range(3):
                acc[k] += w * (в[a][k] + в[b][k] + в[c][k]) / 3.0
        if sw < 1e-15:
            lo, hi = _тм_габарит(в)
            return [(lo[i] + hi[i]) / 2 for i in range(3)]
        return [x / sw for x in acc]

    @typhon_visible("Centre of the bounding box.")
    @property
    def center(self) -> list:
        self.milieu.organism.stress(1)
        lo, hi = _тм_габарит(self._геом()[0])
        return [(lo[i] + hi[i]) / 2 for i in range(3)]

    @typhon_visible("The axis-aligned bounding box as a box mesh (not added to the scene "
                    "picture: .extents, .bounds, .primitive.extents).")
    @property
    def bounding_box(self) -> "Box":
        self.milieu.organism.stress(1)
        lo, hi = _тм_габарит(self._геом()[0])
        б = Box(self.milieu)
        б._lo, б._hi = lo, hi
        return б

    @typhon_visible("Number of triangles (same as len(mesh.faces)).")
    @property
    def face_count(self) -> int:
        self.milieu.organism.stress(1)
        return len(self._геом()[1])

    @typhon_visible("Euler number V − E + F (2 for a closed mesh without handles).")
    @property
    def euler_number(self) -> int:
        self.milieu.organism.stress(1)
        факты = self._меры().topology
        return факты.euler if факты else 0

    @typhon_visible("Name of the mesh in the scene (writable).")
    @property
    def metadata(self) -> dict:
        self.milieu.organism.stress(1)
        return {"name": _тм_узел_живой(self).name}

    # ── меры (micro3d `Scene.measure`) ──

    def _меры(self):
        return _меры(self.milieu, _тм_узел_живой(self))

    def _объёмное(self):
        м = self._меры()
        if not м.construction_ok:
            _отказ("incomplete construction: fix the failed or skipped feature before computing mass")
        if м.volume is None:
            _отказ("mass properties need a watertight solid with consistent outward winding. "
                   "Inspect is_watertight, is_winding_consistent and is_volume first")
        return м

    @typhon_visible("Volume of a closed mesh with outward winding.")
    @property
    def volume(self) -> float:
        self.milieu.organism.stress(1)
        return float(self._объёмное().volume)

    @typhon_visible("Surface area of the mesh.")
    @property
    def area(self) -> float:
        self.milieu.organism.stress(1)
        return float(self._меры().area)

    @typhon_visible("True when the mesh is closed: every edge is shared by exactly two faces.")
    @property
    def is_watertight(self) -> bool:
        self.milieu.organism.stress(1)
        факты = self._меры().topology
        return bool(факты and факты.watertight)

    @typhon_visible("Whether paired edges run in opposite directions.")
    @property
    def is_winding_consistent(self) -> bool:
        self.milieu.organism.stress(1)
        факты = self._меры().topology
        return bool(факты and not (факты.misoriented or факты.multiple or факты.degenerate))

    @typhon_visible("True when the mesh is watertight and its normals point outwards.")
    @property
    def is_volume(self) -> bool:
        self.milieu.organism.stress(1)
        return self._меры().volume is not None

    @typhon_visible("Centre of mass (uniform density) as [x, y, z].")
    @property
    def center_mass(self) -> list:
        self.milieu.organism.stress(1)
        self._объёмное()
        в, г = self._геом()
        return _масса_треугольников(в, г)[1]

    @typhon_visible("Mass properties at density 1: volume, mass, center_mass, surface_area, "
                    "is_watertight, method, by_mesh and center_mass_method (mesh).")
    @property
    def mass_properties(self) -> dict:
        self.milieu.organism.stress(1)
        м = self._объёмное()
        в, г = self._геом()
        _, c = _масса_треугольников(в, г)
        V = float(м.volume)
        return {"volume": V, "mass": V, "density": 1.0, "center_mass": c,
                "surface_area": float(м.area), "is_watertight": bool(м.closed),
                "method": м.method, "by_mesh": bool(м.by_mesh), "center_mass_method": "mesh"}

    # ── перемещение ──

    @typhon_visible("Move the mesh by [dx, dy, dz] (in place).")
    def apply_translation(self, translation: list) -> "Trimesh":
        self.milieu.organism.stress(1)
        d = _к_вектору(translation, "translation")
        _тм_трансформ(self, [[1, 0, 0, d[0]], [0, 1, 0, d[1]], [0, 0, 1, d[2]], [0, 0, 0, 1]])
        return self

    @typhon_visible("Scale the mesh about the origin: one number or [sx, sy, sz] (in place).")
    def apply_scale(self, scaling: object) -> "Trimesh":
        self.milieu.organism.stress(1)
        s = _вектор_или_число(scaling, "scaling")
        if not isinstance(s, (list, tuple)):
            s = (s, s, s)
        _тм_трансформ(self, [[s[0], 0, 0, 0], [0, s[1], 0, 0], [0, 0, s[2], 0], [0, 0, 0, 1]])
        return self

    @typhon_visible("Apply a 4×4 matrix (list of rows, e.g. from "
                    "trimesh.transformations.rotation_matrix) in place.")
    def apply_transform(self, matrix: list) -> "Trimesh":
        self.milieu.organism.stress(1)
        _тм_трансформ(self, _матрица(matrix))
        return self

    @typhon_visible("Move the mesh so its bounding box centre is at the origin.")
    def apply_obb(self) -> list:
        self.milieu.organism.stress(1)
        lo, hi = _тм_габарит(self._геом()[0])
        c = [(lo[i] + hi[i]) / 2 for i in range(3)]
        M = [[1, 0, 0, -c[0]], [0, 1, 0, -c[1]], [0, 0, 1, -c[2]], [0, 0, 0, 1]]
        _тм_трансформ(self, M)
        return M

    @typhon_visible("A separate copy of the mesh.")
    def copy(self, include_cache: bool = False) -> "Trimesh":
        self.milieu.organism.stress(1)
        мир = _мир(self.milieu)
        узел = _тм_узел_живой(self)
        п = _поза(мир, узел)
        return _тм_новый(self.milieu, _копия(self.milieu, узел.payload),
                         узел.name, п.фикс, п.loc, п.поворот_маски()) \
            ._с_масштабом(п.scale)

    def _с_масштабом(self, s):
        мир = _мир(self.milieu)
        п = _поза(мир, self._узел)
        п.scale = tuple(s)
        _делать(self.milieu, lambda: п.применить(мир.сцена), менять=False)
        return self

    # ── булеан и склейка ──

    @typhon_visible("Union with another mesh or a list of meshes → a new mesh.")
    def union(self, other: object, engine: str = None, check_volume: bool = True) -> "Trimesh":
        self.milieu.organism.stress(1)
        return _тм_булеан(self.milieu, [self] + _тм_список(other, "union"), "union", engine, check_volume)

    @typhon_visible("This mesh minus another mesh (or a list) → a new mesh.")
    def difference(self, other: object, engine: str = None,
                   check_volume: bool = True) -> "Trimesh":
        self.milieu.organism.stress(1)
        return _тм_булеан(self.milieu, [self] + _тм_список(other, "difference"), "difference", engine, check_volume)

    @typhon_visible("Common part with another mesh (or a list) → a new mesh.")
    def intersection(self, other: object, engine: str = None,
                     check_volume: bool = True) -> "Trimesh":
        self.milieu.organism.stress(1)
        return _тм_булеан(self.milieu, [self] + _тм_список(other, "intersection"),
                          "intersection", engine, check_volume)

    @typhon_visible("rare::Splitting into connected parts is not available here.")
    def split(self, only_watertight: bool = False) -> list:
        self.milieu.organism.stress(1)
        _отказ("split is not available here; keep the parts as separate meshes and join "
               "them with trimesh.util.concatenate([...]) when needed")

    # ── починка ──

    @typhon_visible("Merge vertices at the same place (in place).")
    def merge_vertices(self, merge_tex: bool = False, merge_norm: bool = False,
                       digits_vertex: int = None) -> None:
        self.milieu.organism.stress(1)
        self._починка(lambda h, m: _m.weld_vertices(h, m))

    @typhon_visible("Remove zero-area triangles (in place).")
    def remove_degenerate_faces(self, height: float = 1e-8) -> None:
        self.milieu.organism.stress(1)
        self._починка(lambda h, m: _m.clean_mesh(h, m))

    @typhon_visible("Remove duplicate triangles (in place).")
    def remove_duplicate_faces(self) -> None:
        self.milieu.organism.stress(1)
        self._починка(lambda h, m: _m.clean_mesh(h, m))

    @typhon_visible("Remove unused vertices (in place).")
    def remove_unreferenced_vertices(self) -> None:
        self.milieu.organism.stress(1)
        self._починка(lambda h, m: _m.clean_mesh(h, m))

    @typhon_visible("Recompute normals so they point outwards (the mesh keeps its faces).")
    def fix_normals(self, multibody: bool = False) -> None:
        self.milieu.organism.stress(1)

    @typhon_visible("Same as merge_vertices plus remove_degenerate_faces.")
    def process(self, validate: bool = False) -> "Trimesh":
        self.milieu.organism.stress(1)
        self._починка(lambda h, m: _m.clean_mesh(h, _m.weld_vertices(h, m)))
        return self

    def _починка(self, работа):
        _тм_без_cq(self)
        мир = _мир(self.milieu)
        узел = _тм_узел_живой(self)

        def сделать():
            with мир.сцена.edit():
                h = мир.сцена.h
                p = узел.payload
                m = p if isinstance(p, _m.Mesh) else p.to_mesh(h) if hasattr(p, "to_mesh") \
                    else None
                if m is None:
                    return
                нов = работа(h, m)
            мир.сцена.remove_node(узел)
            п = _поза(мир, узел)
            новый = мир.сцена.add(нов, parent=мир.контейнер, name=узел.name)
            нп = _Поза(новый, п.фикс)
            нп.loc, нп.quat, нп.scale = п.loc, п.поворот_маски(), п.scale
            мир.объекты[новый.id] = нп
            нп.применить(мир.сцена)
            self._узел = новый
        _делать(self.milieu, сделать)

    @typhon_visible("rare::Filling holes is not available here.")
    def fill_holes(self) -> bool:
        self.milieu.organism.stress(1)
        _отказ("fill_holes is not available here; m3d.check() shows where the mesh is open")

    @typhon_visible("rare::Convex hull is not available here.")
    @property
    def convex_hull(self) -> "Trimesh":
        self.milieu.organism.stress(1)
        _отказ("convex_hull is not available here; for an outer box use mesh.bounding_box")

    @typhon_visible("rare::Subdivision is not available here.")
    def subdivide(self, face_index: list = None) -> "Trimesh":
        self.milieu.organism.stress(1)
        _отказ("subdivide is not available here; make the primitive with more sections "
               "(icosphere(subdivisions=4), cylinder(sections=64))")

    @typhon_visible("rare::Simplification is not available here.")
    def simplify_quadric_decimation(self, face_count: int = None, **kw) -> "Trimesh":
        self.milieu.organism.stress(1)
        _отказ("simplification is not available here; make the primitive with fewer sections")

    @typhon_visible("rare::Cross-sections are not available here.")
    def section(self, plane_origin: list = None, plane_normal: list = None) -> None:
        self.milieu.organism.stress(1)
        _отказ("section is not available here; look at the shape with m3d.views()")

    @typhon_visible("rare::Point containment is not available here.")
    def contains(self, points: list) -> list:
        self.milieu.organism.stress(1)
        _отказ("contains is not available here; mesh.ray.intersects_any(origins, directions) "
               "tells whether rays hit the mesh")

    @typhon_visible("rare::There is no screen here: use mesh.scene().save_image() or m3d.views().")
    def show(self, **kw) -> None:
        self.milieu.organism.stress(1)
        _отказ("there is no display (NoSuchDisplayException); render a picture with "
               "mesh.scene().save_image(resolution=(640, 480)) or m3d.views()")

    @typhon_visible("A scene with this mesh (trimesh.Scene).")
    def scene(self) -> "TrimeshScene":
        self.milieu.organism.stress(1)
        с = TrimeshScene(self.milieu)
        с._меши = {_тм_узел_живой(self).name: self}
        return с

    # ── файлы ──

    @typhon_visible("Write a file by extension (stl, obj, ply, glb, gltf, 3mf, m3d). "
                    "For bytes supply file_type without file_obj (.gltf needs a path). Options as in m3d.export.")
    def export(self, file_obj: object = None, file_type: str = None, **kw) -> bytes:
        self.milieu.organism.stress(1)
        мир = _мир(self.milieu)
        узел = _тм_узел_живой(self)
        if file_obj is None:
            if file_type is None:
                _отказ("give a path, mesh.export('part.stl'), or file_type='stl' for bytes")
            return _данные_экспорта(self.milieu, мир, "." + _строка(file_type, "file_type")
                                    .lower().lstrip("."), узел, **kw)
        if is_script_file(file_obj):
            расш = "." + _путь_файла_скрипта(file_obj, file_type).rsplit(".", 1)[-1]
            script_file_write(file_obj, _данные_экспорта(self.milieu, мир, расш, узел, **kw))
            return None
        путь = _строка(file_obj, "file_obj")
        if file_type is not None and not путь.lower().endswith("." + file_type.lower()):
            путь = путь + "." + file_type.lower()
        мир.журнал.append(_экспорт(self.milieu, мир, путь, узел, mesh_only=True, **_опции_файла(путь, kw)))
        return None

    # ── вид ──

    @typhon_visible("Colours and material: visual.face_colors = [r, g, b, a] (0–255), "
                    "visual.material.")
    @property
    def visual(self) -> "ColorVisuals":
        self.milieu.organism.stress(1)
        в = ColorVisuals(self.milieu)
        в._тм = self
        return в

    @typhon_visible("Ray queries: ray.intersects_location(origins, directions), "
                    "intersects_first, intersects_any.")
    @property
    def ray(self) -> "RayMeshIntersector":
        self.milieu.organism.stress(1)
        р = RayMeshIntersector(self.milieu)
        р._тм = self
        return р

    @typhon_visible("Units are not stored on a mesh here (scene units: m3d).")
    @property
    def units(self) -> str:
        self.milieu.organism.stress(1)
        return _мир(self.milieu).единицы if hasattr(_мир(self.milieu), "единицы") else None

    @typhon_visible("Convert units, e.g. convert_units('mm') (scales the mesh).")
    def convert_units(self, desired: str, guess: bool = False) -> "Trimesh":
        self.milieu.organism.stress(1)
        шкала = {"m": 1.0, "meters": 1.0, "cm": 0.01, "mm": 0.001, "in": 0.0254,
                 "inches": 0.0254, "ft": 0.3048, "feet": 0.3048}
        было = self.units or "m"
        if desired not in шкала or было not in шкала:
            _отказ("units are 'm', 'cm', 'mm', 'in', 'ft'")
        return self.apply_scale(шкала[было] / шкала[desired])

    # ── своё ──

    @typhon_visible("+::what changed in the scene, in words (face names, "
                    "colours, warnings).")
    def report(self) -> str:
        self.milieu.organism.stress(1)
        return M3dModule(self.milieu).report()

    @typhon_visible("+::short names of the faces (as on the m3d.views() "
                    "picture).")
    @property
    def face_names(self) -> list:
        self.milieu.organism.stress(1)
        мир = _мир(self.milieu)
        узел = _тм_узел_живой(self)
        return [n for n in _имена_полигонов(мир, узел) if n]

    def _правка(self, op, faces=None, edges=None):
        _тм_без_cq(self)
        мир = _мир(self.milieu)
        узел = _тм_узел_живой(self)

        def править():
            if not isinstance(узел.payload, _m.PolyMesh):
                мир.сцена.to_poly(узел)
            мир.сцена.modify(узел, op, faces=faces, edges=edges)
        _делать(self.milieu, править)
        return self

    @typhon_visible("+::extrude named faces by distance along their "
                    "normals, extrude_faces(['4'], 0.5).")
    def extrude_faces(self, faces: list, distance: float) -> "Trimesh":
        self.milieu.organism.stress(1)
        return self._правка(_m.ExtrudeFaces(_число(distance, "distance")), faces=list(faces))

    @typhon_visible("+::inset named faces, inset_faces(['4'], 0.1).")
    def inset_faces(self, faces: list, thickness: float) -> "Trimesh":
        self.milieu.organism.stress(1)
        return self._правка(_m.InsetFaces(_число(thickness, "thickness")), faces=list(faces))

    @typhon_visible("+::bevel the edges between named faces, "
                    "bevel_edges([('4', '1')], 0.1).")
    def bevel_edges(self, edges: list, amount: float) -> "Trimesh":
        self.milieu.organism.stress(1)
        return self._правка(_m.BevelEdges(_число(amount, "amount")),
                            edges=[tuple(e) for e in edges])


@typhon_type
class Box:
    """Габарит меша (mesh.bounding_box)."""

    TYPHON_QUALNAME = "trimesh.primitives.Box"

    TYPHON_DESCRIPTION = "A bounding box: bounds, extents, centroid, primitive.extents, volume."

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._lo = [0.0, 0.0, 0.0]
        self._hi = [0.0, 0.0, 0.0]

    @typhon_visible("[[xmin, ymin, zmin], [xmax, ymax, zmax]].")
    @property
    def bounds(self) -> list:
        self.milieu.organism.stress(1)
        return [list(self._lo), list(self._hi)]

    @typhon_visible("Box size [dx, dy, dz].")
    @property
    def extents(self) -> list:
        self.milieu.organism.stress(1)
        return [self._hi[i] - self._lo[i] for i in range(3)]

    @typhon_visible("Box centre.")
    @property
    def centroid(self) -> list:
        self.milieu.organism.stress(1)
        return [(self._hi[i] + self._lo[i]) / 2 for i in range(3)]

    @typhon_visible("The box itself (primitive.extents).")
    @property
    def primitive(self) -> "Box":
        self.milieu.organism.stress(1)
        return self

    @typhon_visible("Volume of the box (dx·dy·dz).")
    @property
    def volume(self) -> float:
        self.milieu.organism.stress(1)
        e = [self._hi[i] - self._lo[i] for i in range(3)]
        return e[0] * e[1] * e[2]


@typhon_type
class ColorVisuals:
    """mesh.visual."""

    TYPHON_QUALNAME = "trimesh.visual.color.ColorVisuals"

    TYPHON_DESCRIPTION = (
        "Mesh colours: face_colors = [r, g, b, a] (0–255) — one colour for the whole mesh; "
        "vertex_colors the same; material = trimesh.visual.material.PBRMaterial(...).")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._тм = None

    def _поставить_цвет(self, цвет, металл=0.0, шерохов=0.5, прозр=1.0, имя=None):
        мир = _мир(self.milieu)
        узел = _тм_узел_живой(self._тм)
        mat = _m.StandardMaterial(мир.имя("trimesh_color"), base_color=tuple(цвет) + (прозр,),
                                  metallic=металл, roughness=шерохов,
                                  alpha_mode="BLEND" if прозр < 0.999 else "OPAQUE")
        мир.знаки[("цвет_тм", узел.id)] = [int(round(x * 255)) for x in цвет] +             [int(round(прозр * 255))]
        _делать(self.milieu, lambda: мир.сцена.set_material(узел, mat))

    @typhon_visible("Colour of the faces [r, g, b, a] (0–255) — writable; one colour for the "
                    "whole mesh (a list of per-face colours takes the first).")
    @property
    def face_colors(self) -> list:
        self.milieu.organism.stress(1)
        узел = _тм_узел_живой(self._тм)
        return list(_мир(self.milieu).знаки.get(("цвет_тм", узел.id), [200, 200, 200, 255]))

    @face_colors.setter
    def face_colors(self, v):
        self.milieu.organism.stress(1)
        if isinstance(v, (list, tuple)) and v and isinstance(v[0], (list, tuple)):
            v = v[0]                  # цвет по граням: здесь один цвет на меш — берём первый
        цвет, а = _тм_цвет(v)
        self._поставить_цвет(цвет, прозр=а)

    @typhon_visible("Vertex colours — the same single colour as face_colors (writable).")
    @property
    def vertex_colors(self) -> list:
        self.milieu.organism.stress(1)
        return self.face_colors

    @vertex_colors.setter
    def vertex_colors(self, v):
        self.face_colors = v

    @typhon_visible("Material of the mesh (writable: trimesh.visual.material.PBRMaterial).")
    @property
    def material(self) -> "PBRMaterial":
        self.milieu.organism.stress(1)
        м = PBRMaterial(self.milieu)
        м._визуал = self
        return м

    @material.setter
    def material(self, v):
        self.milieu.organism.stress(1)
        if not isinstance(v, PBRMaterial):
            _не_тот_тип("visual.material takes trimesh.visual.material.PBRMaterial(...)")
        цвет, а = v._цвет
        self._поставить_цвет(цвет, v._металл, v._шерох, а)
        v._визуал = self


@typhon_type
class PBRMaterial:
    """PBRMaterial."""

    TYPHON_QUALNAME = "trimesh.visual.material.PBRMaterial"

    TYPHON_DESCRIPTION = ("A PBR material: baseColorFactor [r, g, b, a] (0–255 or 0–1), "
                          "metallicFactor, roughnessFactor — writable.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._визуал = None
        self._цвет = ((0.8, 0.8, 0.8), 1.0)
        self._металл = 0.0
        self._шерох = 0.5

    def _обновить(self):
        if self._визуал is not None:
            self._визуал._поставить_цвет(self._цвет[0], self._металл, self._шерох,
                                         self._цвет[1])

    @typhon_visible("Base colour [r, g, b, a] (writable).")
    @property
    def baseColorFactor(self) -> list:
        self.milieu.organism.stress(1)
        return [int(round(x * 255)) for x in self._цвет[0]] + [int(round(self._цвет[1] * 255))]

    @baseColorFactor.setter
    def baseColorFactor(self, v):
        self.milieu.organism.stress(1)
        self._цвет = _тм_цвет(v)
        self._обновить()

    @typhon_visible("Metallic 0–1 (writable).")
    @property
    def metallicFactor(self) -> float:
        self.milieu.organism.stress(1)
        return self._металл

    @metallicFactor.setter
    def metallicFactor(self, v):
        self.milieu.organism.stress(1)
        self._металл = _число(v, "metallicFactor")
        self._обновить()

    @typhon_visible("Roughness 0–1 (writable).")
    @property
    def roughnessFactor(self) -> float:
        self.milieu.organism.stress(1)
        return self._шерох

    @roughnessFactor.setter
    def roughnessFactor(self, v):
        self.milieu.organism.stress(1)
        self._шерох = _число(v, "roughnessFactor")
        self._обновить()


@typhon_type
class RayMeshIntersector:
    """mesh.ray."""

    TYPHON_QUALNAME = "trimesh.ray.ray_triangle.RayMeshIntersector"

    TYPHON_DESCRIPTION = (
        "Ray queries against the mesh: intersects_location(ray_origins, ray_directions) → "
        "(locations, index_ray, index_tri); intersects_first → triangle index or -1 per ray; "
        "intersects_any → True/False per ray.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._тм = None

    def _лучи(self, origins, directions):
        if not isinstance(origins, (list, tuple)) or not isinstance(directions, (list, tuple)):
            _не_тот_тип("rays are lists: ray_origins=[[x, y, z]], ray_directions=[[dx, dy, dz]]")
        if origins and not isinstance(origins[0], (list, tuple)):
            origins, directions = [origins], [directions]
        if len(origins) != len(directions):
            _отказ("ray_origins and ray_directions need the same length")
        мир = _мир(self.milieu)
        узел = _тм_узел_живой(self._тм)
        лучи = [(_к_вектору(o, "origin"), _к_вектору(d, "direction"))
                for o, d in zip(origins, directions)]

        def пустить():
            bvh = _m.build_bvh(мир.сцена, узел)
            out = []
            for o, d in лучи:
                L = _длина(d)
                if L < 1e-15:
                    out.append(None)
                    continue
                d = tuple(x / L for x in d)
                hit = _m.raycast(bvh, _m.Ray(_m.Vec3(*o), _m.Vec3(*d)))
                out.append(hit)
            return out
        return _делать(self.milieu, пустить, менять=False)

    def _номер(self, hit):
        p = getattr(hit, "point", None) or getattr(hit, "position", None)
        if p is None:
            return 0
        в, г = _тм_геометрия(self._тм)
        лучший, рас = -1, 1e300
        for i, (a, b, c) in enumerate(г):
            ц = [(в[a][k] + в[b][k] + в[c][k]) / 3 for k in range(3)]
            dd = sum((ц[k] - p[k]) ** 2 for k in range(3))
            if dd < рас:
                лучший, рас = i, dd
        return лучший

    @typhon_visible("Where rays hit the mesh: (locations, index_ray, index_tri) — the "
                    "first hit of each ray.")
    def intersects_location(self, ray_origins: list, ray_directions: list,
                            multiple_hits: bool = True) -> tuple:
        self.milieu.organism.stress(1)
        места, лучи, треуг = [], [], []
        for i, hit in enumerate(self._лучи(ray_origins, ray_directions)):
            if hit is not None:
                p = getattr(hit, "point", None) or getattr(hit, "position", None)
                места.append(list(p))
                лучи.append(i)
                треуг.append(self._номер(hit))
        return (места, лучи, треуг)

    @typhon_visible("Index of the first triangle hit by each ray (-1 for a miss).")
    def intersects_first(self, ray_origins: list, ray_directions: list) -> list:
        self.milieu.organism.stress(1)
        return [self._номер(h) if h is not None else -1
                for h in self._лучи(ray_origins, ray_directions)]

    @typhon_visible("For each ray: does it hit the mesh.")
    def intersects_any(self, ray_origins: list, ray_directions: list) -> list:
        self.milieu.organism.stress(1)
        return [h is not None for h in self._лучи(ray_origins, ray_directions)]


@typhon_type
class TrimeshScene:
    """trimesh.Scene."""

    TYPHON_RETURNABLE = staticmethod(_снимок_модели)
    TYPHON_DESCRIPTION = (
        "publish_result(group) sends exactly its live geometry as M3D. Use add_geometry first "
        "and mesh.copy() for separate instances. Rebuild the group after removing a member. "
        "A scene of meshes (trimesh.Scene): add_geometry(mesh, node_name=, transform=), "
        "geometry (dict name → mesh), dump(concatenate=True), bounds, extents, export(path), "
        "save_image(resolution=(640, 480)) → PNG bytes (no screen needed), show() refuses.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None
        self._меши = {}

    @typhon_constructor
    def _создать(self, geometry: object = None, **kw) -> None:
        _усыновить(self, TrimeshModule(self.milieu)._Scene(geometry))

    @typhon_repr
    def _repr(self):
        self.milieu.organism.stress(1)
        return "<trimesh.Scene(len(geometry)=%d)>" % len(self._меши)

    @typhon_visible("Add a mesh (node_name names it; transform is a 4×4 list) and return "
                    "the name.")
    def add_geometry(self, geometry: object, node_name: str = None, geom_name: str = None,
                     transform: list = None) -> str:
        self.milieu.organism.stress(1)
        if isinstance(geometry, (list, tuple)):
            return [self.add_geometry(g) for g in geometry][-1] if geometry else None
        if not isinstance(geometry, Trimesh):
            _не_тот_тип("add_geometry takes a trimesh mesh")
        if transform is not None:
            geometry.apply_transform(transform)
        узел = _тм_узел_живой(geometry)
        имя = node_name or geom_name
        if имя:
            мир = _мир(self.milieu)
            новое = мир.имя(_строка(имя, "node_name")) if имя != узел.name else имя
            узел.name = новое
        self._меши[узел.name] = geometry
        return узел.name

    @typhon_visible("Meshes of the scene: dict name → mesh.")
    @property
    def geometry(self) -> dict:
        self.milieu.organism.stress(1)
        return dict(self._меши)

    @typhon_visible("Remove a mesh by name.")
    def delete_geometry(self, names: object) -> None:
        self.milieu.organism.stress(1)
        for n in ([names] if isinstance(names, str) else list(names)):
            m = self._меши.pop(n, None)
            if m is not None:
                _делать(self.milieu, lambda m=m: _тм_увести(m), менять=False)

    @typhon_visible("All meshes as a list, or one joined mesh with concatenate=True.")
    def dump(self, concatenate: bool = False) -> Union["Trimesh", list, None]:
        self.milieu.organism.stress(1)
        сп = list(self._меши.values())
        if concatenate:
            return _тм_склеить(self.milieu, сп) if сп else None
        return сп

    def _все_вершины(self):
        out = []
        for m in self._меши.values():
            out.extend(_тм_геометрия(m)[0])
        return out

    @typhon_visible("Bounding box of all meshes.")
    @property
    def bounds(self) -> list:
        self.milieu.organism.stress(1)
        return _тм_габарит(self._все_вершины())

    @typhon_visible("Size of the bounding box of all meshes.")
    @property
    def extents(self) -> list:
        self.milieu.organism.stress(1)
        lo, hi = _тм_габарит(self._все_вершины())
        return [hi[i] - lo[i] for i in range(3)]

    @typhon_visible("Centre of the bounding box of all meshes.")
    @property
    def centroid(self) -> list:
        self.milieu.organism.stress(1)
        lo, hi = _тм_габарит(self._все_вершины())
        return [(lo[i] + hi[i]) / 2 for i in range(3)]

    @typhon_visible("Write the scene to a file by extension; with file_type= and no path — "
                    "bytes.")
    def export(self, file_obj: object = None, file_type: str = None, **kw) -> bytes:
        self.milieu.organism.stress(1)
        мир = _мир(self.milieu)
        выбор = [_тм_узел_живой(m) for m in self._меши.values()]
        if not выбор:
            _отказ("no meshes in this trimesh.Scene. Use add_geometry before export.")
        if file_obj is None:
            if file_type is None:
                _отказ("give a path, scene.export('scene.glb'), or file_type='glb' for bytes")
            return _данные_экспорта(self.milieu, мир, "." + file_type.lower().lstrip("."), выбор, **kw)
        if is_script_file(file_obj):
            расш = "." + _путь_файла_скрипта(file_obj, file_type).rsplit(".", 1)[-1]
            script_file_write(file_obj, _данные_экспорта(self.milieu, мир, расш, выбор, **kw))
            return None
        путь = _строка(file_obj, "file_obj")
        if file_type is not None and not путь.lower().endswith("." + file_type.lower()):
            путь += "." + file_type.lower()
        мир.журнал.append(_экспорт(self.milieu, мир, путь, выбор, mesh_only=True, **_опции_файла(путь, kw)))
        return None

    @typhon_visible("Render the scene to PNG bytes, resolution=(w, h) — no screen needed. "
                    "Save with open(...) is not needed: give path= to write the file.")
    def save_image(self, resolution: tuple = (640, 480), visible: bool = True,
                   path: str = None, **kw) -> bytes:
        self.milieu.organism.stress(1)
        for m in self._меши.values():
            _тм_узел_живой(m)
        with _ВызовРендера("trimesh.Scene.save_image"):
            return M3dModule(self.milieu).render("raycast", "iso_front_right_top",
                                           tuple(resolution), path=path)

    @typhon_visible("rare::There is no screen here: use save_image or m3d.views().")
    def show(self, **kw) -> None:
        self.milieu.organism.stress(1)
        _отказ("there is no display (NoSuchDisplayException); render a picture with "
               "scene.save_image(resolution=(640, 480), path='scene.png') or m3d.views()")


# ───────────────────────── модули ─────────────────────────

def _тм_поза(transform):
    if transform is None:
        return None
    return _матрица(transform, "transform")


def _тм_генератор(milieu, начинка, имя, transform=None, центр=(0.0, 0.0, 0.0)):
    тм = _тм_новый(milieu, начинка, имя, True, центр)
    M = _тм_поза(transform)
    if M is not None:
        _тм_трансформ(тм, M)
    return тм


@typhon_type
class TrimeshCreation:
    """trimesh.creation (и trimesh.primitives)."""

    TYPHON_MODULE = "trimesh.creation"

    TYPHON_DESCRIPTION = (
        "Mesh makers (all centred at the origin, Z up, round shapes along Z): box(extents=, "
        "transform=, bounds=), cylinder(radius, height, sections), cone(radius, height), "
        "icosphere(subdivisions, radius), uv_sphere(radius, count), capsule(height, radius), "
        "torus(major_radius, minor_radius), annulus(r_min, r_max, height).")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("A box: extents=[dx, dy, dz] (1 by default) or bounds=[[lo], [hi]].")
    def box(self, extents: list = None, transform: list = None, bounds: list = None,
            **kw) -> "Trimesh":
        self.milieu.organism.stress(1)
        центр = (0.0, 0.0, 0.0)
        if bounds is not None:
            lo, hi = _к_вектору(bounds[0], "bounds"), _к_вектору(bounds[1], "bounds")
            e = [hi[i] - lo[i] for i in range(3)]
            центр = tuple((hi[i] + lo[i]) / 2 for i in range(3))
        else:
            e = _к_вектору(extents if extents is not None else (1, 1, 1), "extents")
        if min(e) <= 0:
            _отказ("box extents must be positive")
        w = CadqueryModule(self.milieu)._Workplane("XY").box(e[0], e[1], e[2])
        if any(abs(c) > 1e-15 for c in центр):
            w = w.translate(центр)
        тм = _тм_из_cq(self.milieu, w, "box")
        if transform is not None:
            _тм_трансформ(тм, _матрица(transform, "transform"))
        return тм

    @typhon_visible("A cube — the same as box (trimesh has no cube; scripts write it).")
    def cube(self, size: float = 1.0, extents: list = None, transform: list = None) -> "Trimesh":
        self.milieu.organism.stress(1)
        return self.box(extents if extents is not None else [size, size, size], transform)

    @typhon_visible("A cylinder along Z: radius, height, sections (32).")
    def cylinder(self, radius: float = 1.0, height: float = 1.0, sections: int = 32,
                 segment: list = None, transform: list = None, **kw) -> "Trimesh":
        self.milieu.organism.stress(1)
        if segment is not None:
            _отказ("cylinder(segment=…) is not available here; give height= and move it with "
                   "apply_transform / apply_translation")
        r, h = _число(radius, "radius"), _число(height, "height")
        if r <= 0 or h <= 0:
            _отказ("cylinder radius and height must be positive")
        тм = _тм_из_cq(self.milieu, CadqueryModule(self.milieu)._Workplane("XY").cylinder(h, r), "cylinder")
        if transform is not None:
            _тм_трансформ(тм, _матрица(transform, "transform"))
        return тм

    @typhon_visible("A cone along Z (base at z=0 in trimesh — here as well): radius, height.")
    def cone(self, radius: float = 1.0, height: float = 1.0, sections: int = 32,
             transform: list = None, **kw) -> "Trimesh":
        self.milieu.organism.stress(1)
        h = _число(height, "height")
        return _тм_генератор(self.milieu, _m.Cone(
            radius1=_число(radius, "radius"), radius2=0.0, height=h,
            segments=_целое(sections or 32, "sections")), "cone", transform, (0.0, 0.0, h / 2))

    @typhon_visible("A sphere from an icosahedron: subdivisions (2), radius (1).")
    def icosphere(self, subdivisions: int = 2, radius: float = 1.0, **kw) -> "Trimesh":
        self.milieu.organism.stress(1)
        k = _целое(subdivisions, "subdivisions")
        r = _число(radius, "radius")
        начинка = _m.Hedra(kind="icosa", radius=r) if k <= 0 else \
            _m.Sphere(radius=r, rings=6 * (k + 1), segments=12 * (k + 1))
        return _тм_генератор(self.milieu, начинка, "icosphere")

    @typhon_visible("A UV sphere: radius, count=[rings, segments].")
    def uv_sphere(self, radius: float = 1.0, count: list = None, **kw) -> "Trimesh":
        self.milieu.organism.stress(1)
        c = count or [32, 32]
        return _тм_генератор(self.milieu, _m.Sphere(
            radius=_число(radius, "radius"), rings=_целое(c[0], "count"),
            segments=_целое(c[1], "count")), "sphere")

    @typhon_visible("A capsule along Z: height (of the straight part), radius.")
    def capsule(self, height: float = 1.0, radius: float = 1.0, count: list = None,
                transform: list = None) -> "Trimesh":
        self.milieu.organism.stress(1)
        r = _число(radius, "radius")
        h = _число(height, "height")
        return _тм_генератор(self.milieu, _m.Cistern(radius=r, height=h + 2 * r, cap_height=r),
                             "capsule", transform)

    @typhon_visible("A torus around Z: major_radius (ring), minor_radius (tube).")
    def torus(self, major_radius: float = 1.0, minor_radius: float = 0.25,
              major_sections: int = 32, minor_sections: int = 32,
              transform: list = None) -> "Trimesh":
        self.milieu.organism.stress(1)
        return _тм_генератор(self.milieu, _m.Torus(
            radius=_число(major_radius, "major_radius"),
            tube_radius=_число(minor_radius, "minor_radius"),
            segments=_целое(major_sections, "major_sections"),
            sides=_целое(minor_sections, "minor_sections")), "torus", transform)

    @typhon_visible("A ring (tube) along Z: r_min, r_max, height.")
    def annulus(self, r_min: float = 0.5, r_max: float = 1.0, height: float = 1.0,
                sections: int = 32, transform: list = None, **kw) -> "Trimesh":
        self.milieu.organism.stress(1)
        return _тм_генератор(self.milieu, _m.Tube(
            radius1=_число(r_max, "r_max"), radius2=_число(r_min, "r_min"),
            height=_число(height, "height"), segments=_целое(sections, "sections")),
            "annulus", transform)

    @typhon_visible("rare::Extruding a 2D polygon is not available here.")
    def extrude_polygon(self, polygon: object, height: float) -> "Trimesh":
        self.milieu.organism.stress(1)
        _отказ("extrude_polygon (shapely) is not available here; build the outline with "
               "cq.Workplane('XY').polyline(points).close().extrude(height)")

    @typhon_visible("Box primitive, as trimesh.primitives.Box(extents=).")
    def Box(self, extents: list = None, transform: list = None, bounds: list = None) -> "Trimesh":
        self.milieu.organism.stress(1)
        return self.box(extents, transform, bounds)

    @typhon_visible("Cylinder primitive, as trimesh.primitives.Cylinder(radius=, height=).")
    def Cylinder(self, radius: float = 1.0, height: float = 1.0, sections: int = 32,
                 transform: list = None) -> "Trimesh":
        self.milieu.organism.stress(1)
        return self.cylinder(radius, height, sections, None, transform)

    @typhon_visible("Sphere primitive, as trimesh.primitives.Sphere(radius=, center=).")
    def Sphere(self, radius: float = 1.0, center: list = None, subdivisions: int = 3) -> "Trimesh":
        self.milieu.organism.stress(1)
        тм = self.icosphere(subdivisions, radius)
        if center is not None:
            тм.apply_translation(center)
        return тм

    @typhon_visible("Capsule primitive, as trimesh.primitives.Capsule(radius=, height=).")
    def Capsule(self, radius: float = 1.0, height: float = 1.0, transform: list = None) -> "Trimesh":
        self.milieu.organism.stress(1)
        return self.capsule(height, radius, None, transform)


@typhon_type
class TrimeshTransformations:
    """trimesh.transformations."""

    TYPHON_MODULE = "trimesh.transformations"

    TYPHON_DESCRIPTION = (
        "4×4 matrices as lists of rows: rotation_matrix(angle in RADIANS, direction, point), "
        "translation_matrix([dx, dy, dz]), scale_matrix(factor, origin), euler_matrix(ax, ay, "
        "az), identity_matrix(), concatenate_matrices(a, b, …).")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("Rotation by angle (radians) about direction through point.")
    def rotation_matrix(self, angle: float, direction: list, point: list = None) -> list:
        self.milieu.organism.stress(1)
        a = _число(angle, "angle")
        d = _к_вектору(direction, "direction")
        L = _длина(d)
        if L < 1e-15:
            _отказ("direction must not be zero")
        x, y, z = (c / L for c in d)
        c, s, t = math.cos(a), math.sin(a), 1 - math.cos(a)
        R = [[t * x * x + c, t * x * y - s * z, t * x * z + s * y],
             [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
             [t * x * z - s * y, t * y * z + s * x, t * z * z + c]]
        p = _к_вектору(point, "point") if point is not None else (0.0, 0.0, 0.0)
        M = [R[i] + [p[i] - sum(R[i][k] * p[k] for k in range(3))] for i in range(3)]
        return M + [[0.0, 0.0, 0.0, 1.0]]

    @typhon_visible("Translation matrix.")
    def translation_matrix(self, direction: list) -> list:
        self.milieu.organism.stress(1)
        d = _к_вектору(direction, "direction")
        return [[1.0, 0.0, 0.0, d[0]], [0.0, 1.0, 0.0, d[1]], [0.0, 0.0, 1.0, d[2]],
                [0.0, 0.0, 0.0, 1.0]]

    @typhon_visible("Uniform scale matrix about origin.")
    def scale_matrix(self, factor: float, origin: list = None, direction: list = None) -> list:
        self.milieu.organism.stress(1)
        if direction is not None:
            _отказ("scaling along a direction is not available here; use apply_scale([sx, "
                   "sy, sz])")
        k = _число(factor, "factor")
        o = _к_вектору(origin, "origin") if origin is not None else (0.0, 0.0, 0.0)
        return [[k, 0.0, 0.0, o[0] * (1 - k)], [0.0, k, 0.0, o[1] * (1 - k)],
                [0.0, 0.0, k, o[2] * (1 - k)], [0.0, 0.0, 0.0, 1.0]]

    @typhon_visible("Rotation from Euler angles (radians), axes='sxyz'.")
    def euler_matrix(self, ai: float, aj: float, ak: float, axes: str = "sxyz") -> list:
        self.milieu.organism.stress(1)
        if axes != "sxyz":
            _отказ("euler_matrix supports axes='sxyz' here")
        M = self.identity_matrix()
        for угол, ось in ((ai, (1, 0, 0)), (aj, (0, 1, 0)), (ak, (0, 0, 1))):
            M = self.concatenate_matrices(self.rotation_matrix(угол, ось), M)
        return M

    @typhon_visible("Identity 4×4.")
    def identity_matrix(self) -> list:
        self.milieu.organism.stress(1)
        return [[1.0 if i == j else 0.0 for j in range(4)] for i in range(4)]

    @typhon_visible("Product of matrices a · b · …")
    def concatenate_matrices(self, *matrices) -> list:
        self.milieu.organism.stress(1)
        M = self.identity_matrix()
        for m in matrices:
            B = _матрица(m)
            M = [[sum(M[i][k] * B[k][j] for k in range(4)) for j in range(4)] for i in range(4)]
        return M

    @typhon_visible("The translation part of a 4×4.")
    def translation_from_matrix(self, matrix: list) -> list:
        self.milieu.organism.stress(1)
        M = _матрица(matrix)
        return [M[0][3], M[1][3], M[2][3]]


@typhon_type
class TrimeshBoolean:
    """trimesh.boolean."""

    TYPHON_MODULE = "trimesh.boolean"

    TYPHON_DESCRIPTION = ("Booleans of a list of meshes: union([a, b]), difference([a, b]), "
                          "intersection([a, b]) → a new mesh; the inputs leave the picture. "
                          "Use the built-in micro3d engine and leave check_volume at its default.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("Union of meshes.")
    def union(self, meshes: list, engine: str = None, check_volume: bool = True, **kw) -> "Trimesh":
        self.milieu.organism.stress(1)
        return _тм_булеан(self.milieu, meshes, "union", engine, check_volume, **kw)

    @typhon_visible("First mesh minus the others.")
    def difference(self, meshes: list, engine: str = None, check_volume: bool = True,
                   **kw) -> "Trimesh":
        self.milieu.organism.stress(1)
        return _тм_булеан(self.milieu, meshes, "difference", engine, check_volume, **kw)

    @typhon_visible("Common part of meshes.")
    def intersection(self, meshes: list, engine: str = None, check_volume: bool = True,
                     **kw) -> "Trimesh":
        self.milieu.organism.stress(1)
        return _тм_булеан(self.milieu, meshes, "intersection", engine, check_volume, **kw)


@typhon_type
class TrimeshUtil:
    """trimesh.util."""

    TYPHON_MODULE = "trimesh.util"

    TYPHON_DESCRIPTION = "Helpers: concatenate([a, b, …]) joins meshes into one."

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("Join meshes into one mesh (no merging); the inputs leave the picture.")
    def concatenate(self, a: object, b: object = None) -> "Trimesh":
        self.milieu.organism.stress(1)
        сп = _тм_список(a, "concatenate")
        if b is not None:
            сп = сп + _тм_список(b, "concatenate")
        return _тм_склеить(self.milieu, сп)


@typhon_type
class TrimeshVisualNamespace:
    """trimesh.visual."""

    TYPHON_MODULE = "trimesh.visual"

    TYPHON_DESCRIPTION = ("trimesh.visual: material.PBRMaterial(baseColorFactor=, "
                          "metallicFactor=, roughnessFactor=), random_color().")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("trimesh.visual.material: PBRMaterial(...).")
    @property
    def material(self) -> "TrimeshVisualNamespace":
        self.milieu.organism.stress(1)
        return self

    @typhon_visible("A PBR material for mesh.visual.material.")
    def PBRMaterial(self, baseColorFactor: list = None, metallicFactor: float = 0.0,
                    roughnessFactor: float = 0.5, name: str = None, **kw) -> "PBRMaterial":
        self.milieu.organism.stress(1)
        м = PBRMaterial(self.milieu)
        if baseColorFactor is not None:
            м._цвет = _тм_цвет(baseColorFactor)
        м._металл = _число(metallicFactor, "metallicFactor")
        м._шерох = _число(roughnessFactor, "roughnessFactor")
        return м

    @typhon_visible("A simple material, as SimpleMaterial(diffuse=[r, g, b, a]).")
    def SimpleMaterial(self, diffuse: list = None, **kw) -> "PBRMaterial":
        self.milieu.organism.stress(1)
        return self.PBRMaterial(diffuse)

    @typhon_visible("A random bright colour [r, g, b, 255].")
    def random_color(self) -> list:
        self.milieu.organism.stress(1)
        мир = _мир(self.milieu)
        мир.знаки["цвет"] = мир.знаки.get("цвет", 0) + 1
        k = мир.знаки["цвет"]
        h = (k * 0.618033988749895) % 1.0
        i = int(h * 6)
        f = h * 6 - i
        v, s = 0.9, 0.7
        p, q, t = v * (1 - s), v * (1 - s * f), v * (1 - s * (1 - f))
        r, g, b = [(v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q)][i % 6]
        return [int(r * 255), int(g * 255), int(b * 255), 255]


@typhon_type
class TrimeshModule:
    """Вход trimesh."""

    TYPHON_MODULE = "trimesh"

    TYPHON_DESCRIPTION = (
        "trimesh (`import trimesh`): load(path or file opened with 'rb', file_type=) — stl, "
        "obj, ply, glb, gltf, 3mf, 3ds, dxf, m3d; Trimesh(vertices=, faces=), Scene(), "
        "creation.box / cylinder / icosphere …, primitives.Box …, boolean.union / difference, "
        "util.concatenate, transformations (radians), visual.material.PBRMaterial. vertices, "
        "faces and matrices are plain lists of numbers. Z up. Meshes are in the scene at "
        "once: m3d.views() shows them.")

    def __init__(self, milieu):
        self.milieu = milieu
        self._typhon_handle = None

    @typhon_visible("Read a file: one object → a mesh, several → a Scene "
                    "(force='mesh' joins them).")
    def load(self, file_obj: object, file_type: str = None, force: str = None,
             process: bool = True, **kw) -> Union["Trimesh", "TrimeshScene"]:
        self.milieu.organism.stress(1)
        мир = _мир(self.milieu)
        данные = None
        if is_script_file(file_obj):
            путь = _путь_файла_скрипта(file_obj, file_type)
            _проверить_формат(путь, ЧТЕНИЕ, mesh_only=True)
            данные = _прочитать_файл_скрипта(self.milieu, file_obj)
        else:
            путь = _строка(file_obj, "file_obj")
            if file_type is not None and not путь.lower().endswith("." + file_type.lower()):
                _отказ("give the file with its extension, e.g. 'part.%s'" % file_type.lower())
            _проверить_формат(путь, ЧТЕНИЕ, mesh_only=True)
        было = set(nd.id for nd in мир.узлы())
        smoothing = kw.pop("smoothing", None)
        _без_опций(kw)
        _импорт(self.milieu, мир, путь, данные, smoothing=smoothing)
        новые = [nd for nd in мир.узлы() if nd.id not in было and nd.payload is not None
                 and _m.is_geometry(nd.payload)]
        меши = [_тм_из_узла(self.milieu, nd) for nd in новые]
        if not меши:
            _отказ("the file has no meshes")
        if force == "mesh" or (len(меши) == 1 and force != "scene"):
            return меши[0] if len(меши) == 1 else _тм_склеить(self.milieu, меши)
        с = TrimeshScene(self.milieu)
        for m in меши:
            с._меши[m._узел.name] = m
        return с

    @typhon_visible("Read a file as one mesh.")
    def load_mesh(self, file_obj: str, file_type: str = None, **kw) -> "Trimesh":
        self.milieu.organism.stress(1)
        return self.load(file_obj, file_type, "mesh")

    @typhon_visible("Read a file as a Scene.")
    def load_scene(self, file_obj: str, file_type: str = None, **kw) -> "TrimeshScene":
        self.milieu.organism.stress(1)
        return self.load(file_obj, file_type, "scene")

    def _Trimesh(self, vertices: list = None, faces: list = None, process: bool = True,
                face_colors: list = None, **kw) -> "Trimesh":
        self.milieu.organism.stress(1)
        тм = _тм_из_списков(self.milieu, vertices or [], faces or [])
        if face_colors is not None:
            тм.visual.face_colors = face_colors
        return тм

    def _Scene(self, geometry: object = None, **kw) -> "TrimeshScene":
        self.milieu.organism.stress(1)
        с = TrimeshScene(self.milieu)
        if geometry is not None:
            for g in (geometry if isinstance(geometry, (list, tuple)) else
                      list(geometry.values()) if isinstance(geometry, dict) else [geometry]):
                с.add_geometry(g)
        return с

    @typhon_visible("Mesh makers: box, cylinder, cone, icosphere, uv_sphere, capsule, "
                    "torus, annulus.")
    @property
    def creation(self) -> "TrimeshCreation":
        self.milieu.organism.stress(1)
        return TrimeshCreation(self.milieu)

    @typhon_visible("Primitives: Box(extents=), Cylinder, Sphere, Capsule.")
    @property
    def primitives(self) -> "TrimeshCreation":
        self.milieu.organism.stress(1)
        return TrimeshCreation(self.milieu)

    @typhon_visible("4×4 matrices: rotation_matrix (radians), translation_matrix …")
    @property
    def transformations(self) -> "TrimeshTransformations":
        self.milieu.organism.stress(1)
        return TrimeshTransformations(self.milieu)

    @typhon_visible("Booleans: union, difference, intersection of a list of meshes.")
    @property
    def boolean(self) -> "TrimeshBoolean":
        self.milieu.organism.stress(1)
        return TrimeshBoolean(self.milieu)

    @typhon_visible("Helpers: util.concatenate([...]).")
    @property
    def util(self) -> "TrimeshUtil":
        self.milieu.organism.stress(1)
        return TrimeshUtil(self.milieu)

    @typhon_visible("Visual helpers: visual.material.PBRMaterial, visual.random_color().")
    @property
    def visual(self) -> "TrimeshVisualNamespace":
        self.milieu.organism.stress(1)
        return TrimeshVisualNamespace(self.milieu)

    @typhon_visible("File formats that load and export here.")
    def available_formats(self) -> list:
        self.milieu.organism.stress(1)
        return sorted(e.lstrip(".") for e in set(ЧТЕНИЕ) | set(ЗАПИСЬ))


TrimeshModule.TYPHON_EXPORTS = {"Trimesh": Trimesh, "Scene": TrimeshScene}


# ═════════════════════════ реестр типов и входов ═════════════════════════

_ТИПЫ = [M3dModule, Workplane, Shape, BoundBox, CqVector, Color, Location, Plane, Selector,
         CqSelectors, CqExporters, CqImporters, Assembly, CadqueryModule,
         Vector, Euler, Quaternion, Matrix, MathutilsModule, bpy_prop_collection, Mesh,
         MeshVertex, MeshPolygon, TextCurve, VectorFont, BlendDataFonts, Modifier, Constraint, Object,
         MaterialSlot, M3dParams, Material, NodeTree, Node, ColorRamp,
         ColorRampElement, NodeSocket, NodeLink, Image, ColorManagedInputColorspaceSettings, World, BpyOpsMesh,
         BpyOpsObject, PropertyGroup, ImageFormatSettings, Scene, RenderSettings, View3DShading,
         UnitSettings, Collection, BpyOpsRender, BpyOpsIO, BpyOpsUV, BpyOpsTransform,
         BpyOpsM3d, Light, Camera, BlendData, BlendDataImages, ViewLayer,
         LayerObjects, Context, BpyApp, BpyOps, BpyModule, BMesh, BMElemSeq, BmeshOps, BmeshModule,
         Trimesh, Box, ColorVisuals, PBRMaterial, RayMeshIntersector, TrimeshScene,
         TrimeshCreation, TrimeshTransformations, TrimeshBoolean, TrimeshUtil,
         TrimeshVisualNamespace, TrimeshModule]
_ВХОДЫ = {"m3d": M3dModule, "cadquery": CadqueryModule, "bpy": BpyModule, "bmesh": BmeshModule,
          "mathutils": MathutilsModule, "trimesh": TrimeshModule}
_МОДУЛИ_PYTHON = {
    "m3d": "m3d", "cadquery": "cadquery", "bpy": "bpy", "bmesh": "bmesh",
    "mathutils": "mathutils", "trimesh": "trimesh",
}
_ВЫДАЧА_CQ = (
    " publish_result(part) sends M3D for one current solid or a nonempty assembly with its children. "
    "Finish a sketch first. Call selection.findSolid() only for the whole parent. Publish before editing.")
_ВЫДАЧА_BPY = (
    " publish_result(bpy.context.scene) sends all masks as M3D. A live object includes parent frames only. "
    "Finish mesh edits first. For external links use the whole scene. After a successful render "
    "publish_result(bpy.data.images['Render Result']) sends PNG without rendering again.")
_ВЫДАЧА_ТМ = (
    " publish_result(mesh) sends a live mesh as M3D. A trimesh.Scene sends exactly its geometry. "
    "Add meshes first and keep a mesh.copy() before consuming an operand.")

_ГРУППЫ = [
    Group("cq_view", "LOOK at a CadQuery part: m3d.render, line drawings, sizes, load or save files." + _ВЫДАЧА_CQ),
    Group("cq_edit", "BUILD or CHANGE a part with CadQuery: sketches, extrude, holes, chamfers, "
                     "booleans, selectors, export." + _ВЫДАЧА_CQ),
    Group("bpy_view", "LOOK at a Blender scene: open a file, place the camera and lights, "
                      "pick the engine and resolution, render to an image." + _ВЫДАЧА_BPY),
    Group("bpy_edit", "BUILD or CHANGE a Blender scene with bpy: objects, meshes, modifiers, "
                      "materials and nodes, edit mode, bmesh, mathutils, lights, camera, "
                      "render, export." + _ВЫДАЧА_BPY),
    Group("trimesh_view", "LOOK at a mesh with trimesh: load it, sizes and bounds, move it, "
                          "save_image, render with m3d, export." + _ВЫДАЧА_ТМ),
    Group("trimesh_edit", "BUILD or CHANGE meshes with trimesh: primitives, booleans, "
                          "transforms, colours, repair, rays." + _ВЫДАЧА_ТМ),
    Group("check", "More on the mechanical check: check_findings, check_settings, surfaces"),
    Group("files", "Files for any mask: m3d.save / load, export, import_file, formats"),
    Group("settings", "Every render setting by name: scene.render.*, scene.cycles.*, "
                      "scene.eevee.*, view_settings, image_settings, display.shading, scene.m3d"),
    Group("rare", "Rarely used calls of CadQuery, trimesh and Blender"),
]


# ── разделы по маскам ──
#
# Каждая маска — два раздела: малый «посмотреть» (открыть, камера, режим рендера) и полный
# «править». Полный самодостаточен: члены малого входят и в него (метка «a,b::» —
# член в нескольких разделах). Обзор (без раздела) — цикл m3d: report, check, views,
# text, faces, stack, snapshot, restore. `rare` и `settings` — вне масок, как были; самые
# ходовые настройки рендера идут ещё и в разделы bpy.

_ВСЕ_ВИДЫ = ("cq_view", "bpy_view", "trimesh_view")

_ВИД = {
    "M3dModule": {"render", "svg", "ascii", "export", "import_file", "formats", "save", "load"},
    "CadqueryModule": {"exporters", "importers", "show_object", "Workplane"},
    "CqExporters": "*", "CqImporters": "*", "Shape": "*", "BoundBox": "*",
    "Workplane": {"val", "vals", "size", "report", "history", "faces_info", "findSolid"},
    "BpyModule": "*", "BpyOps": {"object", "render", "wm", "import_scene", "import_mesh", "m3d",
                           "export_scene", "export_mesh"},
    "BpyOpsObject": {"camera_add", "light_add", "select_all", "delete", "empty_add"},
    "BpyOpsRender": "*", "BpyOpsM3d": "*",
    "BpyOpsIO": {"gltf", "obj_import", "stl_import", "ply_import", "threemf", "autodesk_3ds",
                 "max3ds", "dxf", "obj", "stl", "ply", "read_homefile"},
    "BlendData": {"objects", "cameras", "lights", "worlds", "scenes", "images"},
    "Context": "*", "ViewLayer": "*", "LayerObjects": "*", "BpyApp": "*",
    "Object": {"name", "type", "location", "rotation_euler", "scale", "dimensions",
                  "data", "constraints", "matrix_world", "hide_render"},
    "Constraint": "*", "bpy_prop_collection": {"get", "values", "keys", "new", "link"},
    "Collection": "*",
    "Light": "*",
    "Camera": {"name", "type", "lens", "angle", "ortho_scale", "clip_start",
                      "clip_end"},
    "Scene": {"name", "camera", "world", "render", "cycles", "eevee", "display",
                 "view_settings", "objects", "collection", "m3d"},
    "RenderSettings": {"get"},
    "PropertyGroup": {"get"}, "View3DShading": "*", "UnitSettings": "*", "World": "*",
    "NodeTree": "*", "Node": {"name", "type", "inputs", "outputs", "bl_idname"},
    "NodeSocket": "*", "Image": {"name", "filepath", "save_render"},
    "BlendDataImages": {"get", "load"},
    "MathutilsModule": {"Vector", "Euler"},
    "Vector": {"x", "y", "z", "add", "sub", "length", "normalized", "to_track_quat"},
    "Euler": {"x", "y", "z"}, "Quaternion": {"to_euler"},
    "TrimeshModule": {"load", "load_mesh", "load_scene", "Scene", "available_formats",
                "transformations"},
    "TrimeshScene": "*", "Box": "*", "TrimeshTransformations": "*",
    "Trimesh": {"bounds", "extents", "centroid", "center", "scale", "bounding_box",
                    "vertices", "faces", "face_count", "export", "scene", "apply_transform",
                    "apply_translation", "apply_scale", "copy", "visual", "report"},
    "ColorVisuals": {"face_colors"},
}

# Ходовые настройки рендера — и в разделы bpy (остальные только в `settings`).
_ХОДОВЫЕ_НАСТРОЙКИ = {"engine", "resolution_x", "resolution_y", "resolution_percentage",
                      "filepath", "film_transparent", "samples", "seed"}


_ТИПЫ_CQ = {"Workplane", "Shape", "BoundBox", "CqVector", "Color", "Location", "Plane",
            "Selector", "CqSelectors", "CqExporters", "CqImporters", "Assembly", "CadqueryModule"}
_ТИПЫ_TRIMESH = {"Trimesh", "Box", "ColorVisuals", "PBRMaterial", "RayMeshIntersector",
                 "TrimeshScene", "TrimeshCreation", "TrimeshTransformations", "TrimeshBoolean",
                 "TrimeshUtil", "TrimeshVisualNamespace", "TrimeshModule"}


def _маска_типа(имя):
    if имя == "M3dModule":
        return None
    if имя in _ТИПЫ_CQ:
        return "cq"
    if имя in _ТИПЫ_TRIMESH:
        return "trimesh"
    return "bpy"


def _разделы_члена(имя_типа, имя, старые):
    if "rare" in старые:
        return ["rare"]
    маска = _маска_типа(имя_типа)
    вид = _ВИД.get(имя_типа, ())
    в_виде = вид == "*" or имя in вид
    if "settings" in старые:
        if имя in _ХОДОВЫЕ_НАСТРОЙКИ:
            return ["settings", "bpy_view", "bpy_edit"]
        return ["settings"]
    if маска is None:                                   # m3d
        if "check" in старые:
            return ["check"]
        новые = []
        if имя in ("export", "import_file", "formats", "save", "load"):
            новые.append("files")
        if в_виде:
            новые.extend(_ВСЕ_ВИДЫ)
        return новые
    новые = [маска + "_edit"]
    if в_виде:
        новые.insert(0, маска + "_view")
    return новые


def _разложить_по_разделам(типы):
    for кл in типы:
        for имя, член in list(vars(кл).items()):
            f = член.fget if isinstance(член, property) else член
            описание = getattr(f, "_typhon_description", None)
            if not isinstance(описание, str):
                continue
            старые = []
            текст = описание
            if "::" in описание:
                голова, хвост = описание.split("::", 1)
                if " " not in голова.strip():
                    старые = [г.strip() for г in голова.split(",") if г.strip()]
                    текст = хвост
            новые = _разделы_члена(кл.__name__, имя, старые)
            новое = (",".join(новые) + "::" + текст) if новые else текст
            setattr(f, "_typhon_description", новое)


_разложить_по_разделам(_ТИПЫ)


# ═════════════════════════ объявление ═════════════════════════

ФАСАД = Facade(
    name="ThreeD",
    description=(
        "3D modelling, materials and rendering: CadQuery (`import cadquery as cq`), Blender "
        "4.2 bpy with bmesh and mathutils (`import bpy`), and trimesh (`import trimesh`). "
        "All of them work on ONE scene: a part made with cadquery can be lit and rendered "
        "with bpy. print(scene) previews locally. publish_result(bpy.context.scene) sends M3D "
        "to the caller. Pass each object directly. m3d — the agent loop: after every action "
        "m3d.report() tells which faces were born, gone or changed, m3d.check() finds "
        "mechanical problems and m3d.views() draws every face in its own colour with its "
        "name on it from 9 sides. Each library has two areas: *_view to only LOOK (open, "
        "camera, render) and *_edit to BUILD or CHANGE (everything of that library); take "
        "the one you need."),
    objects=_ТИПЫ,
    python_modules=_МОДУЛИ_PYTHON,
    entries=_ВХОДЫ,
    groups=_ГРУППЫ,
)
