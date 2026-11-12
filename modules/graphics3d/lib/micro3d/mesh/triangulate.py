# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""mesh.triangulate — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..core.errors import (MalformedError)
from ..core.limits import (_builder_h)
from ..core.rational import (_to_rat)


# ─────────────────────────────────────────────────────────────────────────────
# 10. ВСТРОЕННЫЕ ПРИМИТИВЫ (PLAN §2½) — параметрические генераторы → Mesh.
#     Число сегментов гейтится (§7: подготовка раскрывается в миллиард).
# ─────────────────────────────────────────────────────────────────────────────

# ─────────────────────────────────────────────────────────────────────────────
# БИБЛИОТЕКА ПОСТРОИТЕЛЕЙ (PRIMITIVES_micro3d.md).
# Общая для стандартных примитивов и будущего CAD. Низкоуровневые кирпичи:
#   signed_area / fit_plane   — знаковая площадь, подгонка плоскости (автовыбор нормалей)
#   ring_points               — кольцо/дуга точек (профили круглых тел, учёт сектора)
#   drop_degenerate           — постпроцесс: выкинуть вырожденные треугольники
#   ear_clip                    — триангуляция ПЛОСКОГО контура с дырками (ядро всех крышек)
#   loft_strip                — полоса между двумя контурами (extrude + revolve)
#   extrude / revolve / to_apex — три операции построения
#
# Режимы нормалей (идея Дмитрия): "A" / "B" / "auto" / "auto_flip".
# auto — по знаковой площади контура (шнуровка Гаусса), устойчивее «среднего угла».
#
# ═══ ВЕГЕТАТИВКА (канон §7, §9 п.10, §20) ═══════════════════════════════════
# Построители — ОТДЕЛЬНЫЙ слой обработки, и он ВООРУЖЁН САМ (§20 само-вооружённость):
# не полагается на то, что вызывающий уже испугался. Каждый публичный построитель —
# это ПРОЦЕСС (глагол: триангулировать, построить кольцо): без переданного существа
# он рождает своё (§8). Внутри операций (extrude/revolve) существо протягивается
# сквозь всё насквозь — «забыл протянуть» и есть та историческая дыра (§9 п.10).
#
# КАЛИБРОВКА ВЫВЕДЕНА ПО МЕТОДУ (§10), не скопирована:
#   ear_clip. Из жизни: крышка примитива — круг 8..64 точки; глиф буквы ~50..200;
#   контур CAD-детали — сотни; векторный логотип/карта ~5..10к вершин (§3 документов).
#   Тяжёлое-честное ≈ 3..10к. Работа реально O(n²) (ear clipping), а «слишком долго»
#   (§1, четвёртая беда) в питоне наступает около 3к вершин за ~10 с — значит зубы
#   обязаны расти квадратично, как сама работа. Точка ×10 ≈ 30к вершин.
#   Аванс `(n/6)^2` даёт: 100 → даром; 1000 → 0.06% запаса; 3к → 0.5%; 10к → 5.5%
#   (логотип проходит); 30к → половина запаса (больно); ~42к → смерть.
#   Дырки — мостик перебором O(дырка × контур), заряжается своим слагаемым.
#   Рекурсивный разрез — экспонента глубины (§15), кольцо дохнет само.
# ─────────────────────────────────────────────────────────────────────────────

NORMAL_MODES = ("A", "B", "auto", "auto_flip")


def _signed_area2d(pts):
    """Знаковая площадь плоского контура (шнуровка Гаусса). >0 — против часовой.
    Дёшево и линейно; заряд берёт вызывающий (это внутренний кирпич)."""
    n = len(pts)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x0, y0 = pts[i][0], pts[i][1]
        x1, y1 = pts[(i + 1) % n][0], pts[(i + 1) % n][1]
        s += x0 * y1 - x1 * y0
    return 0.5 * s


