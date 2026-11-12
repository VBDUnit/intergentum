# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""mesh.polyops — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..core.errors import (MalformedError, UnsupportedError)
from ..core.limits import (_builder_h)
from ..core.linalg import (Vec3)
from .faceid import (ensure_face_ids)
from .geometry import (PolyMesh, _poly_face_normal)
from .corners import (transfer_corners, transfer_faces)
from .selection import (SEL_EDGES, SEL_FACES, SEL_VERTICES, Selection)


# ─────────────────────────────────────────────────────────────────────────────
# ОПЕРАЦИИ МОДЕЛИНГА (P4.3): контракт operation(h, pm, sel) → (new_pm, new_sel).
#
# Операция берёт PolyMesh + Selection, КОПИРУЕТ меш один раз (исходный не страдает),
# мутирует копию атомами (split_edge/add_face/...), возвращает НОВЫЙ меш и НОВОЕ
# выделение (на результате — индексы после мутации сдвигаются, старый Selection
# протухает, §смысл-2). Существо (h) принимается, НЕ создаётся (§8: единое на пачку;
# вложенный вызов подхватит существо сессии). mode="group"/"local" — где Max даёт выбор.
#
# Batch: операция принимает НАБОР элементов (Selection), не единицу. batch ≠
# последовательность (chamfer смежных рёбер, extrude группы граней) — операция сама
# решает согласованность через анализ Selection (методы анализа рождаются на P5/bevel).
# ─────────────────────────────────────────────────────────────────────────────

class PolyOperation:
    """
    База операции моделинга. Контракт: apply(h, pm, sel) → (new_pm, new_sel).
    Наследник реализует _run(h, pm, sel) → new_sel, мутируя pm (уже КОПИЮ) атомами.
    Базовый apply копирует исходный меш и оборачивает выделение на результат.
    """
    __slots__ = ()
    op_name = "poly_op"

    def apply(self, h, pm, sel):
        h.stress()
        if not isinstance(pm, PolyMesh):
            raise MalformedError("%s: needs a PolyMesh" % self.op_name)
        if not isinstance(sel, Selection):
            raise MalformedError("%s: needs a Selection" % self.op_name)
        if sel.poly is not pm:
            raise MalformedError("%s: the Selection addresses ANOTHER mesh" % self.op_name)
        new_pm = pm.copy(h)
        ensure_face_ids(new_pm)                 # точка рождения идентичности (АРХ §23.2)
        src_cols = new_pm.faces.keys()          # источник родословной — сам pm (без колонки
        #                                         id = номера граней, как у ensure_face_ids)
        # выделение переносим на копию (те же индексы, пока операция не сдвинула их)
        new_sel = Selection(new_pm, sel.kind, set(sel.indices))
        result_sel = self._run(h, new_pm, new_sel)
        # углы (АРХ §22.7а): пересобравшая грани операция их не несёт — общий перенос по
        # геометрии, а не код в каждой операции (нетронутые грани — бит-в-бит)
        if pm.corners.keys() - new_pm.corners.keys():
            transfer_corners(h, [pm], new_pm)
        # грани (АРХ §23.2): тот же признак «колонки потеряны» → родословная по геометрии
        if src_cols - new_pm.faces.keys():
            transfer_faces(h, [pm], new_pm)
        new_pm.validate(h)                      # инварианты целы после мутаций (§3)
        return new_pm, (result_sel if result_sel is not None else new_sel)

    def _run(self, h, pm, sel):
        raise UnsupportedError("%s does not implement _run()" % self.op_name)


class MoveVertices(PolyOperation):
    """
    Сдвинуть выделенные вершины на вектор offset. НЕ трогает топологию — только
    позиции. Проверочная операция контракта (P4.3): new_sel == sel (те же вершины,
    индексы не сдвигаются, т.к. массивы half-edge не менялись).
    """
    __slots__ = ("offset",)
    op_name = "move_vertices"

    def __init__(self, offset):
        self.offset = Vec3(*offset)

    def _run(self, h, pm, sel):
        if sel.kind != SEL_VERTICES:
            raise MalformedError("move_vertices: needs a vertex selection")
        h.stress()
        h.stress_amount(len(sel) / 256.0)
        p = pm.positions
        dx, dy, dz = self.offset.x, self.offset.y, self.offset.z
        for v in sel:
            p[v*3] += dx; p[v*3+1] += dy; p[v*3+2] += dz
        pm._tri_cache = None; pm._norm_cache = None; pm._render_cache = None                    # позиции изменились → кэш триангуляции сброшен
        return sel                              # топология цела → выделение то же


def move_vertices(h, pm, sel, offset):
    """Удобная функция: сдвинуть выделенные вершины. → (new_pm, new_sel)."""
    return MoveVertices(offset).apply(h, pm, sel)


