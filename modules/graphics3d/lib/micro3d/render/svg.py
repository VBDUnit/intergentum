# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.svg — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from .progress import (ProgressWatch, surfacing)
from ..core.errors import (MalformedError, UnsupportedError)
from ..core.linalg import (Vec3, _mat4_mul)
from .camera import (camera_matrices, ortho_toward, resolve_camera)
from .raster import (_collect_line_segments, _project_world)
from .overlay import (_collect_mesh_edges)
from .renderer import (ProjectionRenderer, Renderer)


# ─────────────────────────────────────────────────────────────────────────────
# SVG-РЕНДЕРЕР (PLAN §10⅐/§10¾-bis, TD-3): ВЕКТОРНЫЙ вывод ЛИНИЙ (wireframe /
#   hidden-line). Не растр — текст <svg> с <line>/<path>. Бесконечное разрешение,
#   CAD-экспорт, VLM-бонус (SVG как ТЕКСТ). Источник рёбер — тот же object-space
#   (§10¾). hidden-line: семплинг depth-канала вдоль отрезка → видимые части вектором.
# ─────────────────────────────────────────────────────────────────────────────

def _merge_polylines2d(segs, join_tol=1e-9, width_tol=0.01):
    """
    Постпроцесс 2D-полуфабриката (§10¾-bis): склеивает отрезки в полилинии по СОВПАДЕНИЮ
    КОНЦОВ в ЭКРАННЫХ координатах. Про 3D-источник не знает. Простой случай без ветвлений:
    цепочка идёт через точки СТЕПЕНИ 2 (ровно два отрезка сходятся); на свободном конце
    (степень 1) или узле (степень ≥3) — обрыв. Замкнутые кольца (все точки степени 2) —
    отдельным проходом.
      segs: список (x1, y1, d1, x2, y2, d2, thick) — depth концов хранится (на будущее).
      join_tol — порог совпадения концов в 2D (микроскопический, НЕ привязан к разрешению).
      width_tol — относительный допуск толщины (0.01 = 1%): склеиваем, если толщины близки.
    Возвращает список (points, thick, closed), points = [(x, y, depth), ...].
    """
    n = len(segs)
    if n == 0:
        return []
    q = 1.0 / join_tol
    def key(x, y):
        return (int(round(x * q)), int(round(y * q)))
    # формат сегмента: (x1, y1, d1, x2, y2, d2, thick) — индексы 0..6
    kc = []                                    # (ключ конца A, ключ конца B) на сегмент
    endsat = {}                                # ключ точки → [индексы сегментов]
    for i, s in enumerate(segs):
        ka = key(s[0], s[1]); kb = key(s[3], s[4])
        kc.append((ka, kb))
        endsat.setdefault(ka, []).append(i)
        endsat.setdefault(kb, []).append(i)
    used = [False] * n

    def wclose(t1, t2):
        m = max(abs(t1), abs(t2), 1e-12)
        return abs(t1 - t2) / m <= width_tol

    def build(i0, startk):
        s0 = segs[i0]; ka, kb = kc[i0]
        A = (s0[0], s0[1], s0[2]); B = (s0[3], s0[4], s0[5])
        if startk == ka:
            pts = [A, B]; nextk = kb
        else:
            pts = [B, A]; nextk = ka
        thicks = [s0[6]]
        used[i0] = True
        curk = nextk
        while True:
            lst = endsat.get(curk, ())
            if len(lst) != 2:                  # свободный конец / узел (степень ≠2) → обрыв
                break
            cand = [j for j in lst if not used[j]]
            if not cand:
                break
            j = cand[0]
            if not wclose(thicks[-1], segs[j][6]):
                break
            sj = segs[j]; ja, jb = kc[j]
            if curk == ja:                     # идём A→B
                pts.append((sj[3], sj[4], sj[5])); nextk = jb
            else:                              # идём B→A
                pts.append((sj[0], sj[1], sj[2])); nextk = ja
            thicks.append(sj[6]); used[j] = True; curk = nextk
        return pts, sum(thicks) / len(thicks)

    out = []
    # 1) цепочки от ТЕРМИНАЛОВ (степень ≠2: свободные концы И узлы-развилки).
    #    Открытая цепочка между двумя узлами не имеет концов степени 1 — стартуем и с узлов,
    #    по каждому инцидентному сегменту, идём через точки степени 2 до следующего терминала.
    for k, lst in endsat.items():
        if len(lst) == 2:
            continue                            # не терминал (гладкое продолжение)
        for i in lst:
            if not used[i]:
                pts, t = build(i, k)
                out.append((pts, t, False))
    # 2) замкнутые кольца (оставшиеся — все точки степени 2, терминалов нет)
    for i in range(n):
        if used[i]:
            continue
        pts, t = build(i, kc[i][0])
        closed = len(pts) > 2 and key(pts[0][0], pts[0][1]) == key(pts[-1][0], pts[-1][1])
        out.append((pts, t, closed))
    return out


