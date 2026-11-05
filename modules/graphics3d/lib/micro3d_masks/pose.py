# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Поза объекта маски: location, rotation (Эйлер XYZ, радианы) или кватернион, scale — в осях
масок; и поправка осей генератора.

Мир сцены (вне рендера) — оси масок: узлы под контейнером масок стоят в них. Генератор либы
(Box, Sphere, Cylinder…) строится в своих осях, поэтому его узел получает поправку
`axes.generator_fix()`:

    узел = T · (R_маски · F) · S'        F = generator_fix(),  S' = generator_scale(S_маски)

**Признак поправки — по начинке узла, а не флагом** (у узла micro3d нет места для своих данных,
и `.m3d` флаг бы не сохранил): `needs_fix(payload)` — генератор либы (кроме Text: текст маски
ставят плоскостью сами) или стек модификаторов над таким генератором. Поэтому после `load`
поза читается так же, как её записали (`Pose.read`).

Если операция превратила генератор в меш (событие `collapsed`: правка граней, булеан), меш
остаётся в осях генератора. `settle_fix(scene, node, pose)` запекает поправку в вершины и
снимает её с узла — тогда признак по начинке снова совпадает с позой. Зовите после каждого
изменения сцены (фасад зовёт после каждого действия).
"""

from . import axes as _axes

from ._lib import micro3d as _m

_БЕЗ_ПОПРАВКИ = ("Text",)


def needs_fix(payload):
    """Нужна ли узлу поправка осей генератора — по его начинке."""
    p = payload
    if isinstance(p, _m.ModifiedObject):
        p = p.base
    return isinstance(p, _m.GeneratedObject) and type(p).__name__ not in _БЕЗ_ПОПРАВКИ


def _v3(t):
    return (t.x, t.y, t.z) if hasattr(t, "x") else tuple(float(c) for c in t)


class Pose:
    """Трансформ объекта маски. `apply(scene, node)` пишет его в узел целиком;
    `Pose.read(node)` — обратно из узла (в том числе после `load`)."""

    __slots__ = ("node", "fix", "location", "rotation", "scale", "quat")

    def __init__(self, node, fix=None):
        self.node = node
        self.fix = needs_fix(node.payload) if fix is None else bool(fix)
        self.location = (0.0, 0.0, 0.0)
        self.rotation = (0.0, 0.0, 0.0)       # Эйлер XYZ, радианы
        self.scale = (1.0, 1.0, 1.0)
        self.quat = None                       # поворот кватернионом (Track To, look_at)

    def mask_rotation(self):
        """Поворот в осях масок как Quat."""
        return self.quat if self.quat is not None else _axes.euler_to_quat(self.rotation)

    def node_transform(self):
        """(translation, rotation Quat, scale) для узла либы."""
        q = self.mask_rotation()
        if self.fix:
            return self.location, _axes.quat_mul(q, _axes.generator_fix()), \
                _axes.generator_scale(self.scale)
        return self.location, q, tuple(self.scale)

    def apply(self, scene, node=None):
        """Записать позу в узел (внутри `scene.edit()` или в процессе сцены)."""
        t, q, s = self.node_transform()
        scene.set_transform(node or self.node, translation=t, rotation=q, scale=s)

    @classmethod
    def read(cls, node, fix=None):
        """Поза маски из узла: снимает поправку генератора, если она у узла есть."""
        п = cls(node, fix)
        п.location = _v3(node.translation)
        q = node.rotation if node.rotation is not None else _axes.IDENTITY
        s = _v3(node.scale)
        if п.fix:
            q = _axes.quat_mul(q, _axes.quat_conj(_axes.generator_fix()))
            s = _axes.mask_scale(s)
        п.rotation = _axes.quat_to_euler(q)
        п.scale = tuple(s)
        return п

    def __repr__(self):
        return "Pose(%r, location=%r, rotation=%r, scale=%r%s)" % (
            getattr(self.node, "name", None), self.location, self.rotation, self.scale,
            ", fix" if self.fix else "")


def settle_fix(scene, node, pose):
    """Генератор стал мешем — запечь поправку осей в вершины и снять её с узла.
    → True, если запёк. Внутри `scene.edit()` или процесса сцены."""
    if not pose.fix or needs_fix(node.payload):
        return False
    p = node.payload
    if not isinstance(p, (_m.PolyMesh, _m.Mesh)):
        return False
    поз = p.positions
    n = len(поз) // 3
    новые = []
    for i in range(n):
        новые.extend(_axes.generator_to_mask((поз[3 * i], поз[3 * i + 1], поз[3 * i + 2])))
    node.payload = p.with_positions(новые)
    pose.fix = False
    pose.apply(scene, node)
    return True
