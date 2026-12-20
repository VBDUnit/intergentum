# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""io.stl — STL (двоичный и текстовый): декод из БАЙТОВ и энкод в байты (АРХ_IO §1, §5)."""
import math
import array as _array
import struct as _struct

from ..core.errors import MalformedError, UnsupportedError
from ..mesh.topology import float_positions
from ..core.linalg import normal_matrix
from ..cad.sampling import sample_for_export
from ..scene.cad_object import CADBody
from .common import mesh_export_nodes, require_faces
from .common import Format, ImportResult, Report, as_bytes, file_frame, register
from ..scene.entity import (_proc_fn)
from ..scene.scene import (Scene)


def _sniff_stl(data):
    if len(data) >= 84:
        count = _struct.unpack_from("<I", data, 80)[0]
        if len(data) == 84 + 50 * count:
            return "binary"
    head = data[:512].lstrip()
    if head[:5].lower() == b"solid" and b"facet" in data[:2048].lower():
        return "ascii"
    if len(data) >= 84:
        return "binary"
    raise MalformedError("does not look like STL")


def _decode_stl_binary(data, scene, name, parent):
    h = scene.h
    if len(data) < 84:
        raise MalformedError("STL binary: shorter than the header")
    count = _struct.unpack_from("<I", data, 80)[0]
    h.bits_cost(count, 30)
    h.stress()
    h.stress_amount(count / 128.0)   # заряд по ЗАЯВЛЕННОМУ (§25) до чтения
    avail = (len(data) - 84) // 50
    if count > avail:                             # заявлено больше, чем есть: обрубок/ложь (§25)
        raise MalformedError("STL binary: %d facets declared, %d in the data" % (count, avail))
    n = count
    if n <= 0:
        raise MalformedError("STL binary: zero facets")
    pos = h.alloc_array("f", 9 * n, 0.0)          # под кортизолом
    nrm = h.alloc_array("f", 3 * n, 0.0)
    h.bits_cost(3 * n, 30); h.charge(3 * n * 4)   # индексы STL; норма до ~1млрд
    idx = _array.array("I", range(3 * n))         # генератор → без промежуточного списка
    unpack = _struct.unpack_from
    off = 84; pi = 0
    for i in range(n):
        v = unpack("<12f", data, off); off += 50
        nx, ny, nz = v[0], v[1], v[2]
        pos[pi] = v[3]; pos[pi + 1] = v[4]; pos[pi + 2] = v[5]
        pos[pi + 3] = v[6]; pos[pi + 4] = v[7]; pos[pi + 5] = v[8]
        pos[pi + 6] = v[9]; pos[pi + 7] = v[10]; pos[pi + 8] = v[11]
        nrm[3*i], nrm[3*i+1], nrm[3*i+2] = nx, ny, nz
        pi += 9
        if (i & 0x3fff) == 0:
            h.stress()
            h.stress_amount(63)   # периодический серотонин (батч, §22)
    node = scene.add_mesh_buffers(pos, 3*n, idx, n, parent=parent, name=name)
    node.payload.faces.add("facet_normal", nrm, 3)
    return node


def _decode_stl_ascii(text, scene, name, parent):
    h = scene.h
    h.stress()
    h.stress_amount(len(text)   / 1024.0)            # заряд по длине ДО парса (§14)
    toks = text.split()
    L = len(toks)
    pos = []; nrm = []
    cur = (0.0, 0.0, 0.0)
    i = 0
    try:
        while i < L:
            t = toks[i]
            if t == "facet":
                cur = (float(toks[i + 2]), float(toks[i + 3]), float(toks[i + 4]))
                i += 5
                h.stress()
            elif t == "vertex":
                pos.extend((float(toks[i + 1]), float(toks[i + 2]), float(toks[i + 3])))
                if len(pos) % 9 == 0:
                    nrm.extend(cur)
                i += 4
            else:
                i += 1
    except (IndexError, ValueError):
        raise MalformedError("STL ascii: broken token")
    vcount = len(pos) // 3
    if vcount < 3 or vcount % 3 != 0:
        raise MalformedError("STL ascii: vertex count is not a multiple of 3")
    node = scene.add_mesh(pos, list(range(vcount)), parent=parent, name=name)
    h.charge(4*vcount)
    node.payload.faces.add("facet_normal", _array.array("f", nrm), 3)
    return node


