# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.emissive — светящиеся меши как лампы (АРХ_РЕНДЕРЕРЫ §7, §7.1).

Одна запись на пакет: все треугольники, чей материал может светиться (выход `emission`), с
таблицей выбора по мощности (площадь × |яркость| в центре треугольника). Запись — та же не-дельта
лампа, что площадная (протокол `LightRecord`): выборка точки на треугольнике, плотность по телесному
углу, яркость по лучу — по СВОЕЙ BVH светящихся треугольников (заслонение — общий луч тени).
"""
import array as _array
import bisect as _bisect
import math

from ..materials.graph import CONST
from .hit import Hit
from .trace import SHADOW_EPS, _raycast_bvh
from ..scene.lights import DEFAULT_LIGHT_SAMPLES, LK_AREA, LightRecord

_INF = float("inf")


def _lum_abs(e):
    return abs(0.2126 * e[0] + 0.7152 * e[1] + 0.0722 * e[2])


def _may_emit(cm):
    """Может ли материал светиться: выход `emission` — не константа «чёрный»."""
    from_node = cm.outputs["emission"]
    v = getattr(from_node, "value", None)
    if cm.levels[from_node] == CONST and v is not None:
        t = tuple(v) if isinstance(v, (tuple, list)) else (v, v, v)
        return any(c != 0.0 for c in t[:3])
    return True


class EmissiveRecord(LightRecord):
    """Запись «свечение»: `tris` — номера треугольников пакета, `cdf` — нарастающая доля мощности,
    `area` — площади, `two` — светит ли обратная сторона (thin_walled материала), `bvh` — BVH
    светящихся треугольников (номер в ней — индекс в `tris`), `eps` — отступ луча от точки."""
    __slots__ = ("pkg", "tris", "cdf", "area", "two", "bvh", "eps", "total", "_hit", "_q", "_qr")
    delta = False

    def bind(self, h):
        pass

    def _point(self):
        if self._hit is None:
            self._hit = Hit(self.pkg, None)
        return self._hit

    def _emit(self, tri, b1, b2):
        """Яркость свечения материала в точке (b1, b2) треугольника пакета."""
        cm = self.pkg.materials[self.pkg.tri_mat[tri]]
        e = cm.evaluate(self._point().set(tri, b1, b2)).emission
        return e if isinstance(e, (tuple, list)) else (e, e, e)

    def _tri(self, tri):
        p = self.pkg.wp
        w = tri * 9
        return (p[w], p[w + 1], p[w + 2]), (p[w + 3], p[w + 4], p[w + 5]), (p[w + 6], p[w + 7], p[w + 8])

    def _geo(self, a, b, c):
        ux = b[0] - a[0]; uy = b[1] - a[1]; uz = b[2] - a[2]
        vx = c[0] - a[0]; vy = c[1] - a[1]; vz = c[2] - a[2]
        gx = uy * vz - uz * vy; gy = uz * vx - ux * vz; gz = ux * vy - uy * vx
        gl = math.sqrt(gx * gx + gy * gy + gz * gz) or 1.0
        return gx / gl, gy / gl, gz / gl

    def _pick_pdf(self, i):
        lo = self.cdf[i - 1] if i > 0 else 0.0
        return self.cdf[i] - lo

    # ——— протокол лампы ————————————————————————————————————————————————————————
    def sample(self, px, py, pz, nx, ny, nz, u1, u2):
        i = _bisect.bisect_right(self.cdf, u1)
        n = len(self.tris)
        if i >= n:
            i = n - 1
        pi = self._pick_pdf(i)
        if pi <= 0.0:
            return None
        lo = self.cdf[i - 1] if i > 0 else 0.0
        v = min(max((u1 - lo) / pi, 0.0), 1.0 - 1e-12)
        s = math.sqrt(v)
        b1 = s * (1.0 - u2); b2 = s * u2
        tri = self.tris[i]
        a, b, c = self._tri(tri)
        b0 = 1.0 - b1 - b2
        qx = b0 * a[0] + b1 * b[0] + b2 * c[0]
        qy = b0 * a[1] + b1 * b[1] + b2 * c[1]
        qz = b0 * a[2] + b1 * b[2] + b2 * c[2]
        dx = qx - px; dy = qy - py; dz = qz - pz
        d2 = dx * dx + dy * dy + dz * dz
        if d2 == 0.0:
            return None
        dist = math.sqrt(d2)
        lx = dx / dist; ly = dy / dist; lz = dz / dist
        gx, gy, gz = self._geo(a, b, c)
        cl = -(lx * gx + ly * gy + lz * gz)
        if self.two[i]:
            cl = abs(cl)
        if cl <= 0.0:
            return None
        e = self._emit(tri, b1, b2)
        pdf = pi / self.area[i] * d2 / cl
        k = 1.0 / (self.samples * pdf)
        return (lx, ly, lz, dist, e[0] * k, e[1] * k, e[2] * k)

    def _hit_along(self, px, py, pz, dx, dy, dz):
        """Первое пересечение луча со светящимися треугольниками: (индекс, t, b1, b2, cos) или None.
        Кеш последнего запроса — `radiance` и `pdf_dir` одной выборки спрашивают одно и то же."""
        q = (px, py, pz, dx, dy, dz)
        if self._q == q:
            return self._qr
        e = self.eps
        r = _raycast_bvh(self.bvh, px + dx * e, py + dy * e, pz + dz * e, dx, dy, dz, 1e30)
        out = None
        if r is not None:
            t, li, u, v = r
            a, b, c = self._tri(self.tris[li])
            gx, gy, gz = self._geo(a, b, c)
            cl = -(dx * gx + dy * gy + dz * gz)
            if self.two[li]:
                cl = abs(cl)
            if cl > 0.0:
                out = (li, t + e, u, v, cl)
        self._q = q
        self._qr = out
        return out

    def radiance(self, px, py, pz, dx, dy, dz):
        h = self._hit_along(px, py, pz, dx, dy, dz)
        if h is None:
            return None
        li, t, u, v, _cl = h
        e = self._emit(self.tris[li], u, v)
        return (e[0], e[1], e[2], t)

    def pdf_dir(self, px, py, pz, nx, ny, nz, dx, dy, dz):
        h = self._hit_along(px, py, pz, dx, dy, dz)
        if h is None:
            return 0.0
        li, t, _u, _v, cl = h
        return self._pick_pdf(li) / self.area[li] * t * t / cl

    def center_ray(self, px, py, pz, nx, ny, nz):
        dx = self.x - px; dy = self.y - py; dz = self.z - pz
        d = math.sqrt(dx * dx + dy * dy + dz * dz)
        if d == 0.0:
            return (nx, ny, nz, 0.0)
        return (dx / d, dy / d, dz / d, d)

    def power(self):
        return math.pi * self.total

    def __getstate__(self):
        return {k: getattr(self, k) for k in LightRecord.__slots__ + self.__slots__
                if k not in ("_hit", "_q", "_qr")}

    def __setstate__(self, st):
        for k, v in st.items():
            setattr(self, k, v)
        self._hit = None
        self._q = None
        self._qr = None


def emissive_record(pkg, h, build_bvh, runner=None, samples=DEFAULT_LIGHT_SAMPLES):
    """Пакет → EmissiveRecord или None (ничего не светится). В главном: O(светящихся треугольников)
    (мощность в центре — граф материала), BVH светящихся — фазами раннера (`build_bvh` — построитель
    BVH рендера `render.raycast._bvh_build`: передаётся вызывающим, модуль от raycast не зависит)."""
    mats = pkg.materials
    emit = [_may_emit(cm) for cm in mats]
    if not any(emit):
        return None
    h.stress()
    for cm in mats:
        cm.bind(h)
    rec = EmissiveRecord(LK_AREA, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0)
    rec.pkg = pkg
    rec._hit = None; rec._q = None; rec._qr = None
    tris = _array.array("I"); area = _array.array("d"); pw = []; two = []; fld = []
    tm = pkg.tri_mat
    n = pkg.count
    h.bits_cost(n, 30)
    h.stress_amount(n / 256.0)
    sx = sy = sz = 0.0
    for t in range(n):
        if not emit[tm[t]]:
            continue
        a, b, c = rec._tri(t)
        ux = b[0] - a[0]; uy = b[1] - a[1]; uz = b[2] - a[2]
        vx = c[0] - a[0]; vy = c[1] - a[1]; vz = c[2] - a[2]
        cx = uy * vz - uz * vy; cy = uz * vx - ux * vz; cz = ux * vy - uy * vx
        ar = 0.5 * math.sqrt(cx * cx + cy * cy + cz * cz)
        if ar <= 0.0:
            continue
        res = mats[tm[t]].evaluate(rec._point().set(t, 1.0 / 3.0, 1.0 / 3.0))
        e = res.emission if isinstance(res.emission, (tuple, list)) else (res.emission,) * 3
        p = ar * _lum_abs(e)
        tris.append(t); area.append(ar); pw.append(p); two.append(bool(res.thin_walled))
        fld.append(tm[t] if mats[tm[t]].levels[mats[tm[t]].outputs["emission"]] != CONST else -1)
        sx += (a[0] + b[0] + c[0]) * ar / 3.0; sy += (a[1] + b[1] + c[1]) * ar / 3.0
        sz += (a[2] + b[2] + c[2]) * ar / 3.0
    # ПОЛЕ свечения: яркость в центре — лишь оценка; треугольник, тёмный в центре, может светиться
    # в других точках — его вероятность обязана быть > 0 (иначе смещение, ×2 на шахматке — найдено
    # гейтом Р3). Мощность поля = площадь × (оценка в центре + средняя оценка материала): выбор
    # остаётся пропорционален светлым центрам, но покрывает каждый треугольник поля
    by = {}
    for i, mi in enumerate(fld):
        if mi >= 0:
            a_, s_ = by.get(mi, (0.0, 0.0))
            by[mi] = (a_ + area[i], s_ + pw[i])
    for i, mi in enumerate(fld):
        if mi >= 0:
            a_, s_ = by[mi]
            # поле, тёмное во ВСЕХ центрах, — выбор по площади (вероятность всё равно > 0)
            pw[i] += area[i] * (s_ / a_ if s_ > 0.0 else 1.0)
    total = sum(pw)
    if not tris or total <= 0.0:
        return None
    h.stress_amount(len(tris) / 64.0)
    cdf = _array.array("d")
    acc = 0.0
    for p in pw:
        acc += p / total
        cdf.append(acc)
    cdf[-1] = 1.0
    asum = sum(area)
    rec.x = sx / asum; rec.y = sy / asum; rec.z = sz / asum
    rec.tris = tris; rec.cdf = cdf; rec.area = area; rec.two = tuple(two); rec.total = total
    rec.samples = samples
    rec.shadows = True
    # своя BVH светящихся: копия 9 чисел на треугольник (их обычно мало), тем же построителем
    tv = _array.array("f")
    wp = pkg.wp
    for t in tris:
        tv.extend(wp[9 * t:9 * t + 9])
    box = (min(tv[0::3]), min(tv[1::3]), min(tv[2::3]), max(tv[0::3]), max(tv[1::3]), max(tv[2::3]))
    rec.bvh = build_bvh(h, tv, _array.array("I", [0]) * len(tris), _array.array("I", range(len(tris))), None,
                         len(tris), box, 4, runner)
    bb = pkg.bbox
    diag = 1.0
    if bb is not None and all(abs(c) != _INF for c in bb):
        diag = math.sqrt(sum((bb[k + 3] - bb[k]) ** 2 for k in range(3))) or 1.0
    rec.eps = SHADOW_EPS * diag
    return rec


def attach_emission_lights(pkg, h, build_bvh, runner=None, enabled=True):
    """Светящиеся меши — лампой «emission» пакета (АРХ_РЕНДЕРЕРЫ §7.1): до режима теней и заряда
    выборок. → запись или None."""
    if not enabled:
        return None
    rec = emissive_record(pkg, h, build_bvh, runner)
    if rec is None:
        return None
    name = "emission"
    k = 1
    while name in pkg.light_names:
        k += 1
        name = "emission.%d" % k
    pkg.lights = list(pkg.lights) + [rec]
    pkg.light_names = list(pkg.light_names) + [name]
    return rec