def _edge_offset_line(V, W, n, amount):
    """
    Offset-линия ребра V→W, сдвинутая на `amount` ПЕРПЕНДИКУЛЯРНО внутрь грани с
    нормалью n (BEVEL_RESEARCH §1.2). Возвращает (Q, dir): точку на линии и её
    направление (= направление ребра). Линия параллельна ребру, вдвинута в грань.
      dir = normalize(W - V);  p = normalize(n × dir);  Q = V + amount·p.
    Знак p («внутрь» грани) фиксируется тем, что n — нормаль ИМЕННО этой грани и
    обход ребра совпадает с CCW-периметром грани (тогда n×dir смотрит внутрь).
    """
    d = (W - V)
    Ld = d.length()
    if Ld < 1e-15:
        return V, Vec3(1.0, 0.0, 0.0)
    dr = d * (1.0 / Ld)
    p = n.cross(dr)                             # n×dir смотрит ВНУТРЬ грани (CCW-периметр)
    Lp = p.length()
    if Lp < 1e-15:
        return V, dr
    p = p * (1.0 / Lp)
    Q = V + p * amount
    return Q, dr


def _line_line_meet(P0, d0, P1, d1):
    """
    Точка «встречи» двух прямых (P0,d0) и (P1,d1) в 3D (BEVEL_RESEARCH §1.3):
      - пересекаются → точка пересечения;
      - скрещиваются (некомпланарны) → СЕРЕДИНА общего перпендикуляра (ближайшие точки);
      - параллельны → середина P0,P1 (вырождение).
    Классика (Sunday/Rudakova): ближайшие точки скрещивающихся прямых лежат на общем
    перпендикуляре. Решаем 2×2 систему на параметры s,t.
    """
    a = d0.dot(d0); b = d0.dot(d1); c = d1.dot(d1)
    w0 = P0 - P1
    d = d0.dot(w0); e = d1.dot(w0)
    denom = a * c - b * b
    if abs(denom) < 1e-12:                       # параллельны/вырождены
        return (P0 + P1) * 0.5
    s = (b * e - c * d) / denom                  # параметр вдоль d0
    t = (a * e - b * d) / denom                  # параметр вдоль d1
    C0 = P0 + d0 * s                             # ближайшая точка на прямой 0
    C1 = P1 + d1 * t                             # ближайшая точка на прямой 1
    return (C0 + C1) * 0.5                        # середина общего перпендикуляра


# порог синуса угла между offset-линиями, ниже которого система пересечения
# численно вырождается (почти-коллинеарные рёбра). double прощает вплоть до долей
# градуса; 1e-9 с запасом. Ниже — усредняем перпендикуляры (см. _bevel_corner_vertex).
_BEVEL_COLLINEAR_SIN = 1e-9


# кламп по d (острый шип): f-вершина стыка не улетает дальше этого множителя·amount от
# вершины. d = amount/sin(θ/2): θ=29°→d≈4·amount. Острее — прижимаем (Fable п.4).
_BEVEL_D_CAP = 4.0


def _poly_edge_dihedral(pm, he, _ncache=None):
    """
    Двугранный угол РЕБРА (в градусах): насколько две грани ребра отклонены от
    копланарности. Копланарные грани → 0°, прямой угол (ребро куба) → 90°.
    Граничное ребро (twin=-1) → возвращает 180.0 (открытый край — всегда «складка»).
    _ncache — опциональный dict {face: normal} чтобы не пересчитывать нормали.
    """
    tw = pm.he_twin[he]
    if tw == -1:
        return 180.0                              # граница: острее любого порога
    f0 = pm.he_face[he]; f1 = pm.he_face[tw]
    if _ncache is not None:
        n0 = _ncache.get(f0)
        if n0 is None:
            n0 = _poly_face_normal(pm, f0); _ncache[f0] = n0
        n1 = _ncache.get(f1)
        if n1 is None:
            n1 = _poly_face_normal(pm, f1); _ncache[f1] = n1
    else:
        n0 = _poly_face_normal(pm, f0); n1 = _poly_face_normal(pm, f1)
    d = n0.x*n1.x + n0.y*n1.y + n0.z*n1.z
    if d > 1.0:
        d = 1.0
    elif d < -1.0:
        d = -1.0
    return math.degrees(math.acos(d))             # угол между нормалями = угол складки


def select_edges_by_angle(pm, min_deg=30.0, h=None):
    """
    Выделить рёбра, где двугранный угол >= порога (авто-выделение для BevelModifier).
    Копланарные грани (угол < порога) пропускаются, острые кромки — выделяются.
    Граничные рёбра (открытый край) считаются складкой (180°). Возвращает Selection рёбер
    (по одному представителю-half-edge на ребро, как ждёт BevelEdges).
    """
    if not isinstance(pm, PolyMesh):
        raise MalformedError("select_edges_by_angle: needs a PolyMesh")
    hh = _builder_h(h)
    hh.stress()
    ncache = {}
    seen = set()
    reps = []
    hv = pm.he_vertex; hn = pm.he_next
    for he in range(len(hv)):
        a = hv[he]; b = hv[hn[he]]
        key = (a, b) if a < b else (b, a)
        if key in seen:
            continue
        seen.add(key)
        if _poly_edge_dihedral(pm, he, ncache) >= min_deg:
            reps.append(he)
    hh.bits_cost(len(reps), 30)
    return Selection(pm, SEL_EDGES, set(reps))


