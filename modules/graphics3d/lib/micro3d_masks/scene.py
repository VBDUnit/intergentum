# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сцена масок в файле `.m3d`: контейнер, единицы, позы.

**Что лежит в `.m3d`, записанном фасадом (`m3d.save`)**, — ровно сцена либы, сверх неё ничего:

- корень сцены → один пустой узел-контейнер `CONTAINER_NAME` ("world"). Вне рендера его
  поворот единичный: мир сцены — оси масок; на время рендера и экспорта его поворачивает
  `in_lib_axes` и возвращает;
- под контейнером — объекты масок со своими позами (в осях масок); у узлов генераторов в
  поворот и масштаб входит поправка осей (`Pose`), признак — начинка (`needs_fix`);
- единицы — `scene.unit` (метров в единице сцены): CadQuery — миллиметры (0.001), прочие
  маски — метры (1.0). Задаёт первая маска, открывшая сцену (`set_units`);
- таблица осей сцены — в имени начинки контейнера (`Empty`):
  `world axes=x:+x,y:-z,z:+y`. Пишет `container(create=True)` (таблица текущего контекста или
  умолчание процесса) и `set_scene_axes`; читает `scene_axes`. Файл без неё (до 1.2.0) —
  `DEFAULT_AXES`;
- материалы, свет, камеры, стеки, CAD-фичи, имена граней — средствами либы.

Чего в файле НЕТ: исходных данных масок поверх либы (граф нод материала Blender, данные
лампы Blender в ваттах, история CadQuery по версиям). После `load` фасад восстанавливает
позы (`Pose.read`), материалы и свет — из объектов либы.

Поэтому версия, записанная тулом, открывается скриптом, и наоборот, если тул:
кладёт объекты под контейнер (`container`), ставит позы через `Pose.apply` и задаёт единицы
через `set_units`.
"""

from . import axes as _axes
from ._lib import micro3d as _m

CONTAINER_NAME = "world"
_МЕТКА_ОСЕЙ = " axes="
UNITS = {"cq": 0.001, "cadquery": 0.001, "bpy": 1.0, "trimesh": 1.0, "m3d": 1.0}


def container(scene, create=True):
    """Узел-контейнер масок: ребёнок корня с именем CONTAINER_NAME. Нет — создаётся (create)
    с таблицей осей текущего контекста (`axes.get_axes()`)."""
    for nd in list(getattr(scene.root, "children", ())):
        if nd.name == CONTAINER_NAME and (nd.payload is None or isinstance(nd.payload, _m.Empty)):
            return nd
    if not create:
        return None
    with scene.edit():
        nd = scene.add_empty(name=CONTAINER_NAME)
    _записать_оси(nd, _axes.get_axes())
    return nd


def _текст_осей(таблица):
    return ",".join("%s:%s" % (k, таблица[k]) for k in ("x", "y", "z"))


def _записать_оси(cont, таблица):
    if not isinstance(cont.payload, _m.Empty):
        cont.payload = _m.Empty(CONTAINER_NAME)
    cont.payload.name = CONTAINER_NAME + _МЕТКА_ОСЕЙ + _текст_осей(таблица)


def container_axes(cont):
    """Таблица осей в контейнере (узле "world" — своём или из загруженного файла); в нём нет
    таблицы (файл до 1.2.0) — `DEFAULT_AXES`."""
    имя = getattr(cont.payload, "name", "") or ""
    if _МЕТКА_ОСЕЙ not in имя:
        return dict(_axes.DEFAULT_AXES)
    try:
        пары = dict(x.split(":") for x in имя.split(_МЕТКА_ОСЕЙ, 1)[1].split(","))
        return _axes.check_axes(пары)
    except ValueError:
        raise _m.DecodeError("the axes table in the masks container is damaged: %r" % имя)


def scene_axes(scene):
    """Таблица осей сцены (из её контейнера). Контейнера нет или в нём нет таблицы (файл до
    1.2.0) — умолчание процесса для новой сцены и `DEFAULT_AXES` для старого файла."""
    cont = container(scene, create=False)
    if cont is None:
        return _axes.default_axes()
    return container_axes(cont)


def set_scene_axes(scene, table):
    """Таблица осей этой сцены (свободен только поворот вокруг вертикали). Пока в сцене нет
    объектов масок; иначе — отказ (позы записаны в старых осях). → таблица."""
    таблица = _axes.check_axes(table)
    cont = container(scene, create=True)
    if mask_nodes(scene, cont) and таблица != scene_axes(scene):
        raise _m.UnsupportedError(
            "the axes table of a scene with objects cannot change: their poses are written in "
            "the old axes", code="AXES_LOCKED", hint="set the table on an empty scene")
    _записать_оси(cont, таблица)
    return таблица


def mask_nodes(scene, cont=None):
    """Узлы объектов масок — всё поддерево контейнера, без него самого."""
    cont = cont or container(scene, create=False)
    if cont is None:
        return []
    return [nd for nd in scene.iter_nodes(cont) if nd is not cont]


def set_units(scene, mask):
    """Единицы сцены по маске: 'cq' — миллиметры, прочие — метры."""
    if mask not in UNITS:
        raise ValueError("mask is one of: %s" % ", ".join(sorted(UNITS)))
    scene.unit = UNITS[mask]
    return scene.unit


def unique_name(scene, base, cont=None, *, exclude=None):
    """Имя в духе Blender, свободное под контейнером: Cube, Cube.001, Cube.002…"""
    cont = cont or container(scene, create=False)
    занятые = {nd.name for nd in scene.iter_nodes(cont) if nd is not exclude} if cont is not None else set()
    base = base or "object"
    if base not in занятые:
        return base
    k = 1
    while "%s.%03d" % (base, k) in занятые:
        k += 1
    return "%s.%03d" % (base, k)
