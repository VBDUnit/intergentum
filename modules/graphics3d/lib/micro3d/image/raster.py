# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""image.raster — растр контуров в 2D: спрямление пути и сглаженная заливка ПОКРЫТИЕМ (АРХ §24, ТЗ Т2).

Порт из microimg `_draw.py` (код Дмитрия): адаптивное спрямление кубических Безье (критерий
плоскости Уиллкокса, стек вместо рекурсии) и «вариант B» заливки — K подстрок по Y, аналитическое
покрытие по X, таблица активных рёбер, правила nonzero/evenodd, внутренность строки — двумя дельтами
в разностном массиве. Выход micro3d — МАСКА покрытия (`array('f')`, доля пикселя 0..1), не
смешивание байтов: кадр micro3d линейный float, композиция — забота вызывающего.

Путь — кортежи `("M", x, y)`, `("L", x, y)`, `("C", x1, y1, x2, y2, x, y)`, `("Z",)` (как отдаёт
`image/font.py`); `xform=(a, b, c, d, e, f)` — аффинное преобразование ДО спрямления
(`x' = a·x + c·y + e`, `y' = b·x + d·y + f`), чтобы допуск был в пикселях выхода.
"""
import math as _math
import array as _array

from ..core.errors import MalformedError
from ..core.limits import _builder_h

#: допуск спрямления (пиксели выхода) — как у источника
DEFAULT_TOLERANCE = 0.25
#: глубина деления одной кривой, с которой деление пугает: кривая в 1e6 пикс. при допуске 0.25 —
#: ~20 уровней (тяжёлое честное); глубина — порог, не объём → точка ×2. Дальше каждое деление
#: дорожает экспонентой — кривая, которая НИКОГДА не станет плоской (NaN, нулевой допуск), гибнет сама.
_DEPTH_POINT = 40
#: вершин в выходе спрямления на один батч заряда (канон §22)
_POINT_BATCH = 4096
#: калибровка источника (§10): путь — 4–100 вершин типично, 5–10 тыс. тяжело, ~50 тыс. — странно.
#: Дальше каждый батч платит экспоненту накопленного счёта (перебор с запасом — без сдачи, §4):
#: ~600 тыс. вершин выжигают запас по умолчанию (патологический допуск гибнет ФОРМУЛОЙ, без стены).
_VERTEX_SANE = 50_000
_VERTEX_RATE = 3.2e-5           # ln(1.000032) — основание источника
#: ИЗМЕРЕНО у источника: ребро заливки = 5 чисел + список ≈ 224 Б (в опасную сторону)
_EDGE_BYTES = 5 * 32 + 64
#: точка (кортеж из двух float + слот списка) ≈ 100 Б → 128 в опасную сторону
_POINT_BYTES = 128
#: строк пикселей между зарядами (канон §22: строка — горячий цикл)
_ROW_BATCH = 64
_SAMPLES_4 = (0.125, 0.375, 0.625, 0.875)
_COV_EPS = 1e-9                 # ниже — покрытие ноль
_COV_FULL = 1.0 - 1e-9          # выше — сплошное (вес 1/K точен для K = степени двойки)


def _mid(a, b):
    return ((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5)


def _cubic_flat(p0, p1, p2, p3, tol):
    """Плоскость Уиллкокса: отклонение контрольных точек от хорды, без корня; верна и при p0 == p3."""
    ux = 3.0 * p1[0] - 2.0 * p0[0] - p3[0]; ux *= ux
    uy = 3.0 * p1[1] - 2.0 * p0[1] - p3[1]; uy *= uy
    vx = 3.0 * p2[0] - p0[0] - 2.0 * p3[0]; vx *= vx
    vy = 3.0 * p2[1] - p0[1] - 2.0 * p3[1]; vy *= vy
    if ux < vx:
        ux = vx
    if uy < vy:
        uy = vy
    return ux + uy <= 16.0 * tol * tol


def _flatten_cubic(p0, p1, p2, p3, tol, out, h):
    """Концы спрямлённой кубики → `out` (p0 уже лежит в out[-1]); порядок слева направо (стек LIFO).

    Число точек открыто заранее — пугаемся по ходу на границах батчей (§5, §22); деление глубже
    точки — экспонентой глубины ДО деления (§15): никогда не плоская кривая гибнет от заряда, а не
    от тихой остановки по глубине."""
    stack = [(p0, p1, p2, p3, 0)]
    while stack:
        a, b, c, d, depth = stack.pop()
        if _cubic_flat(a, b, c, d, tol):
            out.append(d)
            n = len(out)
            if (n % _POINT_BATCH) == 0:                # §22: граница батча
                h.stress()
                if n > _VERTEX_SANE:                    # §2/§6: упорство растущего счёта
                    h.stress_amount(_math.exp(min((n - _VERTEX_SANE) * _VERTEX_RATE, 700.0)))
                h.charge(_POINT_BATCH * _POINT_BYTES)
        else:
            if depth >= _DEPTH_POINT:
                h.stress()
                h.stress_amount(1 << min(depth + 1 - _DEPTH_POINT, 62))
            ab = _mid(a, b); bc = _mid(b, c); cd = _mid(c, d)
            abc = _mid(ab, bc); bcd = _mid(bc, cd)
            abcd = _mid(abc, bcd)
            stack.append((abcd, bcd, cd, d, depth + 1))   # правая половина
            stack.append((a, ab, abc, abcd, depth + 1))   # левая (снимается первой)


def flatten_path(path, tolerance=DEFAULT_TOLERANCE, xform=None, h=None):
    """Путь → подпути `[(точки [(x, y)…], замкнут)]`; кривые — с отклонением ≤ `tolerance` пикс.

    Подпуть короче двух точек выбрасывается (как у источника)."""
    h = _builder_h(h)
    h.stress()
    h.stress_amount(len(path) / 16.0)                  # §3: разбор команд ~ их числу
    h.charge(len(path) * _POINT_BYTES)                 # §16: прямые и концы — до разбора
    tol = float(tolerance)
    if not (tol > 0.0):
        raise MalformedError("flatten_path: tolerance > 0")
    if xform is not None:
        a, b, c, d, e, f = (float(v) for v in xform)

        def tr(x, y):
            return (a * x + c * y + e, b * x + d * y + f)
    else:
        def tr(x, y):
            return (float(x), float(y))
    subpaths = []
    pts = []
    cur = (0.0, 0.0)
    start = (0.0, 0.0)
    have_sub = False
    for cmd in path:
        if not cmd:
            raise MalformedError("flatten_path: empty command")
        op = cmd[0]
        if op == "M":
            if len(cmd) != 3:
                raise MalformedError("flatten_path: M x y")
            if len(pts) >= 2:
                subpaths.append((pts, False))
            cur = start = tr(cmd[1], cmd[2])
            pts = [cur]
            have_sub = True
            continue
        if not have_sub:
            pts = [cur]; start = cur; have_sub = True
        if op == "L":
            if len(cmd) != 3:
                raise MalformedError("flatten_path: L x y")
            cur = tr(cmd[1], cmd[2])
            pts.append(cur)
        elif op == "C":
            if len(cmd) != 7:
                raise MalformedError("flatten_path: C x1 y1 x2 y2 x y")
            p1 = tr(cmd[1], cmd[2]); p2 = tr(cmd[3], cmd[4]); p3 = tr(cmd[5], cmd[6])
            _flatten_cubic(cur, p1, p2, p3, tol, pts, h)
            cur = p3
        elif op == "Z":
            if len(pts) >= 2:
                subpaths.append((pts, True))
            cur = start
            pts = [start]
            have_sub = True
        else:
            raise MalformedError("flatten_path: command %r (there are M, L, C, Z)" % (op,))
    if len(pts) >= 2:
        subpaths.append((pts, False))
    return subpaths


def _y_samples(samples, h):
    """K смещений подстрок внутри пикселя. K — параметр вызывающего: заряд по его разрядности ДО
    построения кортежа (§14) — 1e9 подстрок не материализуются."""
    if not isinstance(samples, int) or samples < 1:
        raise MalformedError("fill: samples — an integer ≥ 1")
    h.bits_cost(samples, 5)                            # до 32 подстрок даром, дальше кусает
    h.stress()
    h.stress_amount(samples / 4.0)
    h.charge(samples * 32)
    if samples == 4:
        return _SAMPLES_4
    step = 1.0 / samples
    return tuple((i + 0.5) * step for i in range(samples))


def _fill_edges(rings, h):
    """Рёбра заливки `[ymin, ymax, x при ymin, dx/dy, намотка]` + общий (ymin, ymax).

    Число рёбер ограничено числом вершин, известным ДО постройки (§5): память всего списка
    платится заранее (горизонтальные рёбра, которые пропустим, — тоже, §3: без сдачи)."""
    nv = 0
    for r in rings:
        nv += len(r)
    h.stress()
    h.stress_amount(nv / 16.0)
    h.charge(nv * _EDGE_BYTES)
    edges = []
    gymin = None
    gymax = None
    isf = _math.isfinite
    for ring in rings:
        n = len(ring)
        if n < 3:
            continue
        for i in range(n):
            x0, y0 = ring[i]
            x1, y1 = ring[i + 1] if i + 1 < n else ring[0]
            if y0 == y1:
                continue
            if not (isf(x0) and isf(y0) and isf(x1) and isf(y1)):
                continue
            if y0 < y1:
                ya, xa, yb = y0, x0, y1
                dxdy = (x1 - x0) / (y1 - y0)
                wind = 1
            else:
                ya, xa, yb = y1, x1, y0
                dxdy = (x0 - x1) / (y0 - y1)
                wind = -1
            edges.append([ya, yb, xa, dxdy, wind])
            if gymin is None or ya < gymin:
                gymin = ya
            if gymax is None or yb > gymax:
                gymax = yb
    return edges, gymin, gymax


def fill_coverage(subpaths, width, height, rule="nonzero", samples=4, h=None):
    """Подпути (`flatten_path` или голые кольца точек) → маска покрытия `array('f')` width×height.

    Все кольца фигуры заливаются ОДНИМ вызовом: покрытие копится по строке через все кольца —
    иначе касающиеся рёбра дали бы шов. Строка y маски — пиксели с центрами y + 0.5."""
    h = _builder_h(h)
    h.stress()
    if rule not in ("nonzero", "evenodd"):
        raise MalformedError("fill: rule nonzero | evenodd")
    if not isinstance(width, int) or not isinstance(height, int) or width < 1 or height < 1:
        raise MalformedError("fill: width and height — integers ≥ 1")
    h.bits_cost(width, 16); h.bits_cost(height, 16)    # §14: стороны маски от вызывающего
    rings = [sp[0] if isinstance(sp, tuple) else sp for sp in subpaths]
    ys = _y_samples(samples, h)
    K = len(ys)
    mask = h.alloc_array("f", width * height)          # §16: кортизол маски ДО выделения
    with h.scope():                                    # рёбра и строки — транзитная память
        edges, gymin, gymax = _fill_edges(rings, h)
        if not edges:
            return mask
        h.stress_amount(len(edges) * K / 16.0)         # K проходов по тем же рёбрам
        y_start = int(_math.floor(gymin)) if gymin > 0 else 0
        y_end = int(_math.ceil(gymax)) if gymax < height else height
        if y_start >= y_end:
            return mask
        h.charge((2 * width + 4) * 32)
        weight = 1.0 / K
        cx0, cxe = 0, width
        acc = [0.0] * (width + 1)                      # доли краевых пикселей
        dif = [0.0] * (width + 2)                      # дельты внутренности (разностный массив)
        bps = []                                       # тронутые столбцы строки (для сброса)
        bps_append = bps.append
        edges.sort(key=lambda e: e[0])
        nedges = len(edges)
        ei = 0
        active = []
        next_row = y_start
        for yy in range(y_start, y_end):
            if yy >= next_row:                         # §22: заряд батчем строк
                h.stress()
                h.stress_amount(_ROW_BATCH * (width + K * len(active)) / 1024.0)
                next_row += _ROW_BATCH
            rx0 = cxe
            rx1 = cx0
            for offset in ys:
                yc = yy + offset
                while ei < nedges and edges[ei][0] <= yc:
                    active.append(edges[ei])
                    ei += 1
                if active:
                    active = [e for e in active if e[1] > yc]
                if not active:
                    continue
                xs = [(e[2] + (yc - e[0]) * e[3], e[4]) for e in active]
                xs.sort()
                mm = len(xs)
                evenodd = rule == "evenodd"
                wind = 0
                k = 0
                while k + 1 < mm:
                    if evenodd:
                        xa = xs[k][0]; xb = xs[k + 1][0]
                        k += 2
                    else:
                        wind += xs[k][1]
                        xa = xs[k][0]; xb = xs[k + 1][0]
                        k += 1
                        if wind == 0:
                            continue
                    if xa != xa or xb != xb:           # NaN (inf гасят зажимы)
                        continue
                    if xa < cx0:
                        xa = cx0
                    if xb > cxe:
                        xb = cxe
                    if xb <= xa:
                        continue
                    ixa = int(xa)
                    ixb = int(xb)
                    if ixa == ixb:
                        acc[ixa] += weight * (xb - xa)
                        bps_append(ixa)
                        hi = ixa + 1
                    else:
                        acc[ixa] += weight * (ixa + 1 - xa)
                        bps_append(ixa)
                        if ixb > ixa + 1:
                            dif[ixa + 1] += weight
                            dif[ixb] -= weight
                            bps_append(ixa + 1)
                        if ixb < cxe:
                            acc[ixb] += weight * (xb - ixb)
                            hi = ixb + 1
                        else:
                            hi = ixb
                        bps_append(ixb)
                    if ixa < rx0:
                        rx0 = ixa
                    if hi > rx1:
                        rx1 = hi
            if rx1 > rx0:
                run = 0.0
                row = yy * width
                for x in range(rx0, rx1):
                    run += dif[x]
                    c = acc[x] + run
                    if c > _COV_EPS:
                        mask[row + x] = 1.0 if c >= _COV_FULL else c
                for x in bps:                          # сброс только тронутого
                    acc[x] = 0.0
                    dif[x] = 0.0
            del bps[:]
    return mask