def _bevel_edge_fvertex(A, B, P, n, amount):
    """
    f-вершина фаски ОДНОГО ребра на грани при вершине A (BEVEL_RESEARCH §1.2-1.3).
    A — конец ВЫДЕЛЕННОГО ребра A→B; ребро A→B сдвигается offset-линией внутрь грани
    (нормаль n); соседнее НЕВЫДЕЛЕННОЕ ребро A→P НЕ двигается. f-вершина = пересечение
    offset-линии выделенного ребра с ЛИНИЕЙ невыделенного ребра A-P.

    На прямом угле (куб) даёт A + amount·dir(A→P) — совпадает со старой моделью «вдоль
    ребра». На непрямом — честную точку (старая модель там врала).
    N.B.: направление A→B берётся по обходу ГРАНИ (инвариант знака), нормаль — этой грани.
    """
    Q, dab = _edge_offset_line(A, B, n, amount)   # offset выделенного ребра внутрь грани
    dap = (P - A)
    L = dap.length()
    if L < 1e-15:
        return A
    dap = dap * (1.0 / L)
    return _line_line_meet(Q, dab, A, dap)


def _bevel_corner_vertex(U, V, W, n, amount):
    """
    f-вершина фаски в углу грани при вершине V, где грань обходится ...U → V → W...
    (U — предыдущая вершина, W — следующая, n — нормаль грани). f-вершина = пересечение
    offset-линий ДВУХ рёбер угла (входящего U→V и исходящего V→W), сдвинутых внутрь
    грани на amount (BEVEL_RESEARCH §1.3).

    ВАЖНО (инвариант знака, п.2 вычитки): направления берутся строго по ОБХОДУ петли
    грани — входящее ребро идёт U→V, исходящее V→W. Тогда n×dir детерминированно
    смотрит внутрь грани для обоих, и биссектриса — внутренняя.

    Точка на биссектрисе внутреннего угла θ на расстоянии d = amount/sin(θ/2) от V.
    θ→180° (проходная вершина): система вырождается ЧИСЛЕННО, d→amount доброкачественно
    → возвращаем V + amount·p_avg (усреднение перпендикуляров, непрерывно склеивается).
    θ→0° (острый шип): d велико, но КОРРЕКТНО (не вырождение) — режется КЛАМПом по d ниже
    (Fable п.4): d = amount/sin(θ/2) улетает при остром угле, кламп по длине ребра (K5)
    это НЕ ловит (клампит amount, не d). Прижимаем f-вершину к пределу _BEVEL_D_CAP·amount.
    """
    # offset-линия входящего ребра U→V и исходящего V→W (обе внутрь грани по n×dir)
    Qa, da = _edge_offset_line(U, V, n, amount)   # входящее: направление U→V
    Qb, db = _edge_offset_line(V, W, n, amount)   # исходящее: направление V→W
    sin_ang = da.cross(db).length()               # |sin| между направлениями линий
    if sin_ang < _BEVEL_COLLINEAR_SIN:
        pa = n.cross(da); pb = n.cross(db)
        pav = pa + pb
        L = pav.length()
        if L < 1e-15:
            pav = n.cross(da); L = pav.length()
            if L < 1e-15:
                return V
        pav = pav * (1.0 / L)
        return V + pav * amount
    pt = _line_line_meet(Qa, da, Qb, db)
    # кламп по d (острый шип): не давать f-вершине улетать дальше _BEVEL_D_CAP·amount
    off = pt - V
    d = off.length()
    cap = _BEVEL_D_CAP * amount
    if d > cap and d > 1e-15:
        pt = V + off * (cap / d)
    return pt


def _rebuild_poly_compact(h, positions_list, faces, face_smoothing, face_material,
                          channels=None):
    """
    Пересобрать PolyMesh из списков граней, ВЫКИНУВ неиспользуемые (orphan) вершины и
    реиндексировав. positions_list — плоский список float (может содержать orphan).
    faces — список списков индексов вершин. Возвращает новый PolyMesh (from_faces
    расщепит non-manifold). Служит операциям, перестраивающим топологию (bevel).
    """
    h.stress()
    used = set()
    for face in faces:
        for v in face:
            used.add(v)
    # компактификация: старый индекс → новый
    remap = {}
    new_pos = _array.array("f")
    for old in sorted(used):
        remap[old] = len(new_pos) // 3
        new_pos.append(positions_list[old*3])
        new_pos.append(positions_list[old*3+1])
        new_pos.append(positions_list[old*3+2])
    new_faces = [[remap[v] for v in face] for face in faces]
    sm = _array.array("I", face_smoothing)
    mt = _array.array("I", face_material)
    return PolyMesh.from_faces(h, new_pos, len(new_pos)//3, new_faces,
                               smoothing=sm, material_id=mt, channels=_remap_channels(h, channels, remap))


def _remap_channels(h, channels, remap):
    """Каналы вершин — по той же карте старый → новый номер, что позиции (письмо канона К7):
    у вершины, которой в канале нет (рождена операцией), — нули."""
    if not channels:
        return channels
    nv = len(remap)
    out = {}
    for name, (comp, arr) in channels.items():
        h.stress_amount(nv * comp / 1024.0)
        old_n = len(arr) // comp
        new = _array.array(arr.typecode, bytes(arr.itemsize * comp * nv))
        for old, nw in remap.items():
            if old < old_n:
                new[nw * comp:(nw + 1) * comp] = arr[old * comp:(old + 1) * comp]
        out[name] = (comp, new)
    return out