def _fit_beziers(pts, closed, error_tol=1.5, corner_tol_deg=18.0):
    """
    Подгонка кубических Безье под полилинию (§10¾-bis, Schneider 1990, Graphics Gems).
    Про 3D не знает — чистый 2D. Возвращает список команд пути:
      ('M', x, y) | ('L', x, y) | ('C', c1x,c1y, c2x,c2y, x,y)
    Логика:
      • разбиваем полилинию по ОСТРЫМ углам (поворот > corner_tol → узел, кривую НЕ тянем
        сквозь угол — острота сохраняется). Угол через atan2 (без перескока).
      • гладкий участок между углами: если он почти-прямой (2 точки или крошечное отклонение)
        → 'L' (прямую НЕ гнём). Иначе → рекурсивная подгонка кубической Безье по ошибке.
    error_tol — макс. отклонение кривой от точек (в пикселях); corner_tol_deg — порог угла-узла.
    """
    P = [(p[0], p[1]) for p in pts]
    if closed and len(P) > 1 and P[0] == P[-1]:
        P = P[:-1]                              # кольцо без дубля
    n = len(P)
    if n < 2:
        return []

    def sub(a, b): return (a[0]-b[0], a[1]-b[1])
    def add(a, b): return (a[0]+b[0], a[1]+b[1])
    def mul(a, s): return (a[0]*s, a[1]*s)
    def dot(a, b): return a[0]*b[0] + a[1]*b[1]
    def norm(a):
        l = math.hypot(a[0], a[1])
        return (a[0]/l, a[1]/l) if l > 1e-12 else (0.0, 0.0)

    def turn(a, b, c):                           # поворот в b, градусы (atan2, без перескока)
        d1 = math.atan2(b[1]-a[1], b[0]-a[0]); d2 = math.atan2(c[1]-b[1], c[0]-b[0])
        t = math.degrees(d2 - d1)
        while t > 180.0: t -= 360.0
        while t <= -180.0: t += 360.0
        return t

    # 1) точки-углы (узлы): где поворот превышает порог → разбиваем участок
    idxs = list(range(n))
    if closed:
        seq = idxs + [0]                        # замкнуто: проверяем все вершины по кругу
    corners = set()
    rng = range(n) if closed else range(1, n-1)
    for i in rng:
        a = P[(i-1) % n]; b = P[i]; c = P[(i+1) % n]
        if abs(turn(a, b, c)) > corner_tol_deg:
            corners.add(i)

    # 2) сегментация на гладкие участки (списки индексов) между узлами/концами
    segments = []
    if closed and not corners:
        half = n // 2                           # замкнутый без углов → две дуги (иначе концы
        segments.append(list(range(0, half+1)))  # цикла совпадут → вырожденная подгонка)
        segments.append(list(range(half, n)) + [0])
    elif closed:
        cs = sorted(corners)
        for k in range(len(cs)):
            a = cs[k]; b = cs[(k+1) % len(cs)]
            seg = []
            i = a
            while True:
                seg.append(i)
                if i == b: break
                i = (i+1) % n
            segments.append(seg)
    else:
        breaks = [0] + sorted(corners) + [n-1]
        for k in range(len(breaks)-1):
            a = breaks[k]; b = breaks[k+1]
            segments.append(list(range(a, b+1)))

    # 3) подгонка каждого участка
    cmds = [('M', P[0][0], P[0][1])]

    def fit_cubic(ptsg, tHat1, tHat2, out):
        """Рекурсивно подогнать кубическую Безье под ptsg (Schneider)."""
        if len(ptsg) == 2:
            out.append(('L', ptsg[1][0], ptsg[1][1])); return
        p0 = ptsg[0]; pl = ptsg[-1]
        # ограничение дуги ПЕРВЫМ: кубическая точна лишь до ~90°; длинную дугу дробим,
        # НЕ давая проверке прямизны спрямить кусок кривой раньше времени
        total_turn = 0.0
        for i in range(1, len(ptsg)-1):
            total_turn += abs(turn(ptsg[i-1], ptsg[i], ptsg[i+1]))
        if total_turn > 45.0 and len(ptsg) >= 4:
            sp = len(ptsg) // 2
            ct = norm(sub(ptsg[sp-1], ptsg[sp+1]))
            fit_cubic(ptsg[:sp+1], tHat1, ct, out)
            fit_cubic(ptsg[sp:], mul(ct, -1.0), tHat2, out)
            return
        # прямизна: спрямляем в L только ДЛИННЫЙ почти-прямой кусок (реальное ребро),
        # но НЕ короткие почти-прямые участки дуги (иначе плоские вставки ломают гладкость)
        chord = sub(pl, p0); clen = math.hypot(*chord)
        if clen > 1e-9 and total_turn < 8.0:    # почти нет кривизны на всём куске → прямая
            cnx = chord[0]/clen; cny = chord[1]/clen
            maxd = 0.0
            for p in ptsg[1:-1]:
                v = sub(p, p0)
                perp = abs(v[0]*cny - v[1]*cnx)   # перпенд. расстояние до хорды
                if perp > maxd: maxd = perp
            if maxd < error_tol:
                out.append(('L', pl[0], pl[1])); return
        u = [0.0]
        for i in range(1, len(ptsg)):
            u.append(u[-1] + math.hypot(*sub(ptsg[i], ptsg[i-1])))
        total = u[-1] or 1.0
        u = [x/total for x in u]
        # наименьшие квадраты для контрольных точек (при фикс. концах и касательных)
        def B0(t): return (1-t)**3
        def B1(t): return 3*t*(1-t)**2
        def B2(t): return 3*t*t*(1-t)
        def B3(t): return t**3
        c00=c01=c11=x0=x1=0.0
        p0=ptsg[0]; p3=ptsg[-1]
        for i in range(len(ptsg)):
            a1=mul(tHat1, B1(u[i])); a2=mul(tHat2, B2(u[i]))
            c00+=dot(a1,a1); c01+=dot(a1,a2); c11+=dot(a2,a2)
            tmp=sub(ptsg[i], add(mul(p0,B0(u[i])+B1(u[i])), mul(p3,B2(u[i])+B3(u[i]))))
            x0+=dot(a1,tmp); x1+=dot(a2,tmp)
        det = c00*c11 - c01*c01
        if abs(det) > 1e-12:
            alpha1 = (c11*x0 - c01*x1)/det; alpha2 = (c00*x1 - c01*x0)/det
        else:
            alpha1 = alpha2 = 0.0
        seg_len = math.hypot(*sub(p3, p0))
        if alpha1 < 1e-6 or alpha2 < 1e-6:      # вырожденно → хорда/3 (эвристика Schneider)
            alpha1 = alpha2 = seg_len/3.0
        c1 = add(p0, mul(tHat1, alpha1)); c2 = add(p3, mul(tHat2, alpha2))
        # макс. ошибка
        maxerr = 0.0; split = len(ptsg)//2
        for i in range(1, len(ptsg)-1):
            t = u[i]; mt = 1-t
            bp = add(add(mul(p0, mt**3), mul(c1, 3*mt*mt*t)),
                     add(mul(c2, 3*mt*t*t), mul(p3, t**3)))
            e = dot(sub(bp, ptsg[i]), sub(bp, ptsg[i]))
            if e > maxerr: maxerr = e; split = i
        if maxerr < error_tol*error_tol:
            out.append(('C', c1[0], c1[1], c2[0], c2[1], p3[0], p3[1])); return
        # разбить в точке макс. ошибки, касательная в стыке — по соседям
        centreT = norm(sub(ptsg[split-1], ptsg[split+1]))
        fit_cubic(ptsg[:split+1], tHat1, centreT, out)
        fit_cubic(ptsg[split:], mul(centreT, -1.0), tHat2, out)

    for seg in segments:
        gp = [P[i] for i in seg]
        if len(gp) < 2:
            continue
        # касательные на концах участка (по соседним точкам)
        tHat1 = norm(sub(gp[1], gp[0]))
        tHat2 = norm(sub(gp[-2], gp[-1]))
        fit_cubic(gp, tHat1, tHat2, cmds)
    if closed:
        cmds.append(('Z',))
    return cmds


