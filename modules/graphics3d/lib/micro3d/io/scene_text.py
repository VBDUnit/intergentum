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
from ..core.errors import MalformedError
from ..materials.graph import Const, Node, Tex
from ..materials.mapping import Mapping
from ..materials.material import MultiMaterial
from ..materials.texture import Texture
from ..render.assign import face_material, _node_material, geometry_faces
from ..scene.entity import (Empty, _proc_fn, is_geometry)


class _MaterialText:
    """Describe the bindings. No shading point, evaluation or graph compilation is involved."""
    def __init__(self, h):
        self.h = h
        self.memo = {}

    def dependencies(self, node):
        h = self.h
        h.stress()
        if node in self.memo:
            return self.memo[node]
        h.charge(1024)
        names = {}
        if isinstance(node, Texture):
            names[type(node).__name__] = None
            children = (node.coords_node(), *node.inputs().values())
        elif isinstance(node, Node):
            if isinstance(node, Tex):
                names[type(node.texture).__name__] = None
            if isinstance(node, Mapping):
                needs = list(node.requirements())
                if "screen" in needs or "view_dir_d" in needs:
                    needs.append("camera")
                names["%s(%s)" % (type(node).__name__, ", ".join(needs))] = None
            else:
                for read in node.own_reads():
                    names["%s.%s" % read] = None
            children = node.inputs.values()
        else:
            raise MalformedError("material graph: expected a node")
        h.stress_amount(len(children) / 16)
        with h.descend():
            for child in children:
                if isinstance(child, (Node, Texture)):
                    # Bound the summary of each shared branch, still validate every edge.
                    for name in self.dependencies(child):
                        if len(names) >= 12:
                            names["…"] = None
                            break
                        names[name] = None
                elif not isinstance(node, Texture):
                    raise MalformedError("material graph: invalid input of %s" % type(node).__name__)
        self.memo[node] = tuple(names)
        return self.memo[node]

    def material(self, mat):
        h = self.h
        h.stress()
        if mat in self.memo:
            return self.memo[mat]
        h.charge(512 + 128 * len(mat.params))
        fields = []
        for key, value in mat.effective_params(h).items():
            if isinstance(value, Const):
                value = value.value
            if isinstance(value, (Texture, Node)):
                deps = self.dependencies(value)
                kind = type(value).__name__
                if kind in deps or isinstance(value, Tex):
                    kind = ""
                fields.append("%s=%s" % (key, " ".join(x for x in (kind, *deps) if x)))
            elif key in ("base_color", "color", "emissive") and isinstance(value, (list, tuple)):
                if key != "emissive" or any(value):
                    fields.append("%s=linear rgb(%s)" % (key, ",".join(_fmt(v) for v in value[:3])))
            elif key in ("roughness", "metallic") and isinstance(value, (float, int)):
                fields.append("%s=%s" % (key, _fmt(value)))
        line = "%s %s" % (type(mat).__name__, " ".join(fields) or "graph")
        h.charge(4 * len(line))
        self.memo[mat] = line
        return line

    def describe(self, node, count):
        mat = _node_material(node)
        if not isinstance(mat, MultiMaterial):
            return mat, self.material(mat)
        h = self.h
        faces, tri_face = geometry_faces(node.payload)
        if faces is not None and tri_face is None and len(faces) != count:
            faces = None
        h.stress_amount(count / 16)
        slots = {}
        for t in range(count):
            face = tri_face[t] if tri_face is not None else t
            path = []
            sub = face_material(mat, faces, face, h, path)
            key = (tuple(path), sub)
            if key not in slots:
                h.charge(512 + 128 * len(path))
            slots[key] = slots.get(key, 0) + 1
        lines = []
        for (path, sub), n in slots.items():
            text = self.material(sub)
            if len(lines) < 16:
                lines.append("%s %d triangles: %s %s" % ("/".join(path), n, sub.name, text))
        if len(slots) > len(lines):
            lines.append("+%d slots" % (len(slots) - len(lines)))
        return mat, "MultiMaterial[%s]" % ("; ".join(lines) or "no triangles")


def _node_line(scene, nd, d, materials, count):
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
        mat, description = materials.describe(nd, count)
        bb = scene.world_aabb(nd, include_children=False)
        size = ""
        if bb is not None:
            size = " size %sx%sx%s" % (_fmt(bb[1][0] - bb[0][0]),
                                       _fmt(bb[1][1] - bb[0][1]),
                                       _fmt(bb[1][2] - bb[0][2]))
        return "%s mat=%s %s%s%s" % (named, mat.name, description, at, size)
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
    materials = _MaterialText(h)
    counts = {}
    for nd in scene.iter_nodes(root):
        total_nodes += 1
        if is_geometry(nd.payload):
            h.charge(96)
            counts[nd.id] = len(nd.payload.provide(["triangles"], h)["triangles"]) // 3
            total_tris += counts[nd.id]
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
        lines.append(_node_line(scene, nd, d, materials, counts.get(nd.id, 0)))
        if faces and nd is not scene.root and is_geometry(nd.payload):
            lines.extend(_surface_lines(scene, nd, d, h))
        for c in reversed(nd.children):
            stack.append((c, d + 1))
    return "\n".join(lines)
