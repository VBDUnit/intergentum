# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""io.scene_text — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..core.fmt import (_fmt, _vec3)
from ..materials.material import (DEFAULT_MATERIAL, Material)
from ..scene.entity import (Empty, _proc_fn, is_geometry)


def _swatch(mat):
    """Плоский цвет материала для строки сцены: пресет с плоским видом (`resolve`) — его base_color;
    произвольный граф (`Material`, найдено в приёмке S4: падал) — константа base_color, если задана,
    иначе None («граф»)."""
    if type(mat).resolve is not Material.resolve:
        return mat.resolve()["base_color"]
    c = mat.effective_params().get("base_color")
    if isinstance(c, (tuple, list)) and len(c) >= 3 and all(isinstance(x, (int, float)) for x in c[:3]):
        return c
    return None


def _node_line(scene, nd, d):
    ind = "  " * d
    p = nd.payload
    wp = nd.world_matrix().transform_point(0.0, 0.0, 0.0)
    at = " @%s" % _vec3(wp)
    # root/empty — узловые случаи (про место в дереве, не про payload)
    if nd is scene.root:
        return "%sroot \"%s\"" % (ind, nd.name)
    if isinstance(p, Empty):
        kids = " (%d children)" % len(nd.children) if nd.children else ""
        return "%sempty \"%s\"%s%s" % (ind, nd.name, at, kids)
    # СУТЬ типа объект описывает сам (полиморфно, describe()). Имя узла вставляем после
    # первого слова-вида; материал/размер добавляем для геометрии (забота сцены, не типа).
    desc = p.describe()
    head, _, tail = desc.partition(" ")
    named = "%s%s \"%s\"%s" % (ind, head, nd.name, (" " + tail) if tail else "")
    if is_geometry(p):
        mat = nd.material or DEFAULT_MATERIAL
        c = _swatch(mat)
        bb = scene.world_aabb(nd, include_children=False)
        size = ""
        if bb is not None:
            size = " size %sx%sx%s" % (_fmt(bb[1][0] - bb[0][0]),
                                       _fmt(bb[1][1] - bb[0][1]),
                                       _fmt(bb[1][2] - bb[0][2]))
        rgb = "rgb(%s,%s,%s)" % (_fmt(c[0]), _fmt(c[1]), _fmt(c[2])) if c is not None else "graph"
        return "%s mat=%s %s%s%s" % (named, mat.name, rgb, at, size)
    return "%s%s" % (named, at)


def _surface_lines(scene, nd, d, h):
    """Строки поверхностей узла (`faces=True`): имя и цвет — как подпись и заливка кадра разметки
    уровня `surface` (данные — `NameRegistry.surfaces`, текст — здесь)."""
    ind = "  " * (d + 1)
    out = []
    for s in scene.names.surfaces(nd, scene.surfaces.angle_for(nd), h):
        fs = [f for f in s["faces"] if f]
        more = " …+%d" % (len(fs) - 12) if len(fs) > 12 else ""
        bits = ["%s◦ %s %s" % (ind, s["name"], s["color_name"])]
        if s["surface"]:
            bits.append(str(s["surface"]))
        if s["tags"]:
            bits.append("[%s]" % ", ".join(s["tags"]))
        bits.append("faces %d: %s%s" % (len(fs), " ".join(fs[:12]), more))
        out.append(" ".join(bits))
    return out


@_proc_fn
def scene_text(scene, node=None, faces=False):
    """Сцена → компактное текстовое описание (str) для контекста LLM. `faces=True` — под узлом с
    геометрией его поверхности: короткое имя, название цвета, вид, теги и имена граней — те же, что
    подписи и цвета разметки (`face_markup()`) и отчёт действия (`Scene.track`)."""
    h = scene.h
    root = node if node is not None else scene.root
    total_nodes = 0
    total_tris = 0
    for nd in scene.iter_nodes(root):
        total_nodes += 1
        if is_geometry(nd.payload):
            total_tris += len(nd.payload.provide(["triangles"])["triangles"]) // 3
    lines = ["scene: %d nodes, %d triangles" % (total_nodes, total_tris)]
    bb = scene.world_aabb(root)
    if bb is not None:
        lines.append("world bbox: %s .. %s (size %sx%sx%s)" %
                     (_vec3(bb[0]), _vec3(bb[1]),
                      _fmt(bb[1][0] - bb[0][0]), _fmt(bb[1][1] - bb[0][1]),
                      _fmt(bb[1][2] - bb[0][2])))
    lines.append("")
    # дерево с отступами, дети в порядке добавления
    stack = [(root, 0)]
    while stack:
        nd, d = stack.pop()
        h.stress()
        lines.append(_node_line(scene, nd, d))
        if faces and nd is not scene.root and is_geometry(nd.payload):
            lines.extend(_surface_lines(scene, nd, d, h))
        for c in reversed(nd.children):
            stack.append((c, d + 1))
    return "\n".join(lines)