def _simplify_polyline(pts, closed, collinear_tol_deg=2.0):
    """
    Прореживание полилинии (§10¾-bis): удаляет вершины, лежащие почти на прямой между
    соседями (угол при вершине в диапазоне 180 ± collinear_tol). Про 3D не знает.
      • Угол считается через atan2 (без перескока 350↔5): берём направления ВХОД (prev→cur)
        и ВЫХОД (cur→next), угол поворота = разница их направлений, свёрнутая в (-180,180].
        Почти-прямая → поворот ≈ 0 → удаляем. Острый угол (большой поворот) → узел, оставляем.
      • closed=True — замкнутый контур: первая/последняя вершина тоже проверяются по кругу.
      • depth удаляемой вершины просто выбрасывается (у соседей не меняется).
    Один проход с продолжением от предыдущей точки (ловит цепочки коллинеарных за раз).
    """
    # дроп СОВСЕМ вырожденных: подряд идущие совпадающие точки (сегмент < 1e-10 в 2D)
    if len(pts) >= 2:
        dd = [pts[0]]
        for p in pts[1:]:
            q = dd[-1]
            if (p[0]-q[0])*(p[0]-q[0]) + (p[1]-q[1])*(p[1]-q[1]) >= 1e-20:
                dd.append(p)
        pts = dd
    n = len(pts)
    if n < 3:
        return pts
    tol = collinear_tol_deg
    # для замкнутого контура последняя точка дублирует первую — работаем по «кольцу» без дубля
    ring = pts[:-1] if (closed and n > 1 and pts[0][:2] == pts[-1][:2]) else pts
    m = len(ring)
    if m < 3:
        return pts

    def turn_deg(a, b, c):
        # угол поворота в вершине b (0 = прямая, ±180 = разворот). atan2, без перескока.
        d1 = math.atan2(b[1] - a[1], b[0] - a[0])   # направление входа
        d2 = math.atan2(c[1] - b[1], c[0] - b[0])   # направление выхода
        t = math.degrees(d2 - d1)
        while t > 180.0: t -= 360.0
        while t <= -180.0: t += 360.0
        return t

    keep = [True] * m
    if closed:
        # каждая вершина имеет соседей по кольцу; при удалении prev не двигаем
        prev = m - 1
        i = 0
        count = 0
        while count < m:
            a = ring[prev]; b = ring[i]; c = ring[(i + 1) % m]
            if abs(turn_deg(a, b, c)) <= tol:
                keep[i] = False
                # prev остаётся, следующий сосед — дальше
            else:
                prev = i
            i = (i + 1) % m
            count += 1
        out = [ring[k] for k in range(m) if keep[k]]
        if len(out) < 2:
            return pts
        out.append(out[0])                      # замкнуть обратно
        return out
    else:
        # открытая: концы всегда сохраняем, гоним внутренние
        out = [ring[0]]
        prev = 0
        for i in range(1, m - 1):
            a = ring[prev]; b = ring[i]; c = ring[i + 1]
            if abs(turn_deg(a, b, c)) <= tol:
                continue                        # коллинеарна → выкинуть, prev не двигаем
            out.append(ring[i]); prev = i
        out.append(ring[m - 1])
        return out


