# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.cad_object — CAD-тело как объект сцены (ТЗ v2.1 §2).

`CADBody` — это `ModifiedObject` с базой, отдающей пустое CAD-тело. Второго класса стека не
заводим: цикл вычисления, конвертеры, диагностика и кэш уже есть в `ModifiedObject` (Fable #8).

Стрелка зависимостей: `scene` знает `cad`, не наоборот (ARCHITECTURE.md §1).
"""
from ..core.constants import KIND_BODY, Payload
from ..core.errors import CODE_EMPTY_BODY, Diag
from ..mesh.geometry import Mesh
from .entity import SceneObject
from .modifiers import ModifiedObject
from ..cad.body import CadBody
from ..cad.features import Feature
import array as _arr


class _EmptyBodyBase(SceneObject):
    """База стека: пустое CAD-тело с родными плоскостями XY/XZ/YZ."""

    __slots__ = ("eps_overlap", "_rev")
    type_name = "cad_base"

    def __init__(self, eps_overlap=0.01):
        super().__init__()
        object.__setattr__(self, "eps_overlap", float(eps_overlap))
        object.__setattr__(self, "_rev", 0)

    def payload(self, h=None):
        return Payload(KIND_BODY, CadBody(eps_overlap=self.eps_overlap))

    def provides(self):
        return ("triangles",)

    def provide(self, kinds, h=None):
        return {"triangles": [], "positions": []}

    @property
    def mesh(self):
        return Mesh(_arr.array("f"), 0, _arr.array("I"), 0)

    def to_mesh(self, h=None):
        return self.mesh


class CADBody(ModifiedObject):
    """§2 — CAD-тело в сцене: стек построений и операций поверх пустого тела.

    Пустое тело (без операций) рендерится в ничто и оставляет `EMPTY_BODY` в `stack_report()`:
    молчаливая пустота запрещена правилом нуля молчания (§1.4).
    """
    persist_set = ("strict",)

    def persist_args(self):
        """m3d: допуск базы и стек фич — параметрически (тело пересчитается)."""
        return {"eps_overlap": self.base.eps_overlap, "stack": list(self.stack)}

    __slots__ = ()
    type_name = "cad"

    def __init__(self, eps_overlap=0.01, stack=None):
        super().__init__(_EmptyBodyBase(eps_overlap), stack)

    def add(self, feature):
        """Положить построение или операцию НАВЕРХ стека."""
        return super().add(feature)

    def features(self):
        return list(self.stack)

    def body(self):
        """`CadBody` после вычисления стека (с построениями, тегами и B-rep)."""
        _ = self.mesh                                  # прогнать стек
        return getattr(self, "_cad_body", None)

    def stack_report(self):
        rep = super().stack_report()
        cb = getattr(self, "_cad_body", None)
        if cb is not None and cb.is_empty():
            rep = list(rep) + [Diag(self, "ok", CODE_EMPTY_BODY,
                                    "тело пустое: ни одна операция не построила геометрию",
                                    "добавьте SketchFeature + Extrude/Revolve")]
        return rep