def _fit_plane(pts3d, tol=1e-6, h=None):
    """
    Подгонка плоскости под 3D-контур (метод Ньюэлла — устойчив к невыпуклым).
    Возвращает (origin, u_axis, v_axis, normal) либо None, если контур НЕ плоский.
    Плоскость нужна, чтобы триангулировать крышку (ear_clip работает в 2D).
    Вегетативка: пол-в-единицу + линейка по точкам (атом дёшев, §13/§23).
    """
    hh = _builder_h(h)
    hh.stress()   # тебя ПОПРОСИЛИ (§5 правило 1)
    n = len(pts3d)
    if n < 3:
        return None
    hh.bits_cost(n, 30)
    hh.stress()
    hh.stress_amount(n / 256.0)   # линейный обход, грубо
    # нормаль Ньюэлла: сумма векторных произведений рёбер
    nx = ny = nz = 0.0
    cx = cy = cz = 0.0
    for i in range(n):
        x0, y0, z0 = pts3d[i]
        x1, y1, z1 = pts3d[(i + 1) % n]
        nx += (y0 - y1) * (z0 + z1)
        ny += (z0 - z1) * (x0 + x1)
        nz += (x0 - x1) * (y0 + y1)
        cx += x0; cy += y0; cz += z0
    L = math.sqrt(nx * nx + ny * ny + nz * nz)
    if L < 1e-12:
        return None                                  # вырожденный контур
    nx /= L; ny /= L; nz /= L
    origin = (cx / n, cy / n, cz / n)
    # проверка плоскости: все точки близко к плоскости
    scale = 0.0
    for p in pts3d:
        d = abs((p[0]-origin[0])*nx + (p[1]-origin[1])*ny + (p[2]-origin[2])*nz)
        if d > scale: scale = d
    span = max(1e-9, max(max(abs(p[i]) for p in pts3d) for i in range(3)))
    if scale > tol * max(1.0, span):
        return None                                  # НЕ плоский (крышку не сделать)
    # базис в плоскости
    ax = (1.0, 0.0, 0.0) if abs(nx) < 0.9 else (0.0, 1.0, 0.0)
    ux = ay = az = 0.0
    ux = ax[1]*nz - ax[2]*ny; uy = ax[2]*nx - ax[0]*nz; uz = ax[0]*ny - ax[1]*nx
    UL = math.sqrt(ux*ux + uy*uy + uz*uz) or 1.0
    ux /= UL; uy /= UL; uz /= UL
    vx = ny*uz - nz*uy; vy = nz*ux - nx*uz; vz = nx*uy - ny*ux
    return (origin, (ux, uy, uz), (vx, vy, vz), (nx, ny, nz))


def _project_to_plane(pts3d, plane):
    """3D-точки плоского контура → 2D-координаты в базисе плоскости.
    Внутренний кирпич: заряд берёт вызывающий (уже заплатил за n в _fit_plane)."""
    origin, u, v, _n = plane
    out = []
    for p in pts3d:
        dx = p[0]-origin[0]; dy = p[1]-origin[1]; dz = p[2]-origin[2]
        out.append((dx*u[0] + dy*u[1] + dz*u[2], dx*v[0] + dy*v[1] + dz*v[2]))
    return out


def _polygon_is_convex_2d(pts):
    """Выпуклый ли простой 2D-полигон: все векторные произведения соседних рёбер
    одного знака. Вырожденные (коллинеарные) точки пропускаются. Для выпуклого веер
    триангуляции корректен; невыпуклый требует ear_clip."""
    n = len(pts)
    if n < 4:
        return True                                  # треугольник всегда выпуклый
    sign = 0
    for i in range(n):
        ax, ay = pts[i]
        bx, by = pts[(i + 1) % n]
        cx, cy = pts[(i + 2) % n]
        cross = (bx - ax) * (cy - by) - (by - ay) * (cx - bx)
        if abs(cross) < 1e-12:
            continue                                 # коллинеарные — пропускаем
        s = 1 if cross > 0 else -1
        if sign == 0:
            sign = s
        elif s != sign:
            return False
    return True