def _free_smoothing_bit(used_masks):
    """Наименьший бит группы сглаживания, не занятый ни одной из used_masks (для скоса —
    своя новая группа, как в Максе: верт=2,гориз=1 → скос=4)."""
    union = 0
    for mmask in used_masks:
        union |= mmask
    bit = 1
    while union & bit:
        bit <<= 1
    return bit


class BevelEdges(PolyOperation):
    """
    Снять фаску (chamfer) с выделенного НАБОРА рёбер через честную offset-геометрию.
    Полный batch (R5-K1..K6): произвольный набор рёбер — смежные (стыки) и несмежные —
    за один проход. Модель СЕКТОРНЫХ f-вершин (привязка к углу грани): оба ребра угла
    выделены → пересечение offset-линий; одно → offset ∩ линия невыделенного; ни одного
    → грань за вершиной берёт соседние секторные f-вершины. Стыки замыкаются крышками
    (открытые контуры → грань; для 2-3 рёбер треугольник). Дедуп f-вершин по позиции.

    Позиции f-вершин — пересечение offset-линий (сдвиг ВНУТРЬ грани перпендикулярно на
    amount) — BEVEL_RESEARCH §1.2-1.3. amount = ПЕРПЕНДИКУЛЯРНОЕ расстояние (blender
    «Offset»). КЛАМПЫ (K5): по длине ребра (от наезда) + по d=amount/sin(θ/2) (острый шип).

    Проверено эталонами 3ds Max БАЙТ-В-БАЙТ: 1 ребро → 7/10/15; 2 смежных → 8/11/17;
    все 12 рёбер куба → 24/48/26/44tris (6 граней+12 полос+8 крышек). Замкнут, manifold,
    без вырожденных граней, Эйлер=2. new_sel — грани-скосы (полосы+крышки).
    """
    __slots__ = ("amount",)
    op_name = "bevel_edges"

    def __init__(self, amount=0.1):
        self.amount = float(amount)

    def _run(self, h, pm, sel):
        if sel.kind != SEL_EDGES:
            raise MalformedError("bevel_edges: needs an edge selection")
        h.stress()
        # канонизируем рёбра (пара близнецов → один представитель)
        edge_keys = set()
        reps = []
        for he in sel.indices:
            k = sel._edge_key(he)
            if k not in edge_keys:
                edge_keys.add(k); reps.append(he)
        h.stress_amount(len(reps) / 64.0)
        E = set(sel._edge_key(he) for he in sel.indices)
        return self._bevel_ring(h, pm, E)

    def _bevel_ring(self, h, pm, E):
        """
        Обобщённый bevel набора рёбер через модель СЕКТОРНЫХ f-вершин (R5-K3).

        f-вершина привязана к УГЛУ грани (полуребру he): угол при V=hv[he] между ребром
        prev(he) [входит] и he [выходит]. По выделенности этих двух рёбер:
          оба выделены → пересечение двух offset-линий (стык);
          одно выделено → offset выделенного ∩ линия невыделенного (K2);
          ни одно → сектор без f-вершины.
        Грань берёт секторную f-вершину своего угла; грань «за вершиной» (угол без
        выделенных, но V затронута) — f-вершины соседних непустых углов. Полоса ребра и
        крышка стыка (K4) берут ТЕ ЖЕ секторные f-вершины → рассогласования нет.

        k=1 (одно ребро) — частный случай (кольцо из 2, крышки нет).
        """
        hv = pm.he_vertex; hn = pm.he_next; ht = pm.he_twin; hf = pm.he_face
        ne = len(hv)
        p = pm.positions

        def key(e):
            a, b = hv[e], hv[hn[e]]
            return (a, b) if a < b else (b, a)

        def prev_of(e):
            x = e
            while hn[x] != e:
                x = hn[x]
            return x

        # все выделенные рёбра должны быть замкнутыми (twin != -1)
        for e in range(ne):
            if key(e) in E and ht[e] == -1:
                raise UnsupportedError("bevel_edges: an open border is not supported yet")

        # deg_sel[V] — сколько выделенных рёбер инцидентно вершине V
        deg_sel = {}
        for (a, b) in E:
            deg_sel[a] = deg_sel.get(a, 0) + 1
            deg_sel[b] = deg_sel.get(b, 0) + 1

        def vec(i): return Vec3(p[i*3], p[i*3+1], p[i*3+2])

        # ── K5 КЛАМП по длине рёбер (Fable п.4/п.5) ──────────────────────────────
        # Большой amount на коротком ребре / у острого угла → фаски наезжают, f-вершины
        # улетают (d=amount/sin(θ/2)), геометрия вырождается. Ограничиваем ЭФФЕКТИВНЫЙ
        # amount долей минимальной длины рёбер, инцидентных затронутым вершинам.
        # СОГЛАСОВАН ГЛОБАЛЬНО (одинаков для всего набора) — иначе offset-линии одного
        # ребра в разных гранях разъедутся и полоса не сойдётся. Консервативно: не более
        # ~0.5 самого короткого инцидентного ребра (запас от наезда двух фасок навстречу).
        min_edge_len = None
        for e in range(ne):
            V = hv[e]
            if deg_sel.get(V, 0) == 0:
                continue
            L = (vec(hv[hn[e]]) - vec(V)).length()
            if L > 1e-12 and (min_edge_len is None or L < min_edge_len):
                min_edge_len = L
        eff_amount = self.amount
        if min_edge_len is not None:
            cap = 0.5 * min_edge_len            # половина кратчайшего инцидентного ребра
            if eff_amount > cap:
                eff_amount = cap
        amount = eff_amount                      # дальше по коду используем локальный amount

        # нормали граней (кэш)
        fn_cache = {}
        def face_n(f):
            if f not in fn_cache:
                fn_cache[f] = _poly_face_normal(pm, f)
            return fn_cache[f]

        plist = _array.array("f", p)
        # дедуп f-вершин В ПРЕДЕЛАХ одной вершины V: два сектора, упирающиеся в одно
        # невыделенное ребро, дают совпадающую точку → один индекс (иначе грань за
        # вершиной не схлопнется, будет дыра). Ключ: (V, округлённая позиция).
        fv_dedup = {}
        def add_point(pt, owner_V):
            key_pos = (owner_V, round(pt.x, 6), round(pt.y, 6), round(pt.z, 6))
            if key_pos in fv_dedup:
                return fv_dedup[key_pos]
            idx = len(plist) // 3
            plist.append(pt.x); plist.append(pt.y); plist.append(pt.z)
            fv_dedup[key_pos] = idx
            return idx

        # ЭТАП A: секторная f-вершина каждого угла (полуребра he).
        # corner_fv[he] = индекс новой вершины ИЛИ None (сектор без выделенных рёбер).
        corner_fv = {}
        for he in range(ne):
            V = hv[he]
            if deg_sel.get(V, 0) == 0:
                corner_fv[he] = None
                continue
            f = hf[he]
            n = face_n(f)
            he_in = prev_of(he)                 # входящее ребро угла (U→V)
            U = hv[he_in]                        # предыдущая вершина
            W = hv[hn[he]]                        # следующая вершина
            e_in = key(he_in); e_out = key(he)
            in_sel = e_in in E; out_sel = e_out in E
            Vv = vec(V)
            if in_sel and out_sel:
                # стык: пересечение двух offset-линий (входящее U→V, исходящее V→W)
                pt = _bevel_corner_vertex(vec(U), Vv, vec(W), n, amount)
            elif out_sel:
                # исходящее выделено: offset(V→W) ∩ линия невыделенного входящего (V→U)
                oQ, oD = _edge_offset_line(Vv, vec(W), n, amount)
                du = (vec(U) - Vv); L = du.length()
                pt = _line_line_meet(oQ, oD, Vv, du * (1.0/L)) if L > 1e-15 else Vv
            elif in_sel:
                # входящее выделено: offset(U→V) ∩ линия невыделенного исходящего (V→W)
                oQ, oD = _edge_offset_line(vec(U), Vv, n, amount)
                dw = (vec(W) - Vv); L = dw.length()
                pt = _line_line_meet(oQ, oD, Vv, dw * (1.0/L)) if L > 1e-15 else Vv
            else:
                corner_fv[he] = None            # сектор без выделенных рёбер
                continue
            corner_fv[he] = add_point(pt, V)

        # ЭТАП B: перестроить грани. Угол he грани заменяем на:
        #   - [corner_fv[he]] если сектор непустой;
        #   - [fv соседних непустых углов при V] если пусто, но V затронута;
        #   - [V] если V не затронута.
        faces = []; f_sm = []; f_mt = []
        for f in range(pm.face_count):
            start = pm.f_half[f]
            newface = []
            e = start
            while True:
                V = hv[e]
                if deg_sel.get(V, 0) == 0:
                    newface.append(V)
                elif corner_fv[e] is not None:
                    newface.append(corner_fv[e])
                else:
                    # грань за вершиной: вставить f-вершины соседних углов при V.
                    # веер вокруг V: следующий исходящий = hn[twin], предыдущий через twin.
                    # угол e соответствует сектору при V; соседние непустые секторы —
                    # по вееру в обе стороны. Берём: со стороны e_in и со стороны e_out.
                    left = self._nb_corner_fv(pm, e, V, corner_fv, +1)
                    right = self._nb_corner_fv(pm, e, V, corner_fv, -1)
                    if left is not None:
                        newface.append(left)
                    if right is not None and right != left:
                        newface.append(right)
                    if left is None and right is None:
                        newface.append(V)       # подстраховка (не должно случаться)
                e = hn[e]
                if e == start:
                    break
            faces.append(newface)
            f_sm.append(pm.f_smoothing[f]); f_mt.append(pm.f_material[f])

        # ЭТАП C: полоса на каждое выделенное ребро (плечи = секторные fv по обе стороны).
        strip_group = _free_smoothing_bit(pm.f_smoothing)
        added = []
        edge_he = {}
        for e in range(ne):
            edge_he.setdefault(key(e), e)
        for k in E:
            he = edge_he[k]; tw = ht[he]
            # у конца A=hv[he]: секторы через это ребро = угол he (сектор hf[he]) и
            #   угол «с другой стороны» = tw (сектор hf[tw]). Плечи полосы = corner_fv.
            A = hv[he]; B = hv[hn[he]]
            # угол при A в грани F1 = he; при A в грани F2 = hn[tw] (исходит из A в F2)
            a_f1 = corner_fv[he]
            a_f2 = corner_fv[hn[tw]]
            # угол при B в F1 = hn[he] (исходит из B); при B в F2 = tw
            b_f1 = corner_fv[hn[he]]
            b_f2 = corner_fv[tw]
            # полоса встречно смежным: [a_f1, a_f2, b_f2, b_f1]
            strip = [a_f1, a_f2, b_f2, b_f1]
            if None in strip:
                continue                        # защита (не должно быть при выделенном ребре)
            faces.append(strip); f_sm.append(strip_group); f_mt.append(0)
            added.append(len(faces) - 1)

        # ЭТАП D: закрыть открытые контуры крышками-гранями (стыки k≥3, где кольцо из
        # выделенных секторов не замкнулось гранью за вершиной). Открытое направленное
        # ребро (a→b) — то, у которого нет обратного (b→a) среди всех граней. Собираем
        # их в циклы и закрываем гранью (для k=3 → треугольник, как угол куба bevel).
        dir_edges = {}                          # (a,b) -> сколько раз встречается
        for face in faces:
            L = len(face)
            for i in range(L):
                a = face[i]; b = face[(i + 1) % L]
                dir_edges[(a, b)] = dir_edges.get((a, b), 0) + 1
        # открытое ребро a→b: есть (a,b), но нет (b,a)
        open_next = {}
        for (a, b), c in dir_edges.items():
            if (b, a) not in dir_edges:
                open_next[a] = b                # для крышки нужен обратный обход
        # собрать циклы из открытых рёбер (крышка мотается ВСТРЕЧНО → по b→a)
        visited = set()
        for start in list(open_next.keys()):
            if start in visited:
                continue
            cycle = []
            cur = start
            ok = True
            for _ in range(len(open_next) + 1):
                if cur in visited:
                    break
                visited.add(cur); cycle.append(cur)
                nxt = open_next.get(cur)
                if nxt is None:
                    ok = False; break
                cur = nxt
                if cur == start:
                    break
            if ok and len(cycle) >= 3:
                # крышка: контур open_next идёт a→b→c→a; грань встречно = развернуть
                faces.append(list(reversed(cycle)))
                f_sm.append(strip_group); f_mt.append(0)
                added.append(len(faces) - 1)

        new_pm = _rebuild_poly_compact(h, plist, faces, f_sm, f_mt,
                                       channels=dict(pm.channels))
        _pm_adopt(pm, new_pm)
        nf = pm.face_count
        return Selection(pm, SEL_FACES, set(range(nf - len(added), nf)))

    def _nb_corner_fv(self, pm, he, V, corner_fv, direction):
        """
        Найти секторную f-вершину соседнего НЕПУСТОГО угла при вершине V, идя по вееру
        от угла he. direction +1 — в сторону e_in (входящего), -1 — e_out (исходящего).
        Возвращает индекс f-вершины или None.
        """
        hn = pm.he_next; ht = pm.he_twin
        def prev_of(e):
            x = e
            while hn[x] != e:
                x = hn[x]
            return x
        # соседний угол при V по вееру. Веер вокруг V: угол he → через twin входящего
        # ребра к следующей грани. Идём максимум по числу рёбер вершины.
        cur = he
        for _ in range(64):
            if direction > 0:
                # к углу через входящее ребро: twin(prev(cur)) даёт угол в соседней грани
                t = ht[prev_of(cur)]
                if t == -1:
                    return None
                cur = t
            else:
                t = ht[cur]
                if t == -1:
                    return None
                cur = hn[t]
            if pm.he_vertex[cur] != V:
                # ушли не туда (не должно, но защита)
                return None
            if corner_fv.get(cur) is not None:
                return corner_fv[cur]
            if cur == he:
                return None
        return None


