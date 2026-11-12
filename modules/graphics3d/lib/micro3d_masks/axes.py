# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Оси масок ↔ оси micro3d — ОДНА таблица, всё остальное выводится из неё.

Маски (Blender, CadQuery, trimesh): Z вверх, правая тройка. micro3d: Y вверх (как 3ds Max).
Таблица говорит, какой оси либы соответствует каждая ось масок и с каким знаком:

    {"x": "+x", "y": "-z", "z": "+y"}      (по умолчанию)

читается «ось X масок — это +X либы, ось Y масок — это −Z либы, ось Z масок — это +Y либы».
Из неё строится матрица R (вектор масок → вектор либы, `to_lib`), и из R выводятся:

    to_lib(v) = R·v, from_lib(v) = Rᵀ·v      точки и направления
    container_rotation() = кватернион R      поворот контейнера масок на время рендера,
                                              видов, glTF и 3MF (мир масок → мир либы)
    generator_fix() = кватернион Rᵀ          поправка узла генератора: генераторы либы стоят
                                              по своим осям, маске нужен их «верх» по Z масок
    generator_scale(s) / mask_scale(s)       перестановка масштаба между осями масок и
                                              локальными осями генератора

Принимается только поворот: определитель R = +1. Зеркальная таблица вывернула бы грани
(нормали, порядок обхода) — `ValueError` с текстом, а не тихо испорченная сцена.

Верх масок (Z) обязан идти в верх либы `LIB_UP` ("+y"): генераторы micro3d (Box, Cylinder,
Cone, Teapot…), пол и свет по умолчанию стоят по +Y либы. Таблица с другим верхом положила бы
примитивы набок — тоже `ValueError`. Свободно остальное: куда смотрят X и Y масок в либе
(какой стороной генератор либы повёрнут к «переду» маски).

Файлы чужих форматов (glTF, 3MF) от таблицы НЕ зависят: их оси заданы спецификацией и тем, как
пишет Blender (`FILE_AXES`: X → X, Y → −Z, Z → Y). Поэтому glb, записанный здесь, открывается в
Blender так же, как его собственный, при любой верной таблице (`file_rotation`, `file_fix`).

**Таблица — свойство сцены** (с 1.2.0). Она записана в контейнере масок сцены (начинка узла
"world" — `Empty`, её имя `world axes=x:+x,y:-z,z:+y` уходит в `.m3d` средствами либы) и
читается оттуда: сцена, собранная с таблицей оператора, остаётся в ней и в тулах, и в скриптах,
и в файлах. Задаёт её `scene.set_scene_axes(scene, таблица)` до первого объекта.

Какая таблица действует сейчас — **контекст** (`contextvars`: свой у каждого потока и каждой
задачи asyncio, гонки между сеансами одного процесса нет):

    with axes.using(scene):          # таблица этой сцены на время блока
        ...
    axes.activate(scene)             # без блока — до следующего activate (фасад: на входе в мир)

Функции `micro3d_masks.blender` включают таблицу своей сцены сами. Без контекста действует
умолчание процесса: `set_axes(таблица)` — оно же таблица новых сцен; `set_axes(None)` —
вернуть `DEFAULT_AXES`. `get_axes()` / `matrix()` — таблица и матрица текущего контекста.