def _svg_visible_spans(x0, y0, z0, x1, y1, z1, dep, W, H, bias, soft=True, gap=2):
    """
    Разбить экранный отрезок на ВИДИМЫЕ интервалы по depth-буферу (hidden-line).
    ndc_z аффинен по экрану → интерполируется линейно.
    soft=True (по умолчанию): «прощающая» окрестность 3×3 с отступом `gap` пикселей —
    точка ВИДИМА, если хоть один семпл окрестности показывает фон (inf) ИЛИ линию не за
    поверхностью (zc<=d+bias). Рвём только там, где ВСЯ окрестность — чужая геометрия ближе.
    Убирает «пунктир» на силуэтах (там рядом всегда есть фон/край). Отступ gap>1 — чтобы
    семплы не задевали саму грань линии. soft=False — старое поведение (1 пиксель, точнее,
    но пунктирит силуэт).
    """
    dx = x1 - x0; dy = y1 - y0
    length = math.sqrt(dx*dx + dy*dy)
    steps = max(2, int(length) + 1)
    INF = float("inf")
    offs = (-gap, 0, gap) if soft else (0,)
    spans = []
    run_start = None
    prev_vis = False
    for k in range(steps + 1):
        t = k / steps
        px = x0 + dx*t; py = y0 + dy*t
        zc = z0 + (z1 - z0)*t
        ix = int(px); iy = int(py)
        vis = False
        for oy in offs:
            jy = iy + oy
            for ox in offs:
                jx = ix + ox
                if jx < 0 or jx >= W or jy < 0 or jy >= H:
                    vis = True; break           # край кадра рядом → не заслонено
                d = dep[jy*W + jx]
                if d == INF or zc <= d + bias:  # фон ИЛИ линия перед/на поверхности
                    vis = True; break
            if vis:
                break
        if vis and not prev_vis:
            run_start = t
        elif not vis and prev_vis:
            spans.append((run_start, t))
            run_start = None
        prev_vis = vis
    if prev_vis and run_start is not None:
        spans.append((run_start, 1.0))
    return spans