def _triangulate_face_indices(pts3d, h=None):
    """
    Триангуляция ОДНОЙ 3D-грани (список 3D-точек по кругу) → список локальных индексов
    (3 на треугольник, в терминах позиций pts3d). Выпуклая плоская → веер (быстро);
    невыпуклая → ear_clip через проекцию на плоскость (нормаль Ньюэлла, §3.1 research).
    Неплоская/вырожденная → веер (fallback, лучше чем ничего).
    Возвращает список int-индексов [0..len(pts3d)-1].
    """
    k = len(pts3d)
    if k < 3:
        return []
    if k == 3:
        return [0, 1, 2]
    plane = _fit_plane(pts3d, h=h)
    if plane is None:
        # неплоская — веер (fallback)
        out = []
        for j in range(1, k - 1):
            out.extend((0, j, j + 1))
        return out
    pts2d = _project_to_plane(pts3d, plane)
    if _polygon_is_convex_2d(pts2d):
        # выпуклая — веер (корректен и быстр)
        out = []
        for j in range(1, k - 1):
            out.extend((0, j, j + 1))
        return out
    # невыпуклая — ear_clip. ear_clip может развернуть контур и добавить точки (мосты),
    # но БЕЗ дырок точки не добавляются → индексы соответствуют исходным (с учётом
    # возможного reverse). Сверяем порядок по signed area.
    ec_pts, ec_tris = ear_clip(pts2d, None, h=h)
    if len(ec_pts) == k:
        # порядок мог быть развёрнут ear_clip'ом (внешний контур → CCW)
        if _signed_area2d(pts2d) < 0:
            # ear_clip развернул: индекс i соответствует исходному (k-1 - ... ) — нет,
            # reverse списка: ec_pts[i] == pts2d[k-1-i]. Отобразим обратно.
            return [k - 1 - t for t in ec_tris]
        return list(ec_tris)
    # ear_clip добавил точки (не должно без дырок) — fallback на веер
    out = []
    for j in range(1, k - 1):
        out.extend((0, j, j + 1))
    return out


def ring_points(radius, segments, sector_deg=360.0, y=0.0, start_deg=0.0, h=None):
    """
    Кольцо (или ДУГА при sector<360) точек на окружности. Профиль круглых тел.
    sector_deg — угол развёртки (НЕ Slice From/To): 360 = полное кольцо.
    Возвращает список 3D-точек в плоскости XZ на высоте y.
    При полном кольце последняя точка НЕ дублирует первую.

    Вегетативка (метод §10): из жизни segments — 8..64 у примитива, до ~1000 у гладкой
    трубы; ×10 → точка ≈ 10к. Заряд `segments/8`: 64 → 8 (даром), 1000 → 125,
    1e6 → 125к, 1e9 → 125М → смерть. Плюс кортизол за сам список точек ДО его создания.
    """
    hh = _builder_h(h)
    hh.stress()   # пол-в-единицу
    if not isinstance(segments, int):
        raise MalformedError("ring_points: segments — integer")
    hh.bits_cost(segments, 30)                            # число от вызывающего (§14)
    if segments < 3:
        raise MalformedError("ring_points: segments >= 3")
    sector_deg = float(sector_deg)
    full = abs(sector_deg - 360.0) < 1e-9
    count = segments if full else segments + 1       # у дуги нужен замыкающий конец
    hh.stress()
    hh.stress_amount(count / 8.0)                           # работа: тригонометрия на точку
    hh.charge(count * 48)                            # память: кортизол ДО аллокации (§16)
    total = math.radians(sector_deg)
    start = math.radians(start_deg)
    step = total / segments
    out = []
    for i in range(count):
        a = start + step * i
        out.append((math.cos(a) * radius, y, math.sin(a) * radius))
    return out


def drop_degenerate(positions, indices, eps=1e-12, h=None):
    """
    Постпроцесс: выкинуть вырожденные треугольники (нулевой площади) — полюсные
    «призраки» после revolve, схлопнутые кольца. Позже станет модификатором (меш→меш).
    Возвращает новый массив индексов (позиции не трогаем).

    Вегетативка: пол-в-единицу + линейка по треугольникам (§22 — заряд наперёд одной
    грубой прикидкой, ровный цикл известного размера бежит без проверок внутри).
    """
    hh = _builder_h(h)
    hh.stress()
    n = len(indices) // 3
    hh.bits_cost(n, 30)
    hh.stress()
    hh.stress_amount(n / 256.0)   # ровный цикл известного размера
    hh.charge(n * 12)                                # выход: до 3 uint32 на треугольник
    out = _array.array("I")
    for t in range(n):
        i0 = indices[t*3]; i1 = indices[t*3+1]; i2 = indices[t*3+2]
        if i0 == i1 or i1 == i2 or i0 == i2:
            continue                                  # совпавшие индексы
        b0 = i0*3; b1 = i1*3; b2 = i2*3
        ux = positions[b1]-positions[b0]; uy = positions[b1+1]-positions[b0+1]
        uz = positions[b1+2]-positions[b0+2]
        vx = positions[b2]-positions[b0]; vy = positions[b2+1]-positions[b0+1]
        vz = positions[b2+2]-positions[b0+2]
        cx = uy*vz - uz*vy; cy = uz*vx - ux*vz; cz = ux*vy - uy*vx
        if cx*cx + cy*cy + cz*cz <= eps:              # нулевая площадь
            continue
        out.append(i0); out.append(i1); out.append(i2)
    return out


