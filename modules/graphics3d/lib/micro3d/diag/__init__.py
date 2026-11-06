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

from ..core.limits import armed
from ..brep.validate import brep_validate
from ..brep.query import _point_in_brep_solid, _face_representative_point
from ..core.constants import _PMC_IN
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
    было = _tess.STITCH_STATS.get("расщеплений", 0)
    ms = _brep_to_mesh(brep, ang_step)
    сшивок = _tess.STITCH_STATS.get("расщеплений", 0) - было
    idx, ps = ms.indices, ms.positions
    карта = {}
    c = Counter()
    V = 0.0
    S = 0.0
    вывернутых = 0

    def K(i):
        t = (int(round(ps[3 * i] * 1e6)), int(round(ps[3 * i + 1] * 1e6)),
             int(round(ps[3 * i + 2] * 1e6)))
        return карта.setdefault(t, len(карта))

    for t in range(ms.triangle_count):
        a, b, d = idx[3 * t], idx[3 * t + 1], idx[3 * t + 2]
        A = Vec3(ps[3 * a], ps[3 * a + 1], ps[3 * a + 2])
        B = Vec3(ps[3 * b], ps[3 * b + 1], ps[3 * b + 2])
        C = Vec3(ps[3 * d], ps[3 * d + 1], ps[3 * d + 2])
        cr = (B - A).cross(C - A)
        S += cr.length() / 2.0
        V += (A.x * (B.y * C.z - B.z * C.y) - A.y * (B.x * C.z - B.z * C.x)
              + A.z * (B.x * C.y - B.y * C.x)) / 6.0
        if cr.dot((A + B + C) * (1.0 / 3.0)) < 0:
            вывернутых += 1
        ka, kb, kd = K(a), K(b), K(d)
        for u, v in ((ka, kb), (kb, kd), (kd, ka)):
            c[(min(u, v), max(u, v))] += 1
    return {
        "треугольников": ms.triangle_count,
        "вершин": ms.vertex_count,
        "рёбер": len(c),
        "граничных": sum(1 for n in c.values() if n == 1),
        "герметичен": all(n != 1 for n in c.values()),
        "объём": abs(V),
        "площадь": S,
        "вывернутых": вывернутых,
        "сшивок": сшивок,
    }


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
        "V": V, "E": E, "F": F, "R": R, "оболочек": S, "хи": _хи,
        "хи_минус_R": V - E + F - R,
        "род": род,
        "граней": len(грани),
        "типы_граней": dict(типы),
        "замкнутых_рёбер": замкнутых,
        "швов": швов,
        "висячих_рёбер": висячих,
        "не_манифолд_рёбер": немани,
        "инварианты": list(ошибки),
        "меш": m,
        "расхождения": [],
    }
    if reference:
        if "объём" in reference and reference["объём"]:
            откл = abs(m["объём"] / reference["объём"] - 1.0)
            отчёт["объём_отклонение"] = откл
            if откл > reference.get("допуск", 0.025):
                отчёт["расхождения"].append(
                    "объём %.4f против %.4f (%.2f%%)"
                    % (m["объём"], reference["объём"], откл * 100))
        if "род" in reference and род is not None and abs(род - reference["род"]) > 1e-9:
            отчёт["расхождения"].append("род %s против %s" % (род, reference["род"]))
        if "граней" in reference and len(грани) != reference["граней"]:
            отчёт["расхождения"].append("граней %d против %d"
                                        % (len(грани), reference["граней"]))
    return отчёт


def report_text(отчёт, заголовок=""):
    """Текст паспорта — отдельно от сбора, чтобы гейты сравнивали ПОЛЯ, а не текст. Библиотека не
    печатает (письмо канона К6): строку выводит вызывающий."""
    out = []
    if заголовок:
        out.append("=== %s ===" % заголовок)
    out.append("  (V,E,F,R)=(%d,%d,%d,%d) оболочек=%s χ−R=%d род=%s"
          % (отчёт["V"], отчёт["E"], отчёт["F"], отчёт["R"], отчёт["оболочек"],
             отчёт["хи_минус_R"], отчёт["род"]))
    out.append("  граней %d: %s" % (отчёт["граней"], отчёт["типы_граней"]))
    out.append("  замкнутых рёбер %d, швов %d, висячих %d, не-манифолд %d"
          % (отчёт["замкнутых_рёбер"], отчёт["швов"], отчёт["висячих_рёбер"],
             отчёт["не_манифолд_рёбер"]))
    m = отчёт["меш"]
    out.append("  меш: %d треуг, граничных %d (%s), объём %.4f, площадь %.4f, вывернутых %d, сшивок %d"
          % (m["треугольников"], m["граничных"],
             "ГЕРМЕТИЧЕН" if m["герметичен"] else "ДЫРЯВЫЙ",
             m["объём"], m["площадь"], m["вывернутых"], m["сшивок"]))
    if отчёт["инварианты"]:
        for e in отчёт["инварианты"]:
            out.append("  ⚠ %s" % e)
    for r in отчёт["расхождения"]:
        out.append("  ⚠ РАСХОЖДЕНИЕ: %s" % r)
    if not отчёт["инварианты"] and not отчёт["расхождения"] and m["герметичен"]:
        out.append("  ✅ чисто")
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
    if отч["инварианты"]:
        беды.extend(отч["инварианты"])
    if not отч["меш"]["герметичен"]:
        беды.append("меш НЕ герметичен: %d граничных рёбер" % отч["меш"]["граничных"])
    if reference_volume:
        откл = abs(отч["меш"]["объём"] / reference_volume - 1.0)
        if откл > tol_vol:
            беды.append("объём %.4f против %.4f (%.2f%%)"
                        % (отч["меш"]["объём"], reference_volume, откл * 100))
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
                беды.append("CSG: %d промахов из %d" % (промахи, len(точки)))
    return беды

