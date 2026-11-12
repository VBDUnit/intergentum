# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.hit — запись попадания и её общий дозаполнитель (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §4).

Ядро рендерера (растеризация сканлайна, луч рейкаста) даёт только «где попали»: треугольник пакета
и барицентрики (b1, b2 — веса вершин 1 и 2; вес вершины 0 = 1 − b1 − b2). Всё остальное заполняет
ОДИН код для всех рендереров: позицию, геометрическую и затеняющую нормаль, сторону, грань и любые
ключи вершин (интерполяцией) и граней (взятием) — по запросу материала.

Запись реализует протокол точки материала (`object`, `face`, `attr`, `note_missing`) и протокол
точки проекций (АРХ §22.2): экранная позиция, направление взгляда, позиции в мире и в объекте и
СЛЕД сэмпла — производные по экрану. След считается лениво, только когда его спросили (проекция
текстуры), и одним способом для всех лучей из камеры: лучи через соседние сэмплы пересекаются с
плоскостью того же треугольника → производные барицентриков → производные любого ключа вершин.
`Miss` — запись промаха (фон, видимое окружение) с тем же протоколом без ключей геометрии.
"""
import math


class Hit:
    """Переиспользуемая запись попадания: `set(tri, b1, b2)` перезаполняет её на месте."""
    __slots__ = ("pkg", "tri", "b0", "b1", "b2", "px", "py", "pz", "nx", "ny", "nz",
                 "gx", "gy", "gz", "front", "object", "face", "_rm", "_local", "missing",
                 "frame", "_fp")

    def __init__(self, pkg, frame=None):
        """`frame` — `render.camera.ScreenFrame` кадра в пространстве СЭМПЛОВ (нужен экранным
        величинам и следу; без него точка их не знает — проекция, которая их просит, получит
        `None` и обязана обойтись без следа)."""
        self.pkg = pkg
        self.tri = -1
        self.missing = set()
        self.frame = frame
        self._fp = None

    def set(self, tri, b1, b2):
        pkg = self.pkg
        self._fp = None
        self.tri = tri
        b0 = 1.0 - b1 - b2
        self.b0 = b0; self.b1 = b1; self.b2 = b2
        w = tri * 9
        p = pkg.wp
        ax = p[w]; ay = p[w + 1]; az = p[w + 2]
        bx = p[w + 3]; by = p[w + 4]; bz = p[w + 5]
        cx = p[w + 6]; cy = p[w + 7]; cz = p[w + 8]
        px = b0 * ax + b1 * bx + b2 * cx
        py = b0 * ay + b1 * by + b2 * cy
        pz = b0 * az + b1 * bz + b2 * cz
        self.px = px; self.py = py; self.pz = pz
        ux = bx - ax; uy = by - ay; uz = bz - az
        vx = cx - ax; vy = cy - ay; vz = cz - az
        gx = uy * vz - uz * vy; gy = uz * vx - ux * vz; gz = ux * vy - uy * vx
        gl = math.sqrt(gx * gx + gy * gy + gz * gz)
        if gl > 0.0:
            gx /= gl; gy /= gl; gz /= gl
        self.gx = gx; self.gy = gy; self.gz = gz
        n = pkg.wn
        nx = b0 * n[w] + b1 * n[w + 3] + b2 * n[w + 6]
        ny = b0 * n[w + 1] + b1 * n[w + 4] + b2 * n[w + 7]
        nz = b0 * n[w + 2] + b1 * n[w + 5] + b2 * n[w + 8]
        nl = math.sqrt(nx * nx + ny * ny + nz * nz)
        if nl > 0.0:
            nx /= nl; ny /= nl; nz /= nl
        else:
            nx, ny, nz = gx, gy, gz
        self.nx = nx; self.ny = ny; self.nz = nz
        t = pkg.toward                         # ортография — постоянное направление к камере
        if t is not None:
            self.front = gx * t[0] + gy * t[1] + gz * t[2] >= 0.0
        else:
            c = pkg.cam_pos
            self.front = gx * (c[0] - px) + gy * (c[1] - py) + gz * (c[2] - pz) >= 0.0
        ni = pkg.tri_node[tri]
        loc = pkg.tri_local[tri]
        rm = pkg.nodes[ni]
        self._rm = rm
        self._local = loc
        self.object = ni
        tf = rm.tri_face
        self.face = tf[loc] if tf is not None else loc
        return self

    @property
    def axes(self):
        """Оси сцены кадра (АРХ_ОСИ): умолчания осей проекций материалов."""
        return getattr(self.pkg, "axes", None)

    # ——— протокол точки материала ————————————————————————————————————————————
    def attr(self, table, key):
        rm = self._rm
        if table == "vertex":
            col = rm.channels.get(key)
            if col is None:
                return None, False
            comp, data = col
            b = self._local * 3
            idx = rm.indices
            i0 = idx[b] * comp; i1 = idx[b + 1] * comp; i2 = idx[b + 2] * comp
            b0 = self.b0; b1 = self.b1; b2 = self.b2
            if comp == 1:
                return b0 * data[i0] + b1 * data[i1] + b2 * data[i2], True
            return tuple(b0 * data[i0 + c] + b1 * data[i1 + c] + b2 * data[i2 + c]
                         for c in range(comp)), True
        if table == "face":
            faces = rm.faces
            if key not in faces:
                return None, False
            return faces.value(self.face, key), True
        return None, False

    def note_missing(self, table, key):
        self.missing.add((self.object, table, key))

    # ——— протокол точки проекций (АРХ §22.2) ————————————————————————————————————
    is_miss = False

    def world_position(self):
        return (self.px, self.py, self.pz)

    def view_dir(self):
        """Единичное направление луча камеры в точку (ортография — ось камеры)."""
        t = self.pkg.to_camera(self.px, self.py, self.pz)
        return (-t[0], -t[1], -t[2])

    def screen(self):
        """Экранная позиция точки (в сэмплах) и размер кадра: (sx, sy, W, H) или None."""
        f = self.frame
        if f is None:
            return None
        sx, sy, _z = f.project(self.px, self.py, self.pz)
        return (sx, sy, f.width, f.height)

    def footprint(self):
        """След сэмпла — производные барицентриков (b1, b2) по экранным x и y (шаг — один сэмпл):
        (db1/dx, db2/dx, db1/dy, db2/dy) или None (нет кадра, луч параллелен плоскости)."""
        if self._fp is not None:
            return self._fp or None
        fp = False
        f = self.frame
        if f is not None:
            w = self.tri * 9
            p = self.pkg.wp
            ax = p[w]; ay = p[w + 1]; az = p[w + 2]
            e1 = (p[w + 3] - ax, p[w + 4] - ay, p[w + 5] - az)
            e2 = (p[w + 6] - ax, p[w + 7] - ay, p[w + 8] - az)
            sx, sy, _z = f.project(self.px, self.py, self.pz)
            b = _plane_bary(f, sx, sy, ax, ay, az, e1, e2, self.gx, self.gy, self.gz)
            bx = _plane_bary(f, sx + 1.0, sy, ax, ay, az, e1, e2, self.gx, self.gy, self.gz)
            by = _plane_bary(f, sx, sy + 1.0, ax, ay, az, e1, e2, self.gx, self.gy, self.gz)
            if b is not None and bx is not None and by is not None:
                fp = (bx[0] - b[0], bx[1] - b[1], by[0] - b[0], by[1] - b[1])
        self._fp = fp
        return fp or None

    def vertex_d(self, table, key):
        """Ключ вершин с производными по экрану: (значение, найден, d/dx, d/dy); производные —
        None, если следа нет. Значение — то же, что `attr`."""
        v, found = self.attr(table, key)
        if not found or table != "vertex":
            return v, found, None, None
        fp = self.footprint()
        if fp is None:
            return v, True, None, None
        rm = self._rm
        comp, data = rm.channels[key]
        return (v, True) + _corner_d(data, comp, rm.indices, self._local, fp)

    def object_position(self):
        """Позиция в координатах объекта (рендер-меш узла) с производными по экрану:
        (p, dp/dx | None, dp/dy | None)."""
        rm = self._rm
        b = self._local * 3
        idx = rm.indices
        pos = rm.positions
        i0 = idx[b] * 3; i1 = idx[b + 1] * 3; i2 = idx[b + 2] * 3
        b0 = self.b0; b1 = self.b1; b2 = self.b2
        p = tuple(b0 * pos[i0 + c] + b1 * pos[i1 + c] + b2 * pos[i2 + c] for c in range(3))
        fp = self.footprint()
        if fp is None:
            return p, None, None
        return (p,) + _corner_d(pos, 3, idx, self._local, fp)

    def object_normal(self):
        """Геометрическая нормаль треугольника в координатах объекта (единичная)."""
        rm = self._rm
        b = self._local * 3
        idx = rm.indices
        pos = rm.positions
        i0 = idx[b] * 3; i1 = idx[b + 1] * 3; i2 = idx[b + 2] * 3
        ux = pos[i1] - pos[i0]; uy = pos[i1 + 1] - pos[i0 + 1]; uz = pos[i1 + 2] - pos[i0 + 2]
        vx = pos[i2] - pos[i0]; vy = pos[i2 + 1] - pos[i0 + 1]; vz = pos[i2 + 2] - pos[i0 + 2]
        nx = uy * vz - uz * vy; ny = uz * vx - ux * vz; nz = ux * vy - uy * vx
        ln = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
        return (nx / ln, ny / ln, nz / ln)

    def shading_normal(self):
        """Интерполированная (затеняющая) нормаль в мире, единичная."""
        return (self.nx, self.ny, self.nz)

    def tangent_frame(self):
        """Касательный базис точки в мире (АРХ §22.7): (T, B, N) — единичные, попарно ⟂, N —
        затеняющая нормаль; T — рост u, B — рост v. None — у рендер-меша нет ключа `tangent`.
        Объект → мир — линейным отображением треугольника (его рёбра в объекте → в мире; нормаль —
        с масштабом подобия): матрица узла не нужна, касательная в плоскости переносится точно;
        битангент переносится сам (а не строится в мире), поэтому зеркальный узел знак не путает."""
        rm = self._rm
        tcol = rm.channels.get("tangent")
        ncol = rm.channels.get("normal")
        if tcol is None or ncol is None:
            return None
        t4, _f = self.attr("vertex", "tangent")
        no, _f = self.attr("vertex", "normal")
        tx, ty, tz, w = t4
        bo = (w * (no[1] * tz - no[2] * ty), w * (no[2] * tx - no[0] * tz), w * (no[0] * ty - no[1] * tx))
        b = self._local * 3
        idx = rm.indices; pos = rm.positions
        i0 = idx[b] * 3; i1 = idx[b + 1] * 3; i2 = idx[b + 2] * 3
        o1 = (pos[i1] - pos[i0], pos[i1 + 1] - pos[i0 + 1], pos[i1 + 2] - pos[i0 + 2])
        o2 = (pos[i2] - pos[i0], pos[i2 + 1] - pos[i0 + 1], pos[i2 + 2] - pos[i0 + 2])
        q = self.pkg.wp; wq = self.tri * 9
        w1 = (q[wq + 3] - q[wq], q[wq + 4] - q[wq + 1], q[wq + 5] - q[wq + 2])
        w2 = (q[wq + 6] - q[wq], q[wq + 7] - q[wq + 1], q[wq + 8] - q[wq + 2])
        on = _cross(o1, o2); wn = _cross(w1, w2)
        lo = _dot(on, on); lw = math.sqrt(_dot(wn, wn))
        if lo == 0.0 or lw == 0.0:
            return None
        s = math.sqrt(lw / math.sqrt(lo))            # масштаб подобия: |w1×w2| = s²·|o1×o2|
        d00 = _dot(o1, o1); d01 = _dot(o1, o2); d11 = _dot(o2, o2)
        det = d00 * d11 - d01 * d01

        def to_world(v):
            c = _dot(v, on) / lo
            r = (v[0] - on[0] * c, v[1] - on[1] * c, v[2] - on[2] * c)
            r0 = _dot(r, o1); r1 = _dot(r, o2)
            a = (d11 * r0 - d01 * r1) / det; bb = (d00 * r1 - d01 * r0) / det
            k = c / s
            return (a * w1[0] + bb * w2[0] + k * wn[0], a * w1[1] + bb * w2[1] + k * wn[1],
                    a * w1[2] + bb * w2[2] + k * wn[2])
        n = (self.nx, self.ny, self.nz)
        T = _orth(to_world((tx, ty, tz)), (n,))
        B = _orth(to_world(bo), (n, T)) if T is not None else None
        if T is None or B is None:
            return None
        return T, B, n

    def world_position_d(self):
        """Мировая позиция с производными по экрану: (p, dp/dx | None, dp/dy | None)."""
        p = (self.px, self.py, self.pz)
        fp = self.footprint()
        if fp is None:
            return p, None, None
        w = self.tri * 9
        q = self.pkg.wp
        a = (q[w], q[w + 1], q[w + 2])
        e1 = (q[w + 3] - a[0], q[w + 4] - a[1], q[w + 5] - a[2])
        e2 = (q[w + 6] - a[0], q[w + 7] - a[1], q[w + 8] - a[2])
        return (p, tuple(fp[0] * e1[c] + fp[1] * e2[c] for c in range(3)),
                tuple(fp[2] * e1[c] + fp[3] * e2[c] for c in range(3)))


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _orth(v, basis):
    """v без проекций на единичные векторы basis, нормированный; None — вырожден."""
    x, y, z = v
    for e in basis:
        d = x * e[0] + y * e[1] + z * e[2]
        x -= e[0] * d; y -= e[1] * d; z -= e[2] * d
    ln = math.sqrt(x * x + y * y + z * z)
    if ln <= 1e-30:
        return None
    return (x / ln, y / ln, z / ln)


def _corner_d(data, comp, idx, local, fp):
    """Производные интерполированного ключа вершин треугольника по экрану из следа барицентриков:
    d = db1·(v1 − v0) + db2·(v2 − v0)."""
    b = local * 3
    i0 = idx[b] * comp; i1 = idx[b + 1] * comp; i2 = idx[b + 2] * comp
    d1 = [data[i1 + c] - data[i0 + c] for c in range(comp)]
    d2 = [data[i2 + c] - data[i0 + c] for c in range(comp)]
    dx = tuple(fp[0] * d1[c] + fp[1] * d2[c] for c in range(comp))
    dy = tuple(fp[2] * d1[c] + fp[3] * d2[c] for c in range(comp))
    if comp == 1:
        return dx[0], dy[0]
    return dx, dy


def _plane_bary(frame, sx, sy, ax, ay, az, e1, e2, nx, ny, nz):
    """Барицентрики (b1, b2) точки, где луч экрана (sx, sy) пересекает ПЛОСКОСТЬ треугольника
    (A, e1, e2) — без ограничения треугольником. None — луч параллелен плоскости."""
    ox, oy, oz, dx, dy, dz = frame.ray(sx, sy)
    den = nx * dx + ny * dy + nz * dz
    if den == 0.0:
        return None
    t = (nx * (ax - ox) + ny * (ay - oy) + nz * (az - oz)) / den
    qx = ox + dx * t - ax; qy = oy + dy * t - ay; qz = oz + dz * t - az
    d00 = e1[0] * e1[0] + e1[1] * e1[1] + e1[2] * e1[2]
    d01 = e1[0] * e2[0] + e1[1] * e2[1] + e1[2] * e2[2]
    d11 = e2[0] * e2[0] + e2[1] * e2[1] + e2[2] * e2[2]
    d20 = qx * e1[0] + qy * e1[1] + qz * e1[2]
    d21 = qx * e2[0] + qy * e2[1] + qz * e2[2]
    det = d00 * d11 - d01 * d01
    if det == 0.0:
        return None
    return ((d11 * d20 - d01 * d21) / det, (d00 * d21 - d01 * d20) / det)


class Miss:
    """Запись ПРОМАХА (луч камеры ушёл мимо геометрии): протокол точки проекций без ключей
    геометрии — экран, направление взгляда, след направления. Фон и видимое окружение вычисляются
    над ней тем же графом (АРХ §22.6)."""
    __slots__ = ("frame", "sx", "sy", "_dir", "_fp", "object", "face", "_ax")
    is_miss = True

    def __init__(self, frame, axes=None):
        self.frame = frame
        self._ax = axes if axes is not None and not axes.identity else None   # оси сцены (АРХ_ОСИ): небо — в каноне
        self.object = None
        self.face = None
        self.sx = self.sy = 0.0
        self._dir = None
        self._fp = None

    def set(self, sx, sy):
        """Центр сэмпла (в сэмплах)."""
        self.sx = sx; self.sy = sy
        self._dir = None; self._fp = None
        return self

    def attr(self, table, key):
        return None, False

    def screen(self):
        f = self.frame
        return (self.sx, self.sy, f.width, f.height)

    def _d(self, sx, sy):
        _ox, _oy, _oz, dx, dy, dz = self.frame.ray(sx, sy)
        ln = math.sqrt(dx * dx + dy * dy + dz * dz) or 1.0
        return (dx / ln, dy / ln, dz / ln)

    def view_dir(self):
        if self._dir is None:
            self._dir = self._d(self.sx, self.sy)
        return self._dir

    def view_dir_d(self):
        """Направление НА НЕБЕ с производными по экрану: (d, dd/dx, dd/dy) — в канонической рамке неба («Y вверх»,
        АРХ_ОСИ §3): у сцены с другими осями — R⁻¹ мирового (поля окружения и лайтбокс строятся в каноне)."""
        d = self.view_dir()
        if self._fp is None:
            a = self._d(self.sx + 1.0, self.sy); b = self._d(self.sx, self.sy + 1.0)
            self._fp = (tuple(a[c] - d[c] for c in range(3)), tuple(b[c] - d[c] for c in range(3)))
        ax = self._ax
        if ax is not None:
            return (ax.inv_vector(d), ax.inv_vector(self._fp[0]), ax.inv_vector(self._fp[1]))
        return (d,) + self._fp
