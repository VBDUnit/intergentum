# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""core.constants — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from .errors import (MalformedError, UnsupportedError, CODE_NOT_IMPLEMENTED)

#: порядок байт машины — малый конец (по байтам массива, без `sys`): одно место для кодеков
#: (PNG, glTF, .m3d) и раскладки BVH
LITTLE_ENDIAN = _array.array("H", [1]).tobytes()[0] == 1


# ─────────────────────────────────────────────────────────────────────────────
# C-4.C — КЛАССИФИКАЦИЯ (PMC) + ОТБОР (SELECT). Сердце булеана.
# РЕСЁРЧ_квадрик_булеан_архитектura.md: PMC = знаки implicit квадрик тела (метод A).
# Таблица отбора: union=A вне B+B вне A; intersection=A внутри B+B внутри A;
# difference A−B=A вне B+B внутри A (инверсия нормалей B).
# ─────────────────────────────────────────────────────────────────────────────

_PMC_OUT = 0


_PMC_IN = 1


_PMC_ON = 2


_BOOL_UNION = "union"


_BOOL_INTERSECTION = "intersection"


_BOOL_DIFFERENCE = "difference"


# ─────────────────────────────────────────────────────────────────────────────
# МОДИФИКАТОРЫ (TD-4). Стек над объектом, как в 3ds Max.
#
# Генератор строит меш (параметры живы), модификаторы его правят по очереди снизу вверх,
# нормали пересчитываются В КОНЦЕ стека — по группам сглаживания, как делает Max.
# Модификатор — ПРОЦЕСС (глагол): существо родится внутри apply() (канон §8).
# ─────────────────────────────────────────────────────────────────────────────

# ─────────────────────────────────────────────────────────────────────────────
# ТИПИЗИРОВАННЫЙ СТЕК (ТЗ v2.1 §1). По стеку течёт Payload(kind, data); элемент
# объявляет, что принимает. Конвертеры «вниз» автоматом, «вверх» — никогда.
# Несовместимый элемент без конвертера ПРОПУСКАЕТСЯ с диагностикой, стек живёт.
# ─────────────────────────────────────────────────────────────────────────────

KIND_SPLINE = "SPLINE"


KIND_POLY = "POLY"


KIND_MESH = "MESH"


KIND_BODY = "BODY"


_KINDS = (KIND_SPLINE, KIND_POLY, KIND_MESH, KIND_BODY)


class Payload:
    """Что течёт по стеку: тип + данные. BODY несёт BRep + именованные построения."""

    __slots__ = ("kind", "data", "notice")

    def __init__(self, kind, data):
        if kind not in _KINDS:
            raise MalformedError("Payload: unknown kind %r (expected one of %s)"
                                 % (kind, ", ".join(_KINDS)))
        self.kind = kind
        self.data = data
        self.notice = None  # optional diagnostic of this evaluation only

    def __repr__(self):
        return "Payload(%s, %s)" % (self.kind, type(self.data).__name__)


class StackItem:
    """База ЛЮБОГО элемента стека — и меш-модификатора, и CAD-фичи (ТЗ §1.2).

    accepts  — какие Kind принимает;
    produces — какой Kind отдаёт (None = тот же, что принял);
    apply(h, payload) -> Payload.

    Старые модификаторы (apply(h, mesh) -> Mesh) продолжают работать без правок: цикл
    распаковывает payload.data и запаковывает результат обратно (адаптер, §1.4).
    """

    accepts = frozenset((KIND_POLY, KIND_MESH))
    produces = None

    @property
    def type_name(self):
        """Имя вида элемента в описании стека (`describe`, `to_text`). Модификаторы задают своё
        атрибутом класса; у прочих (CAD-фичи) — имя класса и, если есть, имя элемента."""
        nm = getattr(self, "name", None)
        return "%s«%s»" % (type(self).__name__, nm) if nm else type(self).__name__

    def apply(self, h, payload):
        raise UnsupportedError("%s does not implement apply()" % type(self).__name__,
                               code=CODE_NOT_IMPLEMENTED)