def _point_in_triangle(px, py, ax, ay, bx, by, cx, cy):
    """Точка внутри треугольника (включая границу) — знаки векторных произведений."""
    d1 = (px - bx) * (ay - by) - (ax - bx) * (py - by)
    d2 = (px - cx) * (by - cy) - (bx - cx) * (py - cy)
    d3 = (px - ax) * (cy - ay) - (cx - ax) * (py - ay)
    neg = (d1 < 0) or (d2 < 0) or (d3 < 0)
    pos = (d1 > 0) or (d2 > 0) or (d3 > 0)
    return not (neg and pos)


def _point_in_triangle_strict(px, py, ax, ay, bx, by, cx, cy):
    """СТРОГО внутри (граница НЕ считается). Нужно ear clipping: вершины-дубликаты
    мостика и точки на «коридоре» лежат на границе и не должны блокировать ухо."""
    d1 = (px - bx) * (ay - by) - (ax - bx) * (py - by)
    d2 = (px - cx) * (by - cy) - (bx - cx) * (py - cy)
    d3 = (px - ax) * (cy - ay) - (cx - ax) * (py - ay)
    return (d1 > 0 and d2 > 0 and d3 > 0) or (d1 < 0 and d2 < 0 and d3 < 0)


def _seg_intersect(p1, q1, p2, q2):
    """Строгое пересечение отрезков (общие концы НЕ считаются пересечением)."""
    def o(a, b, c):
        v = (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])
        return 0 if abs(v) < 1e-14 else (1 if v > 0 else -1)
    o1 = o(p1, q1, p2); o2 = o(p1, q1, q2)
    o3 = o(p2, q2, p1); o4 = o(p2, q2, q1)
    return (o1 != o2 and o3 != o4) and o1 != 0 and o2 != 0 and o3 != 0 and o4 != 0


def _point_in_polygon(px, py, poly, idx):
    """Точка строго внутри петли (луч вправо, чётность пересечений)."""
    inside = False
    m = len(idx)
    for i in range(m):
        x0, y0 = poly[idx[i]]; x1, y1 = poly[idx[(i + 1) % m]]
        if (y0 > py) != (y1 > py):
            xin = x0 + (x1 - x0) * (py - y0) / (y1 - y0)
            if xin > px:
                inside = not inside
    return inside


def _diagonal_ok(poly, idx, a, b):
    """
    Валидная диагональ (a,b) внутри петли: не соседи, не пересекает рёбер,
    середина строго внутри. Именно это нужно для РАЗРЕЗА при застревании — разрез по
    дубликату мостика недопустим (он отделил бы петлю дырки и заполнил её).
    """
    m = len(idx)
    if (b - a) % m < 2 or (a - b) % m < 2:
        return False
    pa = poly[idx[a]]; pb = poly[idx[b]]
    for i in range(m):
        j = (i + 1) % m
        if i in (a, b) or j in (a, b):
            continue                                    # рёбра, инцидентные концам
        if _seg_intersect(pa, pb, poly[idx[i]], poly[idx[j]]):
            return False
    mx = (pa[0] + pb[0]) * 0.5; my = (pa[1] + pb[1]) * 0.5
    return _point_in_polygon(mx, my, poly, idx)


