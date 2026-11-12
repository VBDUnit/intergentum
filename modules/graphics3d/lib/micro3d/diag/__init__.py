# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""micro3d.diag — ПРИБОРЫ. Самый верхний слой: ему можно импортировать что угодно.

Зачем (Fable #18): за месяц пять правдоподобных гипотез о месте дефекта были опровергнуты
ЗАМЕРОМ, а не рассуждением. Но каждый замер писался заново одноразовым скриптом на 20 строк.
Правило «замер — в прибор» (регламент, п.7) требует, чтобы сработавший зонд переезжал сюда.

Приборы возвращают СТРУКТУРЫ, печать — отдельной функцией: гейты сравнивают поля, а не текст.
"""
import math
from collections import Counter

from ..core.limits import _builder_h, armed
from ..scene.proximity import digest as _digest
from ..brep.validate import brep_validate
from ..brep.query import _point_in_brep_solid, _face_representative_point, _face_normal_at
from ..core.constants import _PMC_IN, _PMC_OUT
from ..core.linalg import Vec3
from ..scene.modifiers import _brep_to_mesh
from ..brep import tess as _tess
from ..scene.lights import hash32


def _ключ(p, q=1e6):
    return (int(round(p.x * q)), int(round(p.y * q)), int(round(p.z * q)))


def mesh_stats(brep, ang_step=0.2):
    """Меш тела: герметичность, объём, площадь, вывернутые треугольники, сшивка.

    Герметичность считается ПО ПОЗИЦИЯМ, а не по индексам: вершины намеренно расщепляются по
    нормалям (иначе не будет гладкого затенения квадрик), и по индексам даже идеальный бокс
    выглядит дырявым — 24 граничных ребра из 30, а по позициям 0.
    """
    было = _tess.STITCH_STATS.get("splits", 0)
    ms = _brep_to_mesh(brep, ang_step)
    сшивок = _tess.STITCH_STATS.get("splits", 0) - было
    idx, ps = ms.indices, ms.positions
    # рёбра по позициям, объём, площадь — один обход на всю либу (`scene.proximity.digest`, DRY)
    dg = _digest(ps, idx, None, 0, _builder_h(None), per_face=False)
    вывернутых = 0
    for t in range(ms.triangle_count):
        a, b, d = idx[3 * t], idx[3 * t + 1], idx[3 * t + 2]
        A = Vec3(ps[3 * a], ps[3 * a + 1], ps[3 * a + 2])
        B = Vec3(ps[3 * b], ps[3 * b + 1], ps[3 * b + 2])
        C = Vec3(ps[3 * d], ps[3 * d + 1], ps[3 * d + 2])
        if (B - A).cross(C - A).dot((A + B + C) * (1.0 / 3.0)) < 0:
            вывернутых += 1
    return {
        "triangles": ms.triangle_count,
        "vertices": ms.vertex_count,
        "edges": dg.edges,
        "border_edges": dg.boundary,
        "t_junctions": dg.tjunctions,
        "watertight": dg.boundary == 0,
        "volume": abs(dg.volume),
        "area": dg.area,
        "inverted": вывернутых,
        "stitches": сшивок,
    }


def orientation_faults(brep, step=1e-4):
    """Грани, у которых сторона материала не та (АРХ_ВЫДАВЛИВАНИЕ_НА_ТЕЛЕ §3).

    Точка грани плюс малый шаг по НАРУЖНОЙ нормали (поверхность × `face.orientation`) обязана быть
    снаружи тела, минус шаг — внутри. Грань «внутрь» (IN/OUT), грань в толще материала (IN/IN) и
    грань в воздухе (OUT/OUT) — нарушения. `brep_validate` смотрит топологию, а не сторону
    материала; `mesh_stats["inverted"]` — нормаль к началу координат (годится для звёздных тел).
    Шаг — доля габарита тела. Возвращает список `(индекс грани, "снаружи/внутри")`; пусто — верно."""
    vs = [v.point for v in brep.all_vertices()]
    if not vs:
        return []
    span = max(max(abs(p.x) for p in vs), max(abs(p.y) for p in vs), max(abs(p.z) for p in vs), 1e-12)
    lo = [min(getattr(p, a) for p in vs) for a in "xyz"]
    hi = [max(getattr(p, a) for p in vs) for a in "xyz"]
    dl = step * max(max(h_ - l_ for h_, l_ in zip(hi, lo)), 1e-9 * span)
    name = {_PMC_IN: "IN", _PMC_OUT: "OUT"}
    out = []
    for i, f in enumerate(brep.faces()):
        if f.surface is None:
            continue
        X = _face_representative_point(f)
        if X is None:
            out.append((i, "no point"))
            continue
        n = _face_normal_at(f, X)
        o = _point_in_brep_solid(X + n * dl, brep)
        ii = _point_in_brep_solid(X - n * dl, brep)
        if not (o == _PMC_OUT and ii == _PMC_IN):
            out.append((i, "%s/%s" % (name.get(o, "ON"), name.get(ii, "ON"))))
    return out


def brep_report(brep, reference=None, ang_step=0.2):
    """ПАСПОРТ ТЕЛА одной командой: топология, инварианты, меш, объём против эталона.

    `reference` — словарь ожиданий: {"объём": …, "род": …, "граней": …}. Что задано, то и
    сравнивается; отклонения складываются в поле "расхождения".
    """
    грани = [f for f in brep.faces() if f.surface is not None]
    V, E, F, _хи = brep.euler()      # четвёртое — χ=V−E+F, НЕ число оболочек
    S = sum(len(sol.shells) for sol in brep.solids) or 1
    R = sum(len(f.loops) - 1 for f in brep.faces())
    типы = Counter(type(f.surface).__name__ for f in грани)
    замкнутых = sum(1 for e in brep.all_edges() if e.v_start is e.v_end)
    швов = sum(1 for e in brep.all_edges() if "seam" in getattr(e, "flags", ()))
    висячих = sum(1 for e in brep.all_edges() if len(e.coedges) == 1)
    немани = sum(1 for e in brep.all_edges() if len(e.coedges) > 2)
    ошибки = brep_validate(brep, check_euler=False)
    m = mesh_stats(brep, ang_step)
    # Эйлер–Пуанкаре: V − E + F − R = 2(S − H), откуда род (число сквозных дыр) H = S − χ/2.
    род = S - (V - E + F - R) / 2.0
    отчёт = {
        "V": V, "E": E, "F": F, "R": R, "shells": S, "chi": _хи,
        "chi_minus_R": V - E + F - R,
        "genus": род,
        "faces": len(грани),
        "face_types": dict(типы),
        "closed_edges": замкнутых,
        "seams": швов,
        "dangling_edges": висячих,
        "nonmanifold_edges": немани,
        "invariants": list(ошибки),
        "orientation": orientation_faults(brep),
        "mesh": m,
        "discrepancies": [],
    }
    if reference:
        if "volume" in reference and reference["volume"]:
            откл = abs(m["volume"] / reference["volume"] - 1.0)
            отчёт["volume_deviation"] = откл
            if откл > reference.get("tolerance", 0.025):
                отчёт["discrepancies"].append(
                    "volume %.4f vs %.4f (%.2f%%)"
                    % (m["volume"], reference["volume"], откл * 100))
        if "genus" in reference and род is not None and abs(род - reference["genus"]) > 1e-9:
            отчёт["discrepancies"].append("genus %s vs %s" % (род, reference["genus"]))
        if "faces" in reference and len(грани) != reference["faces"]:
            отчёт["discrepancies"].append("faces %d vs %d"
                                        % (len(грани), reference["faces"]))
    return отчёт


def report_text(отчёт, заголовок=""):
    """Текст паспорта — отдельно от сбора, чтобы гейты сравнивали ПОЛЯ, а не текст. Библиотека не
    печатает (письмо канона К6): строку выводит вызывающий."""
    out = []
    if заголовок:
        out.append("=== %s ===" % заголовок)
    out.append("  (V,E,F,R)=(%d,%d,%d,%d) shells=%s χ−R=%d genus=%s"
          % (отчёт["V"], отчёт["E"], отчёт["F"], отчёт["R"], отчёт["shells"],
             отчёт["chi_minus_R"], отчёт["genus"]))
    out.append("  faces %d: %s" % (отчёт["faces"], отчёт["face_types"]))
    out.append("  closed edges %d, seams %d, dangling %d, non-manifold %d"
          % (отчёт["closed_edges"], отчёт["seams"], отчёт["dangling_edges"],
             отчёт["nonmanifold_edges"]))
    m = отчёт["mesh"]
    out.append("  mesh: %d tris, border %d (%s), volume %.4f, area %.4f, inverted %d, stitches %d"
          % (m["triangles"], m["border_edges"],
             "WATERTIGHT" if m["watertight"] else "LEAKY",
             m["volume"], m["area"], m["inverted"], m["stitches"]))
    if отчёт["invariants"]:
        for e in отчёт["invariants"]:
            out.append("  ⚠ %s" % e)
    for r in отчёт["discrepancies"]:
        out.append("  ⚠ DISCREPANCY: %s" % r)
    for i, side in отчёт.get("orientation", ()):
        out.append("  ⚠ face %d: wrong material side (%s outside/inside)" % (i, side))
    if not отчёт["invariants"] and not отчёт["discrepancies"] and m["watertight"] and not отчёт.get("orientation"):
        out.append("  ✅ clean")
    return "\n".join(out)


class _Sampler:
    """Детерминированная выборка по зерну без модуля `random` (ТЗ_ЛИНТЕР п.3): k-е число — хеш
    `hash32(зерно, k)` в [0, 1)."""
    __slots__ = ("seed", "k")

    def __init__(self, seed):
        self.seed = int(seed) & 0xFFFFFFFF
        self.k = 0

    def uniform(self, a, b):
        self.k += 1
        return a + (b - a) * (hash32(self.seed, self.k) / 4294967296.0)


@armed(size_of=lambda brep, oracle=None, focus=None, n=2000, *a, **k:
       int(n) * (1 + len(focus or ())), bytes_per=64)
def assert_body(brep, oracle=None, focus=None, n=2000, seed=1, tol_vol=0.025,
                reference_volume=None, ang_step=0.2):
    """ПРОВЕРКА ТЕЛА одним вызовом: CSG-оракул + герметичность + объём + инварианты.

    `oracle(p) -> bool` — эталонная принадлежность точки телу.
    `focus` — список (центр, радиус) для СГУЩЕНИЯ выборки: равномерный сэмпл «топит» дефект
    размером с потай (замер: 4 промаха на 2500 точек по всей пластине против 0 из 3000
    прицельно). Регламент п.4 требует прицельного сэмпла у кривых и рёбер.

    Возвращает список нарушений (пустой = чисто).
    """
    беды = []
    отч = brep_report(brep, ang_step=ang_step)
    if отч["invariants"]:
        беды.extend(отч["invariants"])
    if not отч["mesh"]["watertight"]:
        беды.append("the mesh is NOT watertight: %d border edges" % отч["mesh"]["border_edges"])
    if reference_volume:
        откл = abs(отч["mesh"]["volume"] / reference_volume - 1.0)
        if откл > tol_vol:
            беды.append("volume %.4f vs %.4f (%.2f%%)"
                        % (отч["mesh"]["volume"], reference_volume, откл * 100))
    if oracle is not None:
        vs = [v.point for v in brep.all_vertices()]
        if vs:
            lo = Vec3(min(p.x for p in vs), min(p.y for p in vs), min(p.z for p in vs))
            hi = Vec3(max(p.x for p in vs), max(p.y for p in vs), max(p.z for p in vs))
            pad = max(hi.x - lo.x, hi.y - lo.y, hi.z - lo.z) * 0.15 + 1e-6
            rnd = _Sampler(seed)                   # свой детерминированный генератор (ТЗ_ЛИНТЕР п.3)
            промахи = 0
            точки = []
            for _ in range(n):
                точки.append(Vec3(rnd.uniform(lo.x - pad, hi.x + pad),
                                  rnd.uniform(lo.y - pad, hi.y + pad),
                                  rnd.uniform(lo.z - pad, hi.z + pad)))
            for (c, r) in (focus or ()):
                cc = c if hasattr(c, "x") else Vec3(*c)
                for _ in range(n // 2):
                    точки.append(Vec3(cc.x + rnd.uniform(-r, r),
                                      cc.y + rnd.uniform(-r, r),
                                      cc.z + rnd.uniform(-r, r)))
            for p in точки:
                if oracle(p) != (_point_in_brep_solid(p, brep, 1e-9) == _PMC_IN):
                    промахи += 1
            if промахи:
                беды.append("CSG: %d misses out of %d" % (промахи, len(точки)))
    return беды