def decode_stl(data, scene=None, name="stl", limits=None, parent=None):
    """STL (байты; двоичный или текстовый) → `ImportResult`: меш в сцене (новой, если не дана)."""
    data = as_bytes(data, "decode_stl")
    if scene is None:
        scene = Scene(limits)
    with scene.appending(parent if parent is not None else scene.root):
        rep = Report()
        file_frame(rep, 'STL', None, scene.axes)
        rep.note("STL: no unit metadata — coordinates in scene units")               # осей формат не несёт (АРХ_ОСИ §5)
        h = scene.h
        h.stress()
        h.stress_amount(len(data) / 4096.0)          # §3 величина: разбор ~ линейно от байт
        if _sniff_stl(data) == "binary":
            nd = _decode_stl_binary(data, scene, name, parent)
            extra = len(data) - 84 - 50 * nd.payload.triangle_count
            if extra:
                rep.skip("a tail of %d bytes after the facets" % extra, "beyond the declared facet count")
        else:
            nd = _decode_stl_ascii(bytes(data).decode("latin-1", "replace"), scene, name, parent)
        rep.note("triangles", nd.payload.triangle_count)
        return ImportResult(scene, nd, rep)


@_proc_fn
def encode_stl(scene, node=None, *, tolerance=None, angular_tolerance=None, report=None):
    """Записать все меши поддерева в binary STL (bytes), в МИРОВЫХ координатах."""
    h = scene.h
    meshes = mesh_export_nodes(scene, node, "STL", report)           # TD-4: любой объект с треугольниками
    _gc = {}
    for nd in meshes:
        payload = nd.payload
        if tolerance is not None or angular_tolerance is not None:
            if not isinstance(payload, CADBody):
                raise UnsupportedError("STL tolerance requires CAD surfaces. Omit it when exporting a mesh.",
                                       code="TESSELLATION_TOLERANCE")
            payload = sample_for_export(payload.body(h=h), h, nd.world_matrix(), tolerance, angular_tolerance)
        if isinstance(payload, CADBody):
            payload = payload._mesh_in(h)
        data = payload.provide(["triangles", "positions"], h)
        if "cad_chord_estimate" in getattr(payload,"faces",()) and "normal" in payload.tri_corners:
            data["surface"] = payload.tri_corners.column("normal")[1]
        require_faces(len(data["triangles"]) // 3, "STL", nd)
        _gc[id(nd)] = data
    total = 0
    for nd in meshes:
        total += len(_gc[id(nd)]["triangles"]) // 3
    h.bits_cost(total, 30)                   # total=треугольники; норма млн, >1млрд абсурд
    h.stress()                               # §1 пол + §2 упорство
    h.stress_amount(total / 128.0)           # §3 величина: запись ~ линейно от граней
    h.charge(84 + 50 * total)
    out = bytearray(b"\x00" * 80)
    out.extend(_struct.pack("<I", total))
    pack = _struct.pack
    for nd in meshes:
        W = nd.world_matrix()
        _g = _gc[id(nd)]
        pos = _g["positions"]; idx = _g["triangles"]
        with h.scope():
            h.stress_amount(1+len(pos)/16)
            world = h.alloc_array("d",len(pos))
            for i in range(0,len(pos),3):
                world[i],world[i+1],world[i+2] = W.transform_point(pos[i],pos[i+1],pos[i+2])
            transform = normal_matrix(W.m)
            sense = -1 if W.reflected else 1

            def direction(v):
                # Test in the original index order. Mirrored winding is
                # corrected once when writing the transformed triangles.
                return tuple(sense*(transform[i]*v[0]+transform[i+1]*v[1]+transform[i+2]*v[2])
                             for i in (0,3,6))

            packed = float_positions(h, world, idx, "STL "+str(nd.name),
                                     normals=_g.get("surface"),normal_map=direction)
            del world
            for ii in range(0,len(idx),3):
                i,j,k = 3*idx[ii],3*idx[ii+1],3*idx[ii+2]
                if sense < 0:
                    j,k = k,j
                ax,ay,az = packed[i],packed[i+1],packed[i+2]
                bx,by,bz = packed[j],packed[j+1],packed[j+2]
                cx,cy,cz = packed[k],packed[k+1],packed[k+2]
                ux = bx - ax; uy = by - ay; uz = bz - az
                vx = cx - ax; vy = cy - ay; vz = cz - az
                nx = uy * vz - uz * vy; ny = uz * vx - ux * vz; nz = ux * vy - uy * vx
                nlm = math.sqrt(nx * nx + ny * ny + nz * nz)
                if nlm > 0.0:
                    nx /= nlm; ny /= nlm; nz /= nlm
                out.extend(pack("<12fH", nx, ny, nz, ax, ay, az, bx, by, bz, cx, cy, cz, 0))
            del packed
    return bytes(out)


register(Format("stl", (".stl",), decode_stl, encode_stl))
