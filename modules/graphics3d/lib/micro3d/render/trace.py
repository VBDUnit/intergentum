# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.trace — трассировка луча по BVH пакета: ОДНО определение для ядра рейкаста, пикинга и
видимости источника (тени) во всех растровых рендерерах (АРХ_СВЕТ_КАМЕРЫ §3, §3.1).

Пересечение луча с треугольником; обход BVH — ближайшее (рейкаст, пикинг) и ЛЮБОЕ с ранним выходом
(тень) с пропуском треугольников узлов, не отбрасывающих тень от этой лампы. `ShadowTest` — данные
теней задания: BVH, относительное смещение ε (1e-5 габарита) и «бесконечность» (4 габарита).
Сам BVH и его постройка фазами пула — `render.raycast` (место `bvh`). Без заряда: батчит вызывающий.
"""
import math

from ..core.errors import MalformedError
from ..scene.lights import R2_A1, R2_A2, _basis, hash32, r2_shift

_INF = float("inf")
#: смещение начала луча тени — доля диагонали габарита пакета (не абсолютное: сцены от мм до км)
SHADOW_EPS = 1e-5
#: «бесконечность» луча к направленному источнику и небу — диагоналей габарита
SHADOW_FAR = 4.0


def _ray_tri(ox, oy, oz, dx, dy, dz, ax, ay, az, bx, by, bz, cx, cy, cz):
    """Möller-Trumbore (public domain). → (t, u, v) или None."""
    e1x = bx-ax; e1y = by-ay; e1z = bz-az
    e2x = cx-ax; e2y = cy-ay; e2z = cz-az
    px = dy*e2z - dz*e2y; py = dz*e2x - dx*e2z; pz = dx*e2y - dy*e2x
    det = e1x*px + e1y*py + e1z*pz
    if -1e-12 < det < 1e-12:
        return None
    inv = 1.0/det
    tx = ox-ax; ty = oy-ay; tz = oz-az
    u = (tx*px + ty*py + tz*pz)*inv
    if u < 0.0 or u > 1.0:
        return None
    qx = ty*e1z - tz*e1y; qy = tz*e1x - tx*e1z; qz = tx*e1y - ty*e1x
    v = (dx*qx + dy*qy + dz*qz)*inv
    if v < 0.0 or u+v > 1.0:
        return None
    t = (e2x*qx + e2y*qy + e2z*qz)*inv
    if t > 1e-7:
        return (t, u, v)
    return None


def _raycast_bvh(bvh, ox, oy, oz, dx, dy, dz, tmax, cut=None, seed=0):
    """Ближайшее пересечение. → (t, tri, u, v) или None; u, v — барицентрики вершин 1 и 2.
    `cut` — прозрачность материалов (`render.cutout.Cutout`, АРХ_РЕНДЕРЕРЫ §6.1): ближайшее
    СУЩЕСТВУЮЩЕЕ — фильтр приёма в обходе, `seed` — зерно сэмпла. Без заряда (батчит вызывающий)."""
    idx = 1.0/dx if dx != 0.0 else 1e30
    idy = 1.0/dy if dy != 0.0 else 1e30
    idz = 1.0/dz if dz != 0.0 else 1e30
    nodes = bvh.node_tuples(); perm = bvh.perm
    tv = bvh.tv
    best_t = tmax; best_tri = -1; best_u = 0.0; best_v = 0.0
    stack = [0]
    while stack:
        minx, miny, minz, maxx, maxy, maxz, left, right, start, count = nodes[stack.pop()]
        # слэб-тест AABB
        t1 = (minx-ox)*idx; t2 = (maxx-ox)*idx
        tmin = t1 if t1 < t2 else t2; tmxx = t1 if t1 > t2 else t2
        t1 = (miny-oy)*idy; t2 = (maxy-oy)*idy
        lo = t1 if t1 < t2 else t2; hi = t1 if t1 > t2 else t2
        if lo > tmin: tmin = lo
        if hi < tmxx: tmxx = hi
        t1 = (minz-oz)*idz; t2 = (maxz-oz)*idz
        lo = t1 if t1 < t2 else t2; hi = t1 if t1 > t2 else t2
        if lo > tmin: tmin = lo
        if hi < tmxx: tmxx = hi
        if tmxx < (tmin if tmin > 0.0 else 0.0) or tmin > best_t:
            continue
        if left == -1:                                 # лист
            for i in range(start, start + count):
                tri = perm[i]; k = tri*9
                r = _ray_tri(ox, oy, oz, dx, dy, dz,
                             tv[k], tv[k+1], tv[k+2],
                             tv[k+3], tv[k+4], tv[k+5],
                             tv[k+6], tv[k+7], tv[k+8])
                if r is not None and r[0] < best_t:
                    if cut is not None and not cut.exists(tri, r[1], r[2], seed):
                        continue
                    best_t = r[0]; best_tri = tri; best_u = r[1]; best_v = r[2]
        else:
            stack.append(left); stack.append(right)
    if best_tri < 0:
        return None
    return (best_t, best_tri, best_u, best_v)


def _occluded_bvh(bvh, ox, oy, oz, dx, dy, dz, tmax, no_cast=None, only=None, skip=None, cut=None,
                  seed=0):
    """ЛЮБОЕ пересечение луча на (0, tmax) — тень: ранний выход, порядок обхода на ответ не влияет
    (булево — кадр бит-в-бит при любом разбиении). Пропуск треугольников узлов пакета: не
    отбрасывающих тень (`no_cast`) и вне связи лампы (`only` — только эти отбрасывают, `skip` — эти
    не отбрасывают: связь — и свет, и тень, как «Both» у Макса). `cut` — прозрачность материалов:
    несуществующий фрагмент (вырез MASK, BLEND по зерну луча `seed`) тень не отбрасывает."""
    if bvh.tri_count == 0:
        return False
    idx = 1.0/dx if dx != 0.0 else 1e30
    idy = 1.0/dy if dy != 0.0 else 1e30
    idz = 1.0/dz if dz != 0.0 else 1e30
    nodes = bvh.node_tuples(); perm = bvh.perm
    tv = bvh.tv; tn = bvh.tri_node
    filt = no_cast is not None or only is not None or skip is not None
    stack = [0]
    while stack:
        minx, miny, minz, maxx, maxy, maxz, left, right, start, count = nodes[stack.pop()]
        t1 = (minx-ox)*idx; t2 = (maxx-ox)*idx
        tmin = t1 if t1 < t2 else t2; tmxx = t1 if t1 > t2 else t2
        t1 = (miny-oy)*idy; t2 = (maxy-oy)*idy
        lo = t1 if t1 < t2 else t2; hi = t1 if t1 > t2 else t2
        if lo > tmin: tmin = lo
        if hi < tmxx: tmxx = hi
        t1 = (minz-oz)*idz; t2 = (maxz-oz)*idz
        lo = t1 if t1 < t2 else t2; hi = t1 if t1 > t2 else t2
        if lo > tmin: tmin = lo
        if hi < tmxx: tmxx = hi
        if tmxx < (tmin if tmin > 0.0 else 0.0) or tmin > tmax:
            continue
        if left == -1:
            for i in range(start, start + count):
                tri = perm[i]
                if filt:
                    ni = tn[tri]
                    if ((no_cast is not None and ni in no_cast) or (only is not None and ni not in only)
                            or (skip is not None and ni in skip)):
                        continue
                k = tri*9
                r = _ray_tri(ox, oy, oz, dx, dy, dz,
                             tv[k], tv[k+1], tv[k+2],
                             tv[k+3], tv[k+4], tv[k+5],
                             tv[k+6], tv[k+7], tv[k+8])
                if r is not None and r[0] < tmax:
                    if cut is not None and not cut.exists_shadow(tri, r[1], r[2], seed, dx, dy, dz):
                        continue
                    return True
        else:
            stack.append(left); stack.append(right)
    return False


class ShadowTest:
    """Видимость источника из точки поверхности — одна на все растровые рендереры (АРХ §3).
    Picklable (BVH — по своим правилам, массивы — плоскости пакета)."""
    __slots__ = ("bvh", "eps", "far", "no_cast", "no_receive", "cut", "stochastic")

    def __init__(self, bvh, bbox, no_cast=None, no_receive=None, cut=None):
        """`cut` — прозрачность материалов пакета (`pkg.cut`, АРХ_РЕНДЕРЕРЫ §6.1); `stochastic` —
        у теней есть BLEND: лучу нужно своё зерно."""
        self.bvh = bvh
        self.cut = cut
        self.stochastic = cut is not None and cut.stochastic
        diag = 1.0
        if bbox is not None and all(abs(c) != _INF for c in bbox):      # пустой габарит — (inf, −inf)
            diag = math.sqrt(sum((bbox[k + 3] - bbox[k]) ** 2 for k in range(3))) or 1.0
        self.eps = SHADOW_EPS * diag
        self.far = SHADOW_FAR * diag
        self.no_cast = no_cast
        self.no_receive = no_receive

    def receives(self, obj):
        return self.no_receive is None or obj not in self.no_receive

    def visible(self, px, py, pz, gx, gy, gz, lx, ly, lz, dist, rec, seed=0):
        """Виден ли источник из точки p по единичному направлению l на расстоянии `dist` (∞ —
        направленный, небо). Начало — p + ε·g на сторону лампы (g — геометрическая нормаль).
        `seed` — зерно луча (`render.cutout.shadow_seed`; нужно только при `stochastic`)."""
        e = self.eps if gx * lx + gy * ly + gz * lz >= 0.0 else -self.eps
        ox = px + gx * e; oy = py + gy * e; oz = pz + gz * e
        if dist == _INF:
            tmax = self.far
        else:
            # цель — ТОЧКА (p + l·dist): из сдвинутого начала луч целится в неё саму, а не параллельно
            # мимо на ε (у цели на геометрии — светящийся меш, АРХ_РЕНДЕРЕРЫ §7.1 — параллельный
            # сдвиг на скользящих углах входил в тот же меш раньше цели); конец — не доходя ε
            qx = px + lx * dist - ox; qy = py + ly * dist - oy; qz = pz + lz * dist - oz
            d = math.sqrt(qx * qx + qy * qy + qz * qz)
            if d == 0.0:
                return True
            lx = qx / d; ly = qy / d; lz = qz / d
            tmax = d - self.eps
        if tmax <= 0.0:
            return True
        return not _occluded_bvh(self.bvh, ox, oy, oz, lx, ly, lz, tmax, self.no_cast, rec.only, rec.skip,
                                 self.cut, seed)


#: номер «лампы» сдвига R2 лучей AO (`r2_shift`) — общий с рендерером GPU
AO_SALT = 0x5A0


class AOTest:
    """Доля открытой полусферы точки (элемент `ao`, АРХ_ПОСТПРОЦЕСС §5): косинусные лучи длины
    `radius` вокруг нормали к зрителю, последовательность R2 со сдвигом от зерна сэмпла; заслон —
    любым треугольником BVH пакета (прозрачность MASK/BLEND — как у теней). Picklable."""
    __slots__ = ("bvh", "eps", "radius", "samples", "cut")

    def __init__(self, bvh, bbox, radius, samples, cut=None):
        diag = 1.0
        if bbox is not None and all(abs(c) != _INF for c in bbox):
            diag = math.sqrt(sum((bbox[k + 3] - bbox[k]) ** 2 for k in range(3))) or 1.0
        self.bvh = bvh
        self.eps = SHADOW_EPS * diag
        self.radius = radius if radius is not None else 0.1 * diag
        self.samples = samples
        self.cut = cut

    def open_fraction(self, px, py, pz, gx, gy, gz, nx, ny, nz, seed):
        """Доля незаслонённых лучей (геометрическая и затеняющая нормали — к зрителю). Луч под
        поверхностью (g·l ≤ 0) — заслонён."""
        (tx, ty, tz), (bx, by, bz) = _basis(nx, ny, nz)
        r1, r2 = r2_shift(seed, AO_SALT)
        ox = px + gx * self.eps; oy = py + gy * self.eps; oz = pz + gz * self.eps
        n = self.samples
        free = 0
        bvh = self.bvh; R = self.radius; cut = self.cut
        for i in range(n):
            u1 = (r1 + i * R2_A1) % 1.0; u2 = (r2 + i * R2_A2) % 1.0
            rr = math.sqrt(u1); ph = 6.283185307179586 * u2
            a = rr * math.cos(ph); b = rr * math.sin(ph); c = math.sqrt(max(0.0, 1.0 - u1))
            lx = a * tx + b * bx + c * nx; ly = a * ty + b * by + c * ny; lz = a * tz + b * bz + c * nz
            if gx * lx + gy * ly + gz * lz <= 0.0:
                continue
            if not _occluded_bvh(bvh, ox, oy, oz, lx, ly, lz, R, None, None, None, cut, hash32(seed, i)):
                free += 1
        return free / float(n)


def check_ao(radius, samples):
    """Параметры элемента `ao` — до работы: радиус > 0 (или None — 0.1 диагонали), выборок ≥ 1."""
    if radius is not None:
        try:
            r = float(radius)
        except (TypeError, ValueError, OverflowError):
            raise MalformedError("ao_radius: a positive number (scene units) or None")
        if not (r > 0.0) or r == _INF:
            raise MalformedError("ao_radius: a positive number (scene units) or None")
        radius = r
    if isinstance(samples, bool) or not isinstance(samples, int) or samples < 1:
        raise MalformedError("ao_samples: an integer ≥ 1")
    return radius, samples