class SVGRenderer(Renderer):
    """
    Векторный рендерер ЛИНИЙ (§10¾-bis). render_svg(...) → строка <svg>.
    edges: all|hard|silhouette|feature (object-space рёбра) + линии LineSet.
    hidden_line=True — убрать скрытые части (семплинг depth). depth_width=True —
    линии ближе к камере чуть толще (по умолчанию выкл).
    """
    name = "svg"

    def render(self, scene, camera_node=None, width=400, height=300, *a, **kw):
        """Растрового кадра SVG-рендерер не рисует: его вход — `render_svg(...)` (строка `<svg>`).
        Общий `Renderer.render` отказывает здесь сразу и понятно, до работы."""
        raise UnsupportedError("SVGRenderer draws vectors, it has no raster frame: use render_svg(scene, camera_node, width, "
                               "height, …) — it returns an <svg> string",
                               code="SVG_NO_RASTER", hint="m.render_svg(...) or SVGRenderer().render_svg(...)")

    def render_svg(self, scene, camera_node=None, width=800, height=600,
                   edges="feature", hard_angle=30.0, stroke="#000000", stroke_width=1.0,
                   background=None, hidden_line=False, hidden_bias=0.004,
                   hidden_soft=True, hidden_soft_gap=2,
                   depth_width=False, depth_width_amount=0.6, precision=1,
                   merge_polylines=True, join_tol=1e-9, join_width_tol=0.15,
                   simplify=True, simplify_tol=2.0,
                   curves=True, curve_tol=1.5, curve_corner_deg=30.0, on_progress=None,
                   progress_every=None):
        """Кадр линиями → строка `<svg>`. `on_progress(доля, ход)` — наблюдатель хода по этапам
        (рёбра, глубина, проекция, толщина, сборка; `ход.frame()` — None: вектор собирается в конце),
        ТЗ_ПРОГРЕСС; по умолчанию выключен."""
        w = max(1, int(width)); ht = max(1, int(height))
        prog = ProgressWatch(on_progress, progress_every) if on_progress is not None else None
        tick = (lambda k: prog.step(k, 5, "stages")) if prog is not None else (lambda k: None)
        with scene._process(log_px=w * ht), surfacing():
            h = scene.h
            aspect = w / float(ht)
            cam = resolve_camera(scene, camera_node, aspect)    # умолчания неявны (АРХ_СВЕТ_КАМЕРЫ §4)
            view, proj = camera_matrices(cam, aspect)
            pv = _mat4_mul(proj, view)
            cam_pos = Vec3(*cam.world_matrix().transform_point(0.0, 0.0, 0.0))

            # hidden_line: False | True/"depth" (семплинг, точный, пунктир на силуэтах) |
            #              "backface" (object-space cull, РОВНЫЕ линии, для выпуклых тел)
            backface = (hidden_line == "backface")
            depth_hide = bool(hidden_line) and not backface

            # источник отрезков: рёбра мешей (object-space) + линии LineSet
            segs = []
            if edges is not None:
                if edges not in ("all", "hard", "silhouette", "feature"):
                    raise MalformedError("edges: all|hard|silhouette|feature (or None)")
                segs.extend(_collect_mesh_edges(scene, h, (0.0, 0.0, 0.0), mode=edges,
                                                hard_angle_deg=hard_angle, cam_pos=cam_pos,
                                                front_facing_only=backface, toward=ortho_toward(pv)))
            segs.extend(_collect_line_segments(scene, h))
            tick(1)

            # depth-буфер только для семплинг-режима
            dep = None
            if depth_hide:
                gb = ProjectionRenderer().render(scene, camera_node=cam, width=w, height=ht,
                                                 shading="flat", channels=["depth"])
                dep = gb["depth"]
            tick(2)

            fmt = "%." + str(int(precision)) + "f"
            h.stress()
            h.stress_amount(len(segs)   / 256.0)

            # 1) проекция → сырые под-отрезки (x0,y0,z0, x1,y1,z1) + zmid для нормировки
            zmin = None; zmax = None
            raw = []
            for s in segs:
                pa = _project_world(pv, s[0], s[1], s[2], w, ht)
                pb = _project_world(pv, s[3], s[4], s[5], w, ht)
                if pa is None or pb is None:
                    continue
                x0, y0, z0 = pa; x1, y1, z1 = pb
                if depth_hide:
                    for (t0, t1) in _svg_visible_spans(x0, y0, z0, x1, y1, z1, dep, w, ht,
                                                       hidden_bias, soft=hidden_soft,
                                                       gap=hidden_soft_gap):
                        ax = x0 + (x1-x0)*t0; ay = y0 + (y1-y0)*t0; az = z0 + (z1-z0)*t0
                        bx = x0 + (x1-x0)*t1; by = y0 + (y1-y0)*t1; bz = z0 + (z1-z0)*t1
                        zm = 0.5*(az+bz)
                        if zmin is None or zm < zmin: zmin = zm
                        if zmax is None or zm > zmax: zmax = zm
                        raw.append((ax, ay, az, bx, by, bz, zm))
                else:                                   # backface / без hidden — целые отрезки
                    zm = 0.5*(z0+z1)
                    if zmin is None or zm < zmin: zmin = zm
                    if zmax is None or zm > zmax: zmax = zm
                    raw.append((x0, y0, z0, x1, y1, z1, zm))

            tick(3)
            # 2) толщина на сегмент → 2D-полуфабрикат (x1,y1,d1, x2,y2,d2, thick)
            #    вырожденные (нулевая 2D-длина — рёбра полюсов, схлопнутые проекцией) отсекаем:
            #    они дают точки-призраки в SVG (VLM их видит как «артефакты экспорта»).
            zrange = (zmax - zmin) if (zmax is not None and zmax > zmin) else 1.0
            segs2d = []
            for (ax, ay, az, bx, by, bz, zm) in raw:
                if (bx - ax) * (bx - ax) + (by - ay) * (by - ay) < 1e-12:
                    continue                            # вырожденный отрезок → мусор
                if depth_width:
                    norm = (zm - zmin) / zrange         # 0 близко .. 1 далеко
                    thick = stroke_width * (1.0 + depth_width_amount * (1.0 - norm))
                else:
                    thick = stroke_width
                segs2d.append((ax, ay, az, bx, by, bz, thick))

            tick(4)
            # ── сборка SVG ──
            out = []
            out.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                       'viewBox="0 0 %d %d">' % (w, ht, w, ht))
            if background is not None:
                out.append('<rect width="%d" height="%d" fill="%s"/>' % (w, ht, background))

            pfmt = fmt + "," + fmt
            if merge_polylines:
                # склейка отрезков в полилинии по 2D-концам (§10¾-bis)
                polys = _merge_polylines2d(segs2d, join_tol=join_tol, width_tol=join_width_tol)
                for (pts, thick, closed) in polys:
                    if simplify:                # прореживание почти-прямых вершин (угловое)
                        pts = _simplify_polyline(pts, closed, collinear_tol_deg=simplify_tol)
                    if curves:                  # подгонка Безье → <path> (§10¾-bis, Schneider)
                        cmds = _fit_beziers(pts, closed, error_tol=curve_tol,
                                            corner_tol_deg=curve_corner_deg)
                        if not cmds:
                            continue
                        d = []
                        for cm in cmds:
                            if cm[0] == 'M':   d.append(("M" + pfmt) % (cm[1], cm[2]))
                            elif cm[0] == 'L': d.append(("L" + pfmt) % (cm[1], cm[2]))
                            elif cm[0] == 'C':
                                d.append(("C" + pfmt + " " + pfmt + " " + pfmt)
                                         % (cm[1], cm[2], cm[3], cm[4], cm[5], cm[6]))
                            elif cm[0] == 'Z': d.append("Z")
                        out.append(('<path d="%s" fill="none" stroke="%s" stroke-width="' + fmt +
                                    '" stroke-linejoin="round" stroke-linecap="round"/>')
                                   % (" ".join(d), stroke, thick))
                    else:
                        coords = " ".join((pfmt % (p[0], p[1])) for p in pts)
                        tag = "polygon" if closed else "polyline"
                        out.append(('<%s points="%s" fill="none" stroke="%s" stroke-width="' + fmt +
                                    '" stroke-linejoin="round" stroke-linecap="round"/>')
                                   % (tag, coords, stroke, thick))
            elif depth_width:
                # без склейки, индивидуальная толщина → <line> поэлементно
                for (ax, ay, az, bx, by, bz, thick) in segs2d:
                    out.append(('<line x1="' + fmt + '" y1="' + fmt + '" x2="' + fmt +
                                '" y2="' + fmt + '" stroke="%s" stroke-width="' + fmt +
                                '" stroke-linecap="round"/>')
                               % (ax, ay, bx, by, stroke, thick))
            else:
                # без склейки, единая толщина → один <path>
                d = []
                for (ax, ay, az, bx, by, bz, thick) in segs2d:
                    d.append(("M" + fmt + " " + fmt + "L" + fmt + " " + fmt) % (ax, ay, bx, by))
                if d:
                    out.append('<path d="%s" stroke="%s" stroke-width="%s" fill="none" '
                               'stroke-linecap="round"/>' % (" ".join(d), stroke,
                                                             (fmt % stroke_width)))
            out.append('</svg>')
            tick(5)
            return "\n".join(out)
