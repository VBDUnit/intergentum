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
    return 0.5 * math.fsum(_turn(pts[0], pts[i-1], pts[i]) for i in range(2, n))


def _turn(a, b, c):
    return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])


def _touch(a, b, c, d):
    if (max(a[0], b[0]) < min(c[0],d[0]) or max(c[0],d[0]) < min(a[0], b[0])
            or max(a[1],b[1]) < min(c[1],d[1]) or max(c[1],d[1]) < min(a[1],b[1])):
        return False
    return (_turn(a,b,c)*_turn(a,b,d) <= 0 and _turn(c,d,a)*_turn(c,d,b) <= 0)


def _simple(h, points):
    """Reject intersections, tangencies and backtracking along an adjacent edge."""
    n = len(points)
    h.stress_amount(n*n/128)
    for i, b in enumerate(points):
        a, c = points[i-1], points[(i+1)%n]
        if (not _turn(a, b, c) and (b[0]-a[0])*(c[0]-b[0]) + (b[1]-a[1])*(c[1]-b[1]) <= 0):
            return False
        for j in range(i+2, n):
            if (i or j != n-1) and _touch(a,b,points[j-1],points[j]):
                return False
    return True


def _check_cover(h, points, indices, *, rings=None):
    """Positive triangles plus the exact directed boundary imply unit coverage inside.

    The CAD caller provides distinct simple rings on an integer grid. A
    bridged ear-clip contour uses a single cycle and float coordinates.
    """
    n = len(points)
    expected = n-2 if rings is None else n-2+2*(len(rings)-1)
    if len(indices) != 3*expected:
        raise MalformedError("triangulation: incomplete coverage (%d of %d triangles)" % (len(indices)//3, expected))
    h.stress_amount(1+n/8)
    with h.scope():
        h.charge((n+expected)*896)
        edges = set()
        areas = []
        for offset in range(0, len(indices), 3):
            a, b, c = indices[offset:offset+3]
            area = _turn(points[a], points[b], points[c])
            if area <= 0 or (rings is None and not math.isfinite(area)):
                raise MalformedError("triangulation: degenerate or reversed triangle %d" % (offset//3))
            areas.append(area)
            for i,j in ((a,b),(b,c),(c,a)):
                if (i,j) in edges:
                    raise MalformedError("triangulation: duplicate directed edge")
                edges.add((i,j))
        boundary = {(i,j) for i,j in edges if (j,i) not in edges}
        if rings is None:
            correct = math.isclose(math.fsum(areas), 2*_signed_area2d(points), rel_tol=1e-8)
            loops = (range(n),)
        else:
            loops = rings
            correct = sum(areas)==sum(_turn(points[loop[0]],points[loop[i-1]],points[loop[i]])
                                      for loop in loops for i in range(2,len(loop)))
        if len(boundary)!=n or any((loop[i-1],v) not in boundary for loop in loops for i,v in enumerate(loop)):
            raise MalformedError("triangulation: boundary changed")
        if not correct:
            raise MalformedError("triangulation: area mismatch")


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
    if L == 0 or not math.isfinite(L):
        return None                                  # вырожденный контур
    nx /= L; ny /= L; nz /= L
    origin = (cx / n, cy / n, cz / n)
    # проверка плоскости: все точки близко к плоскости
    scale = 0.0
    for p in pts3d:
        d = abs((p[0]-origin[0])*nx + (p[1]-origin[1])*ny + (p[2]-origin[2])*nz)
        if d > scale: scale = d
    span = max(max(abs(p[i]-origin[i]) for p in pts3d) for i in range(3))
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
    """Certify a strictly convex loop in linear time.

    All local turns have the same strict sign. Counting upward crossings by
    the edge directions proves they turn exactly once, excluding star polygons.
    """
    sign, turns = 0, 0
    n = len(pts)
    for i,b in enumerate(pts):
        a,c = pts[i-1],pts[(i+1)%n]
        cross = _turn(a,b,c)
        if not cross or not math.isfinite(cross):
            return False
        direction = 1 if cross > 0 else -1
        if sign and direction != sign:
            return False
        sign = direction
        if b[1] <= a[1] and c[1] > b[1]:
            turns += 1
    return turns == 1


def _triangulate_face_indices(pts3d, h=None):
    """
    Триангуляция ОДНОЙ 3D-грани (список 3D-точек по кругу) → список локальных индексов
    (3 на треугольник, в терминах позиций pts3d). Выпуклая плоская → веер (быстро);
    невыпуклая → ear_clip через проекцию на плоскость (нормаль Ньюэлла, §3.1 research).
    Non-planar boundaries require a simple projection onto their mean plane.
    Возвращает список int-индексов [0..len(pts3d)-1].
    """
    k = len(pts3d)
    if k < 3:
        return []
    if k == 3:
        return [0, 1, 2]
    h = _builder_h(h)
    plane = _fit_plane(pts3d, tol=math.inf, h=h)
    if plane is None:
        raise MalformedError("triangulation: no oriented projection for face")
    h.stress()
    h.stress_amount(k / 32.0)
    with h.scope():
        h.charge(k * 64)
        corners = [i for i in range(k) if not _straight(pts3d[i - 1], pts3d[i], pts3d[(i + 1) % k])]
        if 3 <= len(corners) < k:
            h.charge(k * 512)
            points = [pts3d[i] for i in corners]
            triangles = _planar_indices(points, plane, h)
            return _restore_segments(corners, triangles, k)
    return _planar_indices(pts3d, plane, h)


def _straight(a, b, c):
    """Only collapse an exact interior point. A return along a bridge must stay."""
    x, y, z = b[0]-a[0], b[1]-a[1], b[2]-a[2]
    u, v, w = c[0]-b[0], c[1]-b[1], c[2]-b[2]
    return (x*v == y*u and y*w == z*v and z*u == x*w and x*u + y*v + z*w > 0)


def _restore_segments(corners, triangles, size):
    paths = {}
    for i, end in enumerate(corners):
        start = corners[i - 1]
        span = (end - start) % size
        if span > 1:
            path = [(start + j) % size for j in range(span + 1)]
            paths[start, end] = path
            paths[end, start] = path[::-1]
    result = []
    for offset in range(0, len(triangles), 3):
        triangle = tuple(corners[i] for i in triangles[offset:offset+3])
        pieces = [triangle]
        for j, a in enumerate(triangle):
            b = triangle[(j+1) % 3]
            path = paths.get((a, b))
            if path is None:
                continue
            # At most three boundary edges per triangle. Each split edge
            # belongs to just one piece even after its neighbour was split.
            for index, piece in enumerate(pieces):
                if a in piece and b in piece:
                    tip = piece[(piece.index(a)+2) % 3]
                    pieces[index:index+1] = [(x, y, tip) for x, y in zip(path, path[1:])]
                    break
        for piece in pieces:
            result.extend(piece)
    return result


def _planar_indices(pts3d, plane, h):
    k = len(pts3d)
    # Project by dropping the dominant normal coordinate. Rotating a centred
    # copy can turn three exactly collinear input points into a false ear.
    drop = max(range(3),key=lambda j: abs(plane[3][j]))
    x,y = (drop+1)%3,(drop+2)%3
    if plane[3][drop] < 0:
        x,y = y,x
    pts2d = [(v[x],v[y]) for v in pts3d]
    if _polygon_is_convex_2d(pts2d):
        return [v for i in range(2,k) for v in (0,i-1,i)]
    _, triangles = ear_clip(pts2d, None, h=h)
    if _signed_area2d(pts2d) < 0:
        return [k-1-t for t in reversed(triangles)]
    return list(triangles)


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


def _bridge_hole(outer, hole, others, h):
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
            if _touch(p, q, loop[i], loop[j]):
                return True
        return False

    best = None; best_d = float("inf")
    for hi in range(len(hole)):
        hp = hole[hi]
        for oi in range(len(outer)):
            op = outer[oi]
            dx = hp[0]-op[0]; dy = hp[1]-op[1]
            d = dx*dx + dy*dy
            if d >= best_d or not d:
                continue
            h.stress_amount((len(outer) + len(hole) + sum(map(len, others))) / 64)
            if seg_blocked(hp, op, outer, skip_i=oi):
                continue
            if seg_blocked(hp, op, hole, skip_i=hi) or any(seg_blocked(hp, op, x) for x in others):
                continue
            mx = (hp[0]+op[0])*0.5; my = (hp[1]+op[1])*0.5
            if not _point_in_polygon(mx, my, outer, range(len(outer))):
                continue                                # середина вне контура
            if _point_in_polygon(mx, my, hole, range(len(hole))):
                continue                                # середина внутри дырки
            best = (hi, oi); best_d = d
    if best is None:
        raise MalformedError("ear_clip: no visible bridge to hole")
    hi, oi = best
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
            if cross <= 0:
                continue                                # reflex/коллинеарная — не ухо
            # A distinct point on the proposed diagonal also blocks clipping.
            # Otherwise a chain of collinear boundary vertices can be left with
            # zero area. Only coincident bridge endpoints share an ear corner.
            ok = True
            for j in idx:
                if poly[j] in (poly[i0],poly[i1],poly[i2]):
                    continue
                if _point_in_triangle(*poly[j],ax,ay,bx,by,cx,cy):
                    ok = False
                    break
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
    if not _simple(hh, poly) or not _signed_area2d(poly):
        raise MalformedError("ear_clip: invalid or self-intersecting outer boundary")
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
        for i, hole in enumerate(hs):
            if not _simple(hh, hole) or not _point_in_polygon(*hole[0], poly, range(len(poly))):
                raise MalformedError("ear_clip: invalid or exterior hole %d" % i)
            for ring in [poly, *hs[:i]]:
                hh.stress_amount(len(hole)*len(ring)/128)
                if any(_touch(hole[j-1],a,ring[k-1],b) for j,a in enumerate(hole) for k,b in enumerate(ring)):
                    raise MalformedError("ear_clip: touching or intersecting boundaries at hole %d" % i)
                if ring is not poly and (_point_in_polygon(*hole[0], ring, range(len(ring))) or
                                         _point_in_polygon(*ring[0], hole, range(len(hole)))):
                    raise MalformedError("ear_clip: nested holes require separate island regions")
        for i, hole in enumerate(hs):
            hh.stress()
            hh.stress_amount((len(hole)*len(poly))/32)
            hh.charge((len(hole)+len(poly)+2)*48)
            poly = _bridge_hole(poly, hole, hs[i+1:], hh)
    triangles = _ear_clip_loop(poly, range(len(poly)), 0, hh)
    _check_cover(hh, poly, triangles)
    return poly, triangles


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