def _bridge_hole(outer, hole):
    """
    Соединить дырку с контуром «мостиком» перед ear clipping.
    Ищем ВЗАИМНО ВИДИМУЮ пару (вершина дырки, вершина контура): отрезок между ними не
    пересекает строго ни одного ребра контура и дырки, а его середина лежит внутри контура
    и снаружи дырки. Берём кратчайшую такую пару.
    Перебор (контуры малы) — зато устойчиво к вырожденным случаям: луч-в-сторону ломается,
    когда дырки выровнены по одной координате (частый случай: сетка отверстий в пластине).
    """
    def seg_blocked(p, q, loop, skip_i=None, skip_j=None):
        n = len(loop)
        for i in range(n):
            j = (i + 1) % n
            if i == skip_i or j == skip_i or i == skip_j or j == skip_j:
                continue
            if _seg_intersect(p, q, loop[i], loop[j]):
                return True
        return False

    best = None; best_d = float("inf")
    for hi in range(len(hole)):
        hp = hole[hi]
        for oi in range(len(outer)):
            op = outer[oi]
            dx = hp[0]-op[0]; dy = hp[1]-op[1]
            d = dx*dx + dy*dy
            if d >= best_d or d < 1e-18:
                continue
            if seg_blocked(hp, op, outer, skip_i=oi, skip_j=(oi - 1) % len(outer)):
                continue
            if seg_blocked(hp, op, hole, skip_i=hi, skip_j=(hi - 1) % len(hole)):
                continue
            mx = (hp[0]+op[0])*0.5; my = (hp[1]+op[1])*0.5
            if not _point_in_polygon(mx, my, outer, range(len(outer))):
                continue                                # середина вне контура
            if _point_in_polygon(mx, my, hole, range(len(hole))):
                continue                                # середина внутри дырки
            best = (hi, oi); best_d = d
    if best is None:                                    # не нашли — ближайшая пара «как есть»
        hi = max(range(len(hole)), key=lambda i: hole[i][0])
        oi = min(range(len(outer)),
                 key=lambda i: (outer[i][0]-hole[hi][0])**2 + (outer[i][1]-hole[hi][1])**2)
    else:
        hi, oi = best
    # склеить: outer[..oi] + обход дырки с hi + hole[hi] + outer[oi..]
    merged = outer[:oi + 1]
    merged += [hole[(hi + k) % len(hole)] for k in range(len(hole))]
    merged.append(hole[hi])
    merged += outer[oi:]
    return merged


def _ear_clip_loop(poly, idx, depth=0, h=None):
    """
    Отсечение ушей одной петли (список индексов в poly). При ЗАСТРЕВАНИИ — фолбэк:
    разрезаем петлю по ВАЛИДНОЙ диагонали на две петли и рекурсируем.
    Вегетативка: заряд за петлю наперёд (§22 — ровный цикл известного размера),
    рекурсивный разрез — под экспонентой глубины (§15), кольцо/патология дохнет сама.
    """
    hh = _builder_h(h)
    hh.stress()   # тебя попросили (даже за пустяк)
    tris = []
    idx = list(idx)
    guard = 0
    limit = 4 * len(idx) * len(idx) + 32
    while len(idx) > 3:
        guard += 1
        if guard > limit:
            break
        m = len(idx)
        clipped = False
        for k in range(m):
            i0 = idx[(k - 1) % m]; i1 = idx[k]; i2 = idx[(k + 1) % m]
            ax, ay = poly[i0]; bx, by = poly[i1]; cx, cy = poly[i2]
            cross = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
            if cross <= 1e-14:
                continue                                # reflex/коллинеарная — не ухо
            # Ухо годится, если внутри треугольника нет ВОГНУТЫХ вершин.
            # Проверка ВКЛЮЧАЮЩАЯ (граница считается), но блокирует только СТРОГО вогнутая
            # вершина (crossj < 0). Тонкость, на которой всё держится:
            #   • углы дырки в объединённом контуре ВОГНУТЫ (дырка обходится по часовой
            #     внутри CCW-контура) → они честно блокируют ухо, не давая прорезать дырку;
            #   • вершины-дубликаты и точки «коридора» мостика КОЛЛИНЕАРНЫ (crossj == 0)
            #     → не блокируют, иначе ни одно ухо никогда не отрежется.
            ok = True
            for kk in range(m):
                j = idx[kk]
                if j == i0 or j == i1 or j == i2:
                    continue
                px, py = poly[j]
                if not _point_in_triangle(px, py, ax, ay, bx, by, cx, cy):
                    continue
                # СТРОГО внутри — блокирует ЛЮБАЯ вершина (не дубликат угла уха): у простого
                # контура это ничего не меняет (внутри уха есть вершина ⇒ есть и вогнутая), а у
                # самопересекающегося (фаска Макса, срезавшая перемычку буквы) вогнутой внутри
                # может не оказаться — без этого ухо перекрывало соседние (логотип VBD:
                # площадь крышки 0.0162 против 0.0099, ТЗ_ЛОГОТИП Л1)
                if (_point_in_triangle_strict(px, py, ax, ay, bx, by, cx, cy)
                        and poly[j] != poly[i0] and poly[j] != poly[i1] and poly[j] != poly[i2]):
                    ok = False; break
                jp = poly[idx[(kk - 1) % m]]; jn = poly[idx[(kk + 1) % m]]
                crossj = (px - jp[0]) * (jn[1] - py) - (py - jp[1]) * (jn[0] - px)
                if crossj < 0.0:                        # строго вогнутая → не ухо
                    ok = False; break
            if not ok:
                continue
            tris.extend((i0, i1, i2))
            idx.pop(k)
            clipped = True
            break
        if clipped:
            continue
        # ── ЗАСТРЯЛИ: разрез по ВАЛИДНОЙ ДИАГОНАЛИ (не по дубликату мостика!) ──
        # разрез по дубликату отделил бы петлю дырки (обход по часовой) и заполнил её.
        if depth > 24:
            break                                     # последний рубеж (§21), не основная защита
        m = len(idx)
        hh.stress()
        hh.stress_amount((m * m)   / 4096.0)             # поиск диагонали — O(m² · рёбра)
        split = None
        for a in range(m):
            for b in range(a + 2, m):
                if _diagonal_ok(poly, idx, a, b):
                    split = (a, b); break
            if split: break
        if not split:
            break                                       # разрез не найден — сдаёмся
        a, b = split
        loop1 = idx[a:b + 1]
        loop2 = idx[b:] + idx[:a + 1]
        with hh.descend():                            # экспонента глубины (§15)
            tris.extend(_ear_clip_loop(poly, loop1, depth + 1, hh))
            tris.extend(_ear_clip_loop(poly, loop2, depth + 1, hh))
        return tris
    if len(idx) == 3:
        a, b, c = (poly[i] for i in idx)
        # остаток — треугольник только при обходе против часовой: вывернутый (остаток
        # самопересекающегося контура) перекрыл бы уже отрезанные уши
        if (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) > 0.0:
            tris.extend(idx)
    return tris


