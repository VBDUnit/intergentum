# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""mesh.geometry_persist — объявления сохранения Mesh и PolyMesh для `.m3d` (АРХ_IO §2), вынесены
примесями из `mesh/geometry.py` (предел размера модуля): аргументы конструктора — все колонки,
PolyMesh собирается публичным строителем `from_faces` (топология проверяется заново)."""
import array as _array

from ..core.errors import MalformedError
from .table import PropertyTable


class _MeshPersist:
    __slots__ = ()

    def persist_args(self):
        """m3d: массивы и ВСЕ колонки: каналы вершин, маски сглаживания, грани (с material_id,
        debug_id, родословной), номер грани треугольника, углы."""
        return {"positions": self.positions, "vertex_count": self.vertex_count, "indices": self.indices,
                "triangle_count": self.triangle_count, "channels": dict(self.channels),
                "smoothing": self.smoothing, "faces": self._faces, "tri_face": self.tri_face,
                "corners": self._corners if len(self._corners.columns()) else None}


class _PolyPersist:
    __slots__ = ()

    def persist_args(self):
        """m3d: грани списками вершин (обход от `f_half`), маски, материалы, каналы, углы (в порядке
        обхода граней), прочие колонки граней. Сборка — `from_faces` (проверяет топологию заново)."""
        sizes, order = _array.array("I"), []
        for f in range(self.face_count):
            loop = self.face_halfedges(f)
            sizes.append(len(loop))
            order.extend(loop)
        verts = _array.array("I", (self.he_vertex[e] for e in order))
        corners = None
        if self._corners is not None and len(self._corners.columns()):
            corners = {}
            for key, (comp, data) in self._corners.columns().items():
                col = _array.array(data.typecode) if isinstance(data, _array.array) else []
                for e in order:
                    col.extend(data[e * comp:(e + 1) * comp])
                corners[key] = (comp, col)
        cols = {k: v for k, v in self.faces.columns().items() if k != "material_id"}
        return {"positions": self.positions, "vertex_count": self.vertex_count, "face_sizes": sizes, "face_verts": verts,
                "smoothing": self.f_smoothing if self._has_masks or any(self.f_smoothing) else None, "material_id": self.f_material,
                "channels": dict(self.channels), "corners": corners,
                "face_table": PropertyTable(self.face_count, cols) if cols else None}

    @classmethod
    def persist_build(cls, args, h, report):
        sizes, verts = args.pop("face_sizes", None), args.pop("face_verts", None)
        if not isinstance(sizes, _array.array) or not isinstance(verts, _array.array) or sum(sizes) != len(verts):
            raise MalformedError("PolyMesh: face_sizes/face_verts — arrays, sum of sizes = number of face vertices")
        if not len(sizes):
            return cls.empty()                     # законно пустой (булеан «A − A»): письмо канона К9
        faces, i = [], 0
        for k in sizes:
            h.stress()
            faces.append(verts[i:i + k])
            i += k
        return cls.from_faces(h, faces=faces, **args)