def _bevel_replace_corner(vs, V, V_f1, V_f2, F1, dir_face):
    """
    В списке вершин грани заменить вершину V на пару (V_f1,V_f2) в правильном порядке.
    Порядок определяется тем, какое из смежных рёбер грани граничит с F1 (та сторона →
    V_f1). Если грань не содержит V — вернуть как есть.
    """
    if V not in vs:
        return vs
    i = vs.index(V)
    n = len(vs)
    X = vs[(i-1) % n]                           # предыдущая вершина
    Y = vs[(i+1) % n]                           # следующая
    # ребро (X,V): соседняя грань. Если F1 → сторона F1 ближе к X → V_f1 первым.
    side_x_is_f1 = dir_face.get((V, X)) == F1 or dir_face.get((X, V)) == F1
    if side_x_is_f1:
        pair = [V_f1, V_f2]
    else:
        pair = [V_f2, V_f1]
    return vs[:i] + pair + vs[i+1:]


def _pm_adopt(dst, src):
    """Скопировать все буферы src в dst (на месте) — чтобы sel.poly указывал на
    обновлённую топологию после пересборки. Используется операциями."""
    dst.positions = src.positions
    dst.vertex_count = src.vertex_count
    dst.channels = src.channels
    dst.v_half = src.v_half
    dst.f_half = src.f_half
    dst.f_smoothing = src.f_smoothing
    dst.f_material = src.f_material
    dst.he_vertex = src.he_vertex
    dst.he_face = src.he_face
    dst.he_next = src.he_next
    dst.he_twin = src.he_twin
    dst.face_count = src.face_count
    dst._corners = src._corners
    dst._face_cols = src._face_cols        # пересобранные грани: колонки источника потеряны —
    #                                        apply перенесёт их родословной (АРХ §23.2)
    dst._tri_cache = None; dst._norm_cache = None; dst._render_cache = None