def ear_clip(contour, holes=None, h=None):
    """
    Триангуляция ПЛОСКОГО контура с дырками (ear clipping) — ЯДРО всех крышек.
    Не Делоне: Делоне триангулирует множество точек в выпуклую оболочку, а нам надо
    уважать границу контура и дырки.
      contour — список 2D-точек внешнего контура (замыкание НЕ дублируется);
      holes   — список контуров-дырок (каждый — список 2D-точек).
    Возвращает (points, triangles): points — итоговый список 2D-точек (с мостиками),
    triangles — плоский список индексов (3 на треугольник), намотка ПРОТИВ часовой.

    ВЕГЕТАТИВКА (§10, калибровка выведена, не скопирована). Работа — O(n²), поэтому
    зубы растут квадратично, как сама работа. Аванс ДО работы (§5 правило 5):
      n=100 → даром;  n=1000 → 0.06% запаса;  n=3к → 0.5%;  n=10к → 5.5% (логотип);
      n=30к → половина запаса (больно, точка ×10);  n≈42к → смерть.
    Мостики к дыркам — перебор O(дырка × контур), заряжается отдельным слагаемым.
    """
    hh = _builder_h(h)
    hh.stress()   # тебя ПОПРОСИЛИ (пол-в-единицу)
    n = len(contour)
    # Реестр: n = число вершин контура ear_clip. Норма — десятки-сотни; полигон в
    # тысячи вершин уже тяжёлый, за ~65536 (16 бит) абсурден. Сдвиг 16: до 64к даром,
    # шире плавно жжёт. Плата ДО возведения n² — иначе (n/6)² сам станет bigint-бомбой.
    hh.bits_cost(n, 16)                              # разрядность ДО n² (§14)
    if n < 3:
        raise MalformedError("ear_clip: contour has < 3 points")
    hh.stress()                                      # §1 пол + §2 упорство
    hh.stress_amount(n / 8.0)                        # §3 атом (вершина) дёшев (§13/§23)
    hh.stress_amount((n / 6.0) ** 2)                 # §3 ЗУБЫ: ear clipping ~ n²
    hh.charge(n * 48)                                # память результата ДО аллокации

    poly = list(contour)
    if _signed_area2d(poly) < 0:
        poly.reverse()                                  # внешний — против часовой
    if holes:
        hh.bits_cost(len(holes), 10)     # число дырок: норма единицы, за ~1024 абсурд
        hh.stress()
        hh.stress_amount(len(holes))     # каждая дырка — своя просьба
        hs = []
        for hl in holes:
            hh.stress()
            hhl = list(hl)
            if len(hhl) < 3:
                raise MalformedError("ear_clip: hole has < 3 points")
            hh.stress()
            hh.stress_amount(len(hhl) / 8.0)
            if _signed_area2d(hhl) > 0:
                hhl.reverse()                           # дырка — по часовой
            hs.append(hhl)
        hs.sort(key=lambda hl: -max(p[0] for p in hl))
        for hhl in hs:
            # мостик — перебор пар с проверкой пересечений: O(дырка × контур × рёбра)
            hh.stress()
            hh.stress_amount((len(hhl)   * len(poly)) / 128.0)
            hh.charge(len(hhl) * 48)
            poly = _bridge_hole(poly, hhl)
    return poly, _ear_clip_loop(poly, range(len(poly)), 0, hh)