Менять таблицу сцены, где уже есть объекты масок, нельзя: позы узлов записаны в её осях.
"""

import contextlib
import contextvars
import math

from ._lib import micro3d as _m

DEFAULT_AXES = {"x": "+x", "y": "-z", "z": "+y"}
LIB_UP = "+y"                                            # верх micro3d
FILE_AXES = {"x": "+x", "y": "-z", "z": "+y"}            # glTF/3MF ↔ Blender, не настраивается

_ОСИ = ("x", "y", "z")
_состояние = {"таблица": dict(DEFAULT_AXES), "R": None}     # умолчание процесса
# Таблица текущего контекста: (таблица, R) или None — тогда умолчание процесса.
_контекст = contextvars.ContextVar("micro3d_masks_axes", default=None)


def _матрица(таблица, проверить_верх=True):
    if not isinstance(таблица, dict) or set(таблица) != set(_ОСИ):
        raise ValueError("the axes table maps each of 'x', 'y', 'z' of the masks to a library "
                         "axis with a sign, such as {'x': '+x', 'y': '-z', 'z': '+y'}")
    R = [[0.0] * 3 for _ in range(3)]
    занятые = set()
    for i, ось_маски in enumerate(_ОСИ):
        значение = таблица[ось_маски]
        if not isinstance(значение, str) or len(значение) != 2 or значение[0] not in "+-" or \
                значение[1] not in _ОСИ:
            raise ValueError("axis %r: the value is a sign and a library axis, such as '+y' or "
                             "'-z' (got %r)" % (ось_маски, значение))
        j = _ОСИ.index(значение[1])
        if j in занятые:
            raise ValueError("library axis %r is used twice in the axes table" % значение[1])
        занятые.add(j)
        R[j][i] = 1.0 if значение[0] == "+" else -1.0
    det = (R[0][0] * (R[1][1] * R[2][2] - R[1][2] * R[2][1])
           - R[0][1] * (R[1][0] * R[2][2] - R[1][2] * R[2][0])
           + R[0][2] * (R[1][0] * R[2][1] - R[1][1] * R[2][0]))
    if det < 0:
        raise ValueError("the axes table is a mirror (determinant -1): it would turn faces "
                         "inside out; flip the sign of one axis to make it a rotation")
    if проверить_верх and таблица["z"] != LIB_UP:
        raise ValueError("the masks' up axis z must be the library's up %r (got %r): micro3d "
                         "primitives, the ground and default lights stand on %s"
                         % (LIB_UP, таблица["z"], LIB_UP))
    return tuple(tuple(r) for r in R)


def check_axes(table):
    """Проверенная копия таблицы (нижний регистр). Ошибка — ValueError с текстом."""
    таблица = {str(k).lower(): str(v).lower() for k, v in dict(table).items()}
    _матрица(таблица)
    return таблица


def set_axes(table=None):
    """Умолчание процесса — таблица новых сцен и вызовов без контекста (None — DEFAULT_AXES).
    Проверяет её; ошибка — ValueError."""
    таблица = dict(DEFAULT_AXES) if table is None else check_axes(table)
    R = _матрица(таблица)
    _состояние["таблица"] = таблица
    _состояние["R"] = R


def default_axes():
    """Умолчание процесса (копия) — его получит новая сцена."""
    return dict(_состояние["таблица"])


def _текущие():
    пара = _контекст.get()
    if пара is not None:
        return пара
    if _состояние["R"] is None:
        _состояние["R"] = _матрица(_состояние["таблица"])
    return _состояние["таблица"], _состояние["R"]


def get_axes():
    """Таблица осей текущего контекста (копия): сцены из `using`/`activate` или умолчание."""
    return dict(_текущие()[0])


def matrix():
    """R — матрица 3×3 (кортеж строк) текущего контекста: вектор масок → вектор либы."""
    return _текущие()[1]


def _пара(scene_or_table):
    """Сцена (её таблица), таблица-словарь или None (умолчание процесса) → (таблица, R)."""
    if scene_or_table is None:
        таблица = dict(_состояние["таблица"])
    elif isinstance(scene_or_table, dict):
        таблица = check_axes(scene_or_table)
    else:
        from .scene import scene_axes          # сцена → таблица из её контейнера
        таблица = scene_axes(scene_or_table)
    return таблица, _матрица(таблица)


def prepare(scene_or_table):
    """Готовая пара (таблица, матрица) сцены — чтобы включать её часто и дёшево
    (`activate(пара)`)."""
    return _пара(scene_or_table)


def activate(scene_or_table):
    """Включить таблицу сцены, таблицу-словарь или готовую пару `prepare()` в текущем
    контексте до следующего `activate`. → токен для `deactivate`."""
    if isinstance(scene_or_table, tuple) and len(scene_or_table) == 2:
        if _контекст.get() is scene_or_table:
            return None
        return _контекст.set(scene_or_table)
    return _контекст.set(_пара(scene_or_table))


def deactivate(token):
    """Вернуть контекст, каким он был до `activate`."""
    if token is not None:
        _контекст.reset(token)


@contextlib.contextmanager
def using(scene_or_table):
    """Таблица сцены (или таблица-словарь) на время блока: `with axes.using(scene): …`."""
    токен = _контекст.set(_пара(scene_or_table))
    try:
        yield get_axes()
    finally:
        _контекст.reset(токен)


def _умножить(M, v):
    return (M[0][0] * v[0] + M[0][1] * v[1] + M[0][2] * v[2],
            M[1][0] * v[0] + M[1][1] * v[1] + M[1][2] * v[2],
            M[2][0] * v[0] + M[2][1] * v[1] + M[2][2] * v[2])


def _транспонировать(M):
    return tuple(tuple(M[j][i] for j in range(3)) for i in range(3))


def to_lib(v):
    """Точка или вектор в осях масок → в осях либы."""
    return _умножить(matrix(), tuple(float(c) for c in v))


def from_lib(v):
    """Точка или вектор в осях либы → в осях масок."""
    return _умножить(_транспонировать(matrix()), tuple(float(c) for c in v))


# ── кватернионы (micro3d.Quat — x, y, z, w) ──

IDENTITY = _m.Quat(0.0, 0.0, 0.0, 1.0)


def quat_mul(a, b):
    """Произведение a·b (сначала b, потом a)."""
    return _m.Quat(
        a.w * b.x + a.x * b.w + a.y * b.z - a.z * b.y,
        a.w * b.y - a.x * b.z + a.y * b.w + a.z * b.x,
        a.w * b.z + a.x * b.y - a.y * b.x + a.z * b.w,
        a.w * b.w - a.x * b.x - a.y * b.y - a.z * b.z)


def quat_conj(q):
    """Сопряжённый (обратный для единичного) кватернион."""
    return _m.Quat(-q.x, -q.y, -q.z, q.w)


def quat_from_matrix(M):
    """Матрица поворота 3×3 (кортеж строк) → Quat."""
    m00, m01, m02 = M[0]
    m10, m11, m12 = M[1]
    m20, m21, m22 = M[2]
    tr = m00 + m11 + m22
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2
        return _m.Quat((m21 - m12) / s, (m02 - m20) / s, (m10 - m01) / s, 0.25 * s)
    if m00 > m11 and m00 > m22:
        s = math.sqrt(1.0 + m00 - m11 - m22) * 2
        return _m.Quat(0.25 * s, (m01 + m10) / s, (m02 + m20) / s, (m21 - m12) / s)
    if m11 > m22:
        s = math.sqrt(1.0 + m11 - m00 - m22) * 2
        return _m.Quat((m01 + m10) / s, 0.25 * s, (m12 + m21) / s, (m02 - m20) / s)
    s = math.sqrt(1.0 + m22 - m00 - m11) * 2
    return _m.Quat((m02 + m20) / s, (m12 + m21) / s, 0.25 * s, (m10 - m01) / s)


def quat_from_axes(x, y, z):
    """Базис (столбцы x, y, z — куда идут оси) → Quat."""
    return quat_from_matrix(((x[0], y[0], z[0]), (x[1], y[1], z[1]), (x[2], y[2], z[2])))


def euler_to_quat(e, order="XYZ"):
    """Эйлер Blender (радианы; XYZ — сначала X, потом Y, потом Z, оси мира) → Quat."""
    q = IDENTITY
    for ось, угол in zip(order, e):
        вектор = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}[ось]
        q = quat_mul(_m.Quat.from_axis_angle(_m.Vec3(*вектор), float(угол)), q)
    return q


def quat_to_euler(q):
    """Quat → Эйлер XYZ (радианы), как `to_euler('XYZ')` в Blender."""
    x, y, z, w = q.x, q.y, q.z, q.w
    m00 = 1 - 2 * (y * y + z * z)
    m10 = 2 * (x * y + z * w)
    m20 = 2 * (x * z - y * w)
    m21 = 2 * (y * z + x * w)
    m22 = 1 - 2 * (x * x + y * y)
    m11 = 1 - 2 * (x * x + z * z)
    sy = -m20
    sy = 1.0 if sy > 1.0 else (-1.0 if sy < -1.0 else sy)
    ey = math.asin(sy)
    if abs(sy) < 0.999999:
        ex = math.atan2(m21, m22)
        ez = math.atan2(m10, m00)
    else:
        ex = math.atan2(-2 * (y * z - x * w), m11)
        ez = 0.0
    return (ex, ey, ez)


def file_rotation():
    """Поворот контейнера масок на время записи glTF/3MF: мир масок → оси файла (FILE_AXES)."""
    return quat_from_matrix(_матрица(FILE_AXES, False))


def file_fix():
    """Поворот обёртки при чтении glTF/3MF: оси файла → мир масок (обратное к file_rotation)."""
    return quat_from_matrix(_транспонировать(_матрица(FILE_AXES, False)))


def container_rotation():
    """Поворот контейнера масок на время рендера и экспорта: мир масок → мир либы (R)."""
    return quat_from_matrix(matrix())


def generator_fix():
    """Поправка узла генератора (Rᵀ): локальные оси генератора либы → оси масок."""
    return quat_from_matrix(_транспонировать(matrix()))


def generator_scale(s):
    """Масштаб в осях масок → масштаб узла генератора (в его локальных осях)."""
    R = matrix()
    out = [1.0, 1.0, 1.0]
    for j in range(3):
        for i in range(3):
            if R[j][i]:
                out[j] = float(s[i])
    return tuple(out)


def mask_scale(s):
    """Масштаб узла генератора → масштаб в осях масок (обратное к generator_scale)."""
    R = matrix()
    out = [1.0, 1.0, 1.0]
    for j in range(3):
        for i in range(3):
            if R[j][i]:
                out[i] = float(s[j])
    return tuple(out)


def generator_to_mask(v):
    """Точка или вектор в локальных осях генератора → в локальных осях маски (Rᵀ·v)."""
    return from_lib(v)


def mask_to_generator(v):
    """Точка или вектор в локальных осях маски → в локальных осях генератора (R·v)."""
    return to_lib(v)