def bevel_edges(h, pm, sel, amount=0.1):
    """Удобная функция: снять фаску с выделенных рёбер. → (new_pm, new_sel)."""
    return BevelEdges(amount).apply(h, pm, sel)


class InsetFaces(PolyOperation):
    """
    Вставить уменьшенную копию грани внутрь (3ds Max Inset / Blender I). Для каждой
    ВЫДЕЛЕННОЙ грани: создаётся внутренняя грань (вершины сдвинуты к центроиду на долю
    amount) + кольцо четырёхугольников-перемычек по периметру между старым краем и новым.
    Невыделенные грани не трогаются; их вершины остаются на месте (перемычка использует
    старые вершины по краю и новые внутри). new_sel — внутренние грани (для цепочки
    inset→extrude, как в Максе).

    amount ∈ (0, 1) — доля пути к центроиду (0 = без изменений, 1 = схлопнуть в точку).
    Центроид-inset: всегда валиден (в т.ч. на невыпуклых гранях), не наезжает.
    """
    __slots__ = ("amount",)
    op_name = "inset_faces"

    def __init__(self, amount=0.1):
        self.amount = float(amount)

    def _run(self, h, pm, sel):
        if sel.kind != SEL_FACES:
            raise MalformedError("inset_faces: needs a face selection")
        h.stress()
        inset_faces = set(sel.indices)
        h.stress_amount(len(inset_faces) / 32.0)
        t = self.amount
        pos = pm.positions
        # плоский список позиций (старые + новые внутренние вершины)
        plist = list(pos)
        faces = []; f_sm = []; f_mt = []
        new_sel_faces = []
        fcount_new = 0
        for f in range(pm.face_count):
            vs = pm.face_vertices(f)
            if f not in inset_faces:
                faces.append(list(vs)); f_sm.append(pm.f_smoothing[f])
                f_mt.append(pm.f_material[f]); fcount_new += 1
                continue
            n = len(vs)
            # центроид грани
            cx = sum(pos[v*3] for v in vs) / n
            cy = sum(pos[v*3+1] for v in vs) / n
            cz = sum(pos[v*3+2] for v in vs) / n
            # новые внутренние вершины (сдвиг к центроиду на долю t)
            inner = []
            for v in vs:
                nx = pos[v*3] + (cx - pos[v*3]) * t
                ny = pos[v*3+1] + (cy - pos[v*3+1]) * t
                nz = pos[v*3+2] + (cz - pos[v*3+2]) * t
                inner.append(len(plist) // 3)
                plist.append(nx); plist.append(ny); plist.append(nz)
            mat = pm.f_material[f]
            # внутренняя грань: сохраняет группу исходной (копланарна ей — продолжение
            # поверхности). Перемычки — ГРАНЁНЫЕ (0): рёбра inset острые (как в Max/Blender).
            faces.append(list(inner)); f_sm.append(pm.f_smoothing[f]); f_mt.append(mat)
            new_sel_faces.append(fcount_new); fcount_new += 1
            # перемычки по периметру: quad [vs[i], vs[i+1], inner[i+1], inner[i]]
            for i in range(n):
                j = (i + 1) % n
                faces.append([vs[i], vs[j], inner[j], inner[i]])
                f_sm.append(0); f_mt.append(mat); fcount_new += 1
        new_pm = _rebuild_poly_compact(h, plist, faces, f_sm, f_mt, dict(pm.channels))
        _pm_adopt(pm, new_pm)
        return Selection(pm, SEL_FACES, set(new_sel_faces))


def inset_faces(h, pm, sel, amount=0.1):
    """Удобная функция: вставить грани внутрь. → (new_pm, new_sel)."""
    return InsetFaces(amount).apply(h, pm, sel)


class ExtrudeFaces(PolyOperation):
    """
    Выдавить грань наружу по нормали (3ds Max Extrude / Blender E). Для каждой ВЫДЕЛЕННОЙ
    грани: её вершины дублируются и поднимаются по нормали грани на amount → верхняя грань
    (та же ориентация) + кольцо боковых четырёхугольников по периметру. Исходная грань
    исчезает (её замещают боковины + поднятый верх). new_sel — поднятые верхние грани
    (для цепочки extrude→extrude / inset→extrude).

    amount — расстояние вдоль нормали грани (может быть отрицательным — вдавить внутрь).
    """
    __slots__ = ("amount",)
    op_name = "extrude_faces"

    def __init__(self, amount=0.1):
        self.amount = float(amount)

    def _run(self, h, pm, sel):
        if sel.kind != SEL_FACES:
            raise MalformedError("extrude_faces: needs a face selection")
        h.stress()
        ext_faces = set(sel.indices)
        h.stress_amount(len(ext_faces) / 32.0)
        d = self.amount
        pos = pm.positions
        plist = list(pos)
        faces = []; f_sm = []; f_mt = []
        new_sel_faces = []
        fcount_new = 0
        for f in range(pm.face_count):
            vs = pm.face_vertices(f)
            if f not in ext_faces:
                faces.append(list(vs)); f_sm.append(pm.f_smoothing[f])
                f_mt.append(pm.f_material[f]); fcount_new += 1
                continue
            n = len(vs)
            nrm = _poly_face_normal(pm, f)             # направление выдавливания
            # поднятые вершины (старые + нормаль·amount)
            top = []
            for v in vs:
                top.append(len(plist) // 3)
                plist.append(pos[v*3] + nrm.x * d)
                plist.append(pos[v*3+1] + nrm.y * d)
                plist.append(pos[v*3+2] + nrm.z * d)
            mat = pm.f_material[f]
            # верхняя грань: сохраняет группу исходной (параллельна ей). Боковины —
            # ГРАНЁНЫЕ (0): рёбра выступа острые (как в Max/Blender extrude).
            faces.append(list(top)); f_sm.append(pm.f_smoothing[f]); f_mt.append(mat)
            new_sel_faces.append(fcount_new); fcount_new += 1
            # боковины по периметру: quad [vs[i], vs[i+1], top[i+1], top[i]]
            for i in range(n):
                j = (i + 1) % n
                faces.append([vs[i], vs[j], top[j], top[i]])
                f_sm.append(0); f_mt.append(mat); fcount_new += 1
        new_pm = _rebuild_poly_compact(h, plist, faces, f_sm, f_mt, dict(pm.channels))
        _pm_adopt(pm, new_pm)
        return Selection(pm, SEL_FACES, set(new_sel_faces))


def extrude_faces(h, pm, sel, amount=0.1):
    """Удобная функция: выдавить грани по нормали. → (new_pm, new_sel)."""
    return ExtrudeFaces(amount).apply(h, pm, sel)


class BridgeFaces(PolyOperation):
    """
    Соединить ДВЕ выделенные грани перемычкой (3ds Max Bridge / Blender Bridge Edge Loops):
    обе грани удаляются, между их периметрами натягивается кольцо четырёхугольников.
    Мост двух противоположных граней куба → сквозной туннель (труба).

    Требует РОВНО две выделенные грани с ОДИНАКОВЫМ числом вершин. Вершины сопоставляются
    так, чтобы перемычка не перекрутилась: периметр второй грани обходится встречно
    (грани смотрят наружу в разные стороны) и сдвигается на оптимальный шаг (минимум
    суммарной длины рёбер моста). new_sel — грани-перемычки.
    """
    __slots__ = ()
    op_name = "bridge_faces"

    def _run(self, h, pm, sel):
        if sel.kind != SEL_FACES:
            raise MalformedError("bridge_faces: needs a face selection")
        fsel = list(sel.indices)
        if len(fsel) != 2:
            raise MalformedError("bridge_faces: needs EXACTLY two faces")
        fa, fb = fsel[0], fsel[1]
        va = pm.face_vertices(fa)
        vb = pm.face_vertices(fb)
        if len(va) != len(vb):
            raise MalformedError("bridge_faces: faces with different vertex counts (%d≠%d)"
                                 % (len(va), len(vb)))
        h.stress()
        n = len(va)
        h.stress_amount(n / 32.0)
        pos = pm.positions

        def P(v):
            return (pos[v*3], pos[v*3+1], pos[v*3+2])

        # встречный обход второй грани (грани смотрят в разные стороны → разворот)
        vb_rev = list(reversed(vb))
        # оптимальный сдвиг: минимум суммы |a[i] - b_rev[(i+k)%n]|²
        best_k, best_cost = 0, None
        for k in range(n):
            cost = 0.0
            for i in range(n):
                ax, ay, az = P(va[i])
                bx, by, bz = P(vb_rev[(i + k) % n])
                cost += (ax-bx)**2 + (ay-by)**2 + (az-bz)**2
            if best_cost is None or cost < best_cost:
                best_cost = cost; best_k = k
        b_match = [vb_rev[(i + best_k) % n] for i in range(n)]

        # пересобрать: все грани КРОМЕ fa/fb, + кольцо перемычек
        faces = []; f_sm = []; f_mt = []
        new_sel_faces = []
        fcount_new = 0
        for f in range(pm.face_count):
            if f == fa or f == fb:
                continue
            faces.append(list(pm.face_vertices(f)))
            f_sm.append(pm.f_smoothing[f]); f_mt.append(pm.f_material[f]); fcount_new += 1
        mat = pm.f_material[fa]
        # перемычки ГРАНЁНЫЕ (0): рёбра моста острые (как в Max/Blender bridge)
        for i in range(n):
            j = (i + 1) % n
            faces.append([va[i], va[j], b_match[j], b_match[i]])
            f_sm.append(0); f_mt.append(mat)
            new_sel_faces.append(fcount_new); fcount_new += 1
        new_pm = _rebuild_poly_compact(h, list(pos), faces, f_sm, f_mt, dict(pm.channels))
        _pm_adopt(pm, new_pm)
        return Selection(pm, SEL_FACES, set(new_sel_faces))


def bridge_faces(h, pm, sel):
    """Удобная функция: соединить две грани перемычкой. → (new_pm, new_sel)."""
    return BridgeFaces().apply(h, pm, sel)