def _incircle_sign(ax, ay, bx, by, cx, cy, dx, dy):
    """
    Знак InCircle-предиката ТОЧНО на Fraction (C-4.B): лежит ли d внутри окружности через
    a,b,c. >0 внутри (при CCW a,b,c), =0 на окружности, <0 снаружи. Определитель 3×3 от
    сдвинутых координат — как ориентация в BSP, робастно без float-ошибок.
    """
    ax = _to_rat(ax); ay = _to_rat(ay); bx = _to_rat(bx); by = _to_rat(by)
    cx = _to_rat(cx); cy = _to_rat(cy); dx = _to_rat(dx); dy = _to_rat(dy)
    adx = ax - dx; ady = ay - dy
    bdx = bx - dx; bdy = by - dy
    cdx = cx - dx; cdy = cy - dy
    ad2 = adx * adx + ady * ady
    bd2 = bdx * bdx + bdy * bdy
    cd2 = cdx * cdx + cdy * cdy
    det = (adx * (bdy * cd2 - bd2 * cdy)
           - ady * (bdx * cd2 - bd2 * cdx)
           + ad2 * (bdx * cdy - bdy * cdx))
    return 1 if det > 0 else (-1 if det < 0 else 0)


def _orient2d_sign(ax, ay, bx, by, cx, cy):
    """Знак ориентации (a,b,c) ТОЧНО на Fraction: >0 CCW, <0 CW, =0 коллинеарны."""
    ax = _to_rat(ax); ay = _to_rat(ay); bx = _to_rat(bx); by = _to_rat(by)
    cx = _to_rat(cx); cy = _to_rat(cy)
    det = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
    return 1 if det > 0 else (-1 if det < 0 else 0)


def _lawson_flip(points2d, triangles, constrained=None, max_passes=40):
    """
    Довести триангуляцию до (constrained) Делоне флипами Лоусона (C-4.B, по ресёрчу). Для
    каждого внутреннего НЕограниченного ребра: если противолежащая вершина соседа внутри
    окружности → флип. InCircle ТОЧНО на Fraction. constrained — множество frozenset({i,j})
    рёбер, которые нельзя флипать (границы/кривые швов). Возвращает новый список треугольников.
    Улучшает качество (убирает тонкие треугольники ear_clip), не меняя границы.
    """
    if constrained is None:
        constrained = set()
    tris = [tuple(t) for t in triangles]

    def edge_key(i, j):
        return frozenset((i, j))

    for _ in range(max_passes):
        # карта ребро → список (индекс треугольника, третья вершина)
        edge_map = {}
        for ti, (a, b, c) in enumerate(tris):
            for (i, j, k) in ((a, b, c), (b, c, a), (c, a, b)):
                edge_map.setdefault(edge_key(i, j), []).append((ti, k))
        flipped = False
        done_tris = set()
        for ek, lst in edge_map.items():
            if len(lst) != 2:
                continue                              # граничное ребро (1 треугольник)
            if ek in constrained:
                continue                              # нельзя флипать (шов/граница)
            (t1, d1), (t2, d2) = lst
            if t1 in done_tris or t2 in done_tris:
                continue
            i, j = tuple(ek)
            px = points2d; 
            # InCircle: d2 внутри окружности (i,j,d1)? нужен CCW-порядок
            if _orient2d_sign(px[i][0], px[i][1], px[j][0], px[j][1], px[d1][0], px[d1][1]) < 0:
                i, j = j, i                           # обеспечить CCW (i,j,d1)
            sign = _incircle_sign(px[i][0], px[i][1], px[j][0], px[j][1],
                                  px[d1][0], px[d1][1], px[d2][0], px[d2][1])
            if sign > 0:
                # флип: ребро (i,j) → (d1,d2). Проверить выпуклость quad (d1 и d2 по разные стороны)
                o1 = _orient2d_sign(px[d1][0], px[d1][1], px[d2][0], px[d2][1], px[i][0], px[i][1])
                o2 = _orient2d_sign(px[d1][0], px[d1][1], px[d2][0], px[d2][1], px[j][0], px[j][1])
                if o1 == 0 or o2 == 0 or o1 == o2:
                    continue                          # невыпуклый quad — флип невалиден
                new1 = (d1, d2, i); new2 = (d2, d1, j)
                tris[t1] = new1; tris[t2] = new2
                done_tris.add(t1); done_tris.add(t2)
                flipped = True
        if not flipped:
            break
    return tris


