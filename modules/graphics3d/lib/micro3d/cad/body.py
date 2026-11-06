# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""cad.body — чистое «тело + построения» без сцены (ТЗ v2.1 §8, Payload BODY).

Это ДАННЫЕ, текущие по стеку как `Payload(KIND_BODY, CadBody)`. Обёртка для сцены —
`scene.cad_object.CADBody`, и она знает про этот модуль, а не наоборот.
"""
from ..core.errors import MalformedError
from ..core.ident import UniqueNames, stable_id
from ..core.palette import color_name, id_color
from ..mesh.faceid import face_color_id
from ..brep.align import brep_align_geometry
from ..core.errors import UnsupportedError
from ..brep.topology import BRep
from .datums import origin_planes


class CadBody:
    """B-rep + именованные построения (§1.1): points / axes / planes / sketches."""

    __slots__ = ("_brep", "points", "axes", "planes", "sketches", "current_sketch",
                 "eps_overlap", "tags")

    def __init__(self, brep=None, eps_overlap=0.01):
        self._brep = brep if brep is not None else BRep()
        self.points = {}
        self.axes = {}
        self.planes = origin_planes()      # XY/XZ/YZ есть с рождения
        self.sketches = {}
        self.current_sketch = None
        self.eps_overlap = float(eps_overlap)
        self.tags = {}                     # id(face) → набор тегов, ЖИВЁТ ОДИН ПРОХОД (§6)


    @property
    def brep(self):
        return self._brep

    @brep.setter
    def brep(self, value):
        # S1 (Fable): единственная точка нормализации геометрии на выходе CAD-операций —
        # кривые рёбер выравниваются под I8 (v_start→v_end по росту параметра), чтобы
        # направление обхода читалось из флага, а не угадывалось потребителями.
        if value is not None:
            try:
                brep_align_geometry(value)
            except ValueError as ex:
                raise MalformedError("CadBody: %s" % ex)
        self._brep = value

    def is_empty(self):
        return not any(True for _ in self.brep.faces())

    # ── разрешение имён построений ───────────────────────────────────────────
    def resolve_plane(self, ref):
        if ref is None:
            ref = "XY"
        if not isinstance(ref, str):
            return ref
        pl = self.planes.get(ref)
        if pl is None:
            raise UnsupportedError(
                "плоскость %r не найдена" % ref, code="SELECTOR_EMPTY",
                hint="имеющиеся плоскости: %s" % ", ".join(sorted(self.planes)))
        return pl

    def resolve_edge(self, sel):
        """Ребро по селектору-запросу (§6), объекту ребра или индексу."""
        if hasattr(sel, "one"):
            return sel.one(self)
        if hasattr(sel, "curve"):
            return sel
        es = list(self.brep.all_edges())
        if isinstance(sel, int):
            if 0 <= sel < len(es):
                return es[sel]
            raise UnsupportedError(
                "ребра #%d нет (всего %d)" % (sel, len(es)),
                code="SELECTOR_EMPTY", hint="индекс от 0 до %d" % max(len(es) - 1, 0))
        raise UnsupportedError(
            "селектор ребра %r не поддержан" % (sel,), code="SELECTOR_EMPTY",
            hint="передайте edges(...) из cad.select, объект ребра или индекс")

    def resolve_axis(self, ref):
        if not isinstance(ref, str):
            return ref
        ax = self.axes.get(ref)
        if ax is None:
            raise UnsupportedError(
                "ось %r не найдена" % ref, code="SELECTOR_EMPTY",
                hint="имеющиеся оси: %s" % (", ".join(sorted(self.axes)) or "нет"))
        return ax

    def resolve_face(self, sel):
        """Грань по СЕЛЕКТОРУ-ЗАПРОСУ (§6), объекту грани или индексу.

        Запрос выполняется здесь, при apply, — поэтому стек перестраивается: после изменения
        параметра ниже операция находит грань ЗАНОВО, а не по мёртвой ссылке.
        """
        if hasattr(sel, "one"):                      # селектор-запрос cad.select.faces(...)
            return sel.one(self)
        if hasattr(sel, "surface"):
            return sel
        faces = [f for f in self.brep.faces() if f.surface is not None]
        if isinstance(sel, int):
            if 0 <= sel < len(faces):
                return faces[sel]
            raise UnsupportedError(
                "грань #%d не найдена (всего граней: %d)" % (sel, len(faces)),
                code="SELECTOR_EMPTY", hint="индекс от 0 до %d" % max(len(faces) - 1, 0))
        raise UnsupportedError(
            "селектор грани %r не поддержан" % (sel,), code="SELECTOR_EMPTY",
            hint="передайте индекс грани или объект грани; "
                 "селекторы-запросы появятся в cad.select")

    def face_identities(self):
        """Идентичность граней этого тела — см. `brep_face_identities` (теги — из тела)."""
        return brep_face_identities(self._brep, self.tags)

    def __repr__(self):
        return ("CadBody(граней=%d, точек=%d, осей=%d, плоскостей=%d, эскизов=%d)"
                % (sum(1 for _ in self.brep.faces()), len(self.points), len(self.axes),
                   len(self.planes), len(self.sketches)))


def brep_face_identities(brep, tags=None):
    """
    Идентичность каждой грани тела (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §14.1) — ОДИН источник и для
    меша (свойства граней), и для текста CAD-операций (`face_manifest`):
    `{id(грань): {"name", "debug_id", "tags", "surface", "stable", "collision"}}`.

    Имя — отсортированные теги происхождения через «|». Грань без тегов получает имя по виду
    поверхности и порядковому номеру — оно стабильно, пока стабилен порядок граней, и помечено
    `stable=False`. Совпадающие имена различаются суффиксом «#k» (в порядке граней).
    Совпадение ХЕШЕЙ разных имён не склеивается: имя солится, `collision=True`.
    """
    tags = tags if tags is not None else {}
    faces = list(brep.faces())
    out = {}
    names = UniqueNames()
    seen_ids = {}
    for k, f in enumerate(faces):
        ftags = sorted(tags.get(id(f), ()))
        kind = getattr(f.surface, "kind", "surface") if f.surface is not None else "none"
        stable = bool(ftags)
        base = "|".join(ftags) if ftags else "%s#%d" % (kind, k)
        name, n = names.take(base)
        did = stable_id(name)
        collision = False
        salt = 0
        while did in seen_ids and seen_ids[did] != name:
            salt += 1
            collision = True
            did = stable_id("%s\x00%d" % (name, salt))
        seen_ids[did] = name
        out[id(f)] = {"name": name, "debug_id": did, "tags": ftags, "surface": kind,
                      "stable": stable and n == 0, "collision": collision}
    return out


def face_manifest(body, salt=0):
    """Манифест граней тела: `debug_id → {name, tags, surface, stable, collision, color,
    color_name}`. Его же id и имена несёт меш тела (таблица граней), цвет — та же палитра
    (`core.palette`), что у картинки разметки: текст агенту и картинка из одного источника."""
    out = {}
    for info in body.face_identities().values():
        d = dict(info)
        did = d.pop("debug_id")
        d["color"] = id_color(face_color_id(salt, did))       # соль узла сцены (ТЗ_ДИАГНОСТИКА Д4); 0 — вне сцены
        d["color_name"] = color_name(d["color"])
        out[did] = d
    return out