def _resolve_normal_mode(ring_a, ring_b, mode, hh):
    """
    Четыре режима нормалей (идея Дмитрия): "A" / "B" / "auto" / "auto_flip".
    auto — смотрит, куда НАМОТАН сам контур относительно направления протяжки, и
    выбирает намотку так, чтобы нормали смотрели НАРУЖУ. auto_flip — то же наоборот.
    Механика автовыбора: ЗНАКОВАЯ ПЛОЩАДЬ контура (шнуровка Гаусса) в базисе,
    перпендикулярном направлению протяжки — устойчивее «среднего угла».
    Возвращает flip: bool (перевернуть ли намотку треугольников).
    """
    if mode not in NORMAL_MODES:
        raise MalformedError("normal_mode: %s" % (list(NORMAL_MODES),))
    if mode == "A":
        return False
    if mode == "B":
        return True
    hh.stress()
    hh.stress_amount(len(ring_a)   / 64.0)             # автовыбор — тоже работа
    n = len(ring_a)
    # направление протяжки = смещение центров контуров
    ax = sum(p[0] for p in ring_a) / n; ay = sum(p[1] for p in ring_a) / n
    az = sum(p[2] for p in ring_a) / n
    bx = sum(p[0] for p in ring_b) / n; by = sum(p[1] for p in ring_b) / n
    bz = sum(p[2] for p in ring_b) / n
    dx = bx - ax; dy = by - ay; dz = bz - az
    L = math.sqrt(dx*dx + dy*dy + dz*dz)
    if L < 1e-12:                                    # контуры совпали по центру —
        pl = _fit_plane(ring_a, h=hh)                # берём нормаль плоскости контура
        if pl is None:
            return mode == "auto_flip"               # решить нечем: A (или B)
        dx, dy, dz = pl[3]
    else:
        dx /= L; dy /= L; dz /= L
    # базис (u, v, d) правой тройки: u×v = d
    if abs(dx) < 0.9:
        ux, uy, uz = 1.0, 0.0, 0.0
    else:
        ux, uy, uz = 0.0, 1.0, 0.0
    # ортогонализуем u к d
    dot = ux*dx + uy*dy + uz*dz
    ux -= dot*dx; uy -= dot*dy; uz -= dot*dz
    UL = math.sqrt(ux*ux + uy*uy + uz*uz) or 1.0
    ux /= UL; uy /= UL; uz /= UL
    vx = dy*uz - dz*uy; vy = dz*ux - dx*uz; vz = dx*uy - dy*ux   # v = d × u
    flat = [(p[0]*ux + p[1]*uy + p[2]*uz, p[0]*vx + p[1]*vy + p[2]*vz) for p in ring_a]
    area = _signed_area2d(flat)
    base_flip = area < 0.0                           # намотка «по часовой» вокруг d
    return base_flip != (mode == "auto_flip")        # auto_flip = наоборот


def _accum_add(pts, tris, add_pts, add_tris):
    """Слить кусок (точки+индексы) в общий пул, сдвинув индексы."""
    off = len(pts)
    pts.extend(add_pts)
    tris.extend(i + off for i in add_tris)


def _to_mesh_arrays(pts, tris, h):
    """Список 3D-точек + индексы → (positions array 'f', indices array 'I'), под кортизолом."""
    hh = _builder_h(h)
    n = len(pts); t = len(tris)
    hh.bits_cost(n, 30); hh.bits_cost(t, 30)
    hh.stress()
    hh.stress_amount((n + t)   / 256.0)
    pos = hh.alloc_array("f", n * 3)
    idx = hh.alloc_array("I", t)
    for i, p in enumerate(pts):
        b = i * 3
        pos[b] = p[0]; pos[b + 1] = p[1]; pos[b + 2] = p[2]
    for i, v in enumerate(tris):
        idx[i] = v
    return pos, idx
