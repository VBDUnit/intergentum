# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""core.axes — оси сцены (АРХ_ОСИ §1–§2): поворот `R` из канонической рамки либы («Y вверх, к зрителю +Z») в рамку
сцены, одной таблицей «ось → ось со знаком». Принимается только поворот (определитель +1), зеркало — отказ.

Знаковая перестановка точна во float (обмен и смена знака), поэтому `R` не вносит округления; у тождества
(режим Y) вызывающий пропускает умножение — режим Y бит-в-бит прежний."""
import math

from .errors import (MalformedError)
from .linalg import (Mat4, Quat, Vec3)

_AX = "xyz"


class Axes:
    """Неизменяемый поворот канон → сцена. `vector`/`point` — канон → сцена, `inv_*` — обратно; кортеж на входе —
    кортеж на выходе, `Vec3` — `Vec3`. Пресеты `Axes.Y` (тождество) и `Axes.Z` (как 3ds Max: пол XY, верх +Z)."""
    __slots__ = ("_src", "_sgn", "name")

    def __init__(self, src, sgn, name=None):
        # компонента i сцены = sgn[i] · компонента src[i] канона
        object.__setattr__(self, "_src", tuple(src))
        object.__setattr__(self, "_sgn", tuple(float(s) for s in sgn))
        object.__setattr__(self, "name", name)

    def __setattr__(self, k, v):
        raise MalformedError("Axes is immutable")

    def __reduce__(self):
        return (Axes, (self._src, self._sgn, self.name))     # уходит воркерам в пакете кадра

    @staticmethod
    def from_table(table, name=None):
        """{"x": "x", "y": "z", "z": "-y"}: ось канона → ось сцены со знаком. Не поворот → `MalformedError`."""
        if not isinstance(table, dict) or set(table) != set(_AX):
            raise MalformedError("Axes: the table has exactly keys x, y, z (canonical axis → scene axis with sign)")
        src = [None] * 3
        sgn = [0] * 3
        for a, b in table.items():
            if not isinstance(b, str):
                raise MalformedError('Axes: a value is "x", "-y", …')
            s = -1 if b.startswith("-") else 1
            b = b.lstrip("+-").lower()
            if len(b) != 1 or b not in _AX:
                raise MalformedError('Axes: a value is "x", "-y", … (given %r)' % table[a])
            j = _AX.index(b)
            if src[j] is not None:
                raise MalformedError('Axes: scene axis "%s" is used twice — not a permutation' % b)
            src[j] = _AX.index(a)
            sgn[j] = s
        ax = Axes(src, sgn, name)
        if ax.det() != 1:
            raise MalformedError("Axes: a mirror (determinant −1) — only a rotation is accepted")
        if name is None:
            object.__setattr__(ax, "name", _name_of(ax))
        return ax

    @staticmethod
    def of(up):
        """Пресет по имени вертикали: «Y»/«Z» (регистр не важен) или готовый `Axes`."""
        if isinstance(up, Axes):
            return up
        k = up.upper() if isinstance(up, str) else None
        if k not in _PRESETS:
            raise MalformedError('up: "Y" (default) or "Z" (like 3ds Max: floor XY, up +Z); given %r' % (up,))
        return _PRESETS[k]

    @staticmethod
    def between(a, b):
        """Поворот из рамки `a` в рамку `b` (обе — от канона): b ∘ a⁻¹. Для кодеков: рамка файла → рамка сцены."""
        a, b = Axes.of(a), Axes.of(b)
        src = [a._src.index(b._src[i]) for i in range(3)]
        sgn = [b._sgn[i] * a._sgn[src[i]] for i in range(3)]
        ax = Axes(src, sgn)
        object.__setattr__(ax, "name", _name_of(ax))
        return ax

    # ——— свойства ————————————————————————————————————————————————————————————
    @property
    def identity(self):
        return self._src == (0, 1, 2) and self._sgn == (1.0, 1.0, 1.0)

    @property
    def up(self):
        """Вертикаль сцены: R·(0, 1, 0)."""
        return self.vector(Vec3(0.0, 1.0, 0.0))

    def det(self):
        s = self._src
        inv = sum(1 for i in range(3) for j in range(i + 1, 3) if s[i] > s[j])
        sg = 1
        for x in self._sgn:
            sg *= -1 if x < 0 else 1
        return sg * (-1 if inv % 2 else 1)

    def table(self):
        out = {}
        for i in range(3):
            out[_AX[self._src[i]]] = ("-" if self._sgn[i] < 0 else "") + _AX[i]
        return out

    @property
    def mat3(self):
        """Матрица R row-major (точные 0/±1)."""
        m = [0.0] * 9
        for i in range(3):
            m[3 * i + self._src[i]] = self._sgn[i]
        return tuple(m)

    @property
    def matrix(self):
        r = self.mat3
        return Mat4((r[0], r[1], r[2], 0.0, r[3], r[4], r[5], 0.0, r[6], r[7], r[8], 0.0, 0.0, 0.0, 0.0, 1.0))

    @property
    def quat(self):
        """Поворот кватернионом через ось и угол (`Quat.from_axis_angle`): угол — точный из таблицы (0, π/2, 2π/3,
        π), ось — с положительной наибольшей компонентой (знак — у угла). Так поворот Z ↔ Y совпадает побитно с
        прежним `from_axis_angle(X, ∓π/2)` кодеков."""
        if self.identity:
            return Quat.identity()
        m = self.mat3
        tr = m[0] + m[4] + m[8]
        th = {1.0: math.pi / 2, 0.0: 2.0 * math.pi / 3, -1.0: math.pi}[tr]
        if tr == -1.0:                                  # π: ось из диагонали (M = 2aaᵀ − I)
            i = max(range(3), key=lambda k: m[4 * k])
            ai = math.sqrt((m[4 * i] + 1.0) / 2.0)
            a = [0.0, 0.0, 0.0]
            a[i] = ai
            for j in range(3):
                if j != i:
                    a[j] = m[3 * i + j] / (2.0 * ai)
        else:
            sn = math.sin(th)
            a = [(m[7] - m[5]) / (2.0 * sn), (m[2] - m[6]) / (2.0 * sn), (m[3] - m[1]) / (2.0 * sn)]
        k = max(range(3), key=lambda c: abs(a[c]))
        if a[k] < 0.0:
            a = [-c for c in a]
            th = -th
        a = [float(round(c)) if abs(c - round(c)) < 1e-12 else c for c in a]   # 0/±1 — точно
        return Quat.from_axis_angle(Vec3(*a), th)

    # ——— применение ——————————————————————————————————————————————————————————
    def vector(self, v):
        c = (v.x, v.y, v.z) if isinstance(v, Vec3) else v
        s, g = self._src, self._sgn
        r = (g[0] * c[s[0]], g[1] * c[s[1]], g[2] * c[s[2]])
        return Vec3(*r) if isinstance(v, Vec3) else r

    point = vector

    def inv_vector(self, v):
        c = (v.x, v.y, v.z) if isinstance(v, Vec3) else v
        r = [0.0, 0.0, 0.0]
        for i in range(3):
            r[self._src[i]] = self._sgn[i] * c[i]
        r = tuple(r)
        return Vec3(*r) if isinstance(v, Vec3) else r

    inv_point = inv_vector

    def apply_flat(self, arr, stride=3):
        """Плоский массив xyz… (array/list) канон → сцена, НА МЕСТЕ; `stride` — шаг записи (xyz — первые три,
        прочее — как есть: касательная xyzw); тождество — не трогает."""
        if self.identity:
            return arr
        s, g = self._src, self._sgn
        for k in range(0, len(arr) - 2, stride):
            c = (arr[k], arr[k + 1], arr[k + 2])
            arr[k] = g[0] * c[s[0]]
            arr[k + 1] = g[1] * c[s[1]]
            arr[k + 2] = g[2] * c[s[2]]
        return arr

    # ——— равенство ———————————————————————————————————————————————————————————
    def __eq__(self, o):
        return isinstance(o, Axes) and self._src == o._src and self._sgn == o._sgn

    def __ne__(self, o):
        return not self == o

    def __hash__(self):
        return hash((self._src, self._sgn))

    def __repr__(self):
        return "Axes(%s)" % (self.name if self.name in _PRESETS else self.table())


def _name_of(ax):
    for k, v in _PRESETS.items():
        if v == ax:
            return k
    return None


_PRESETS = {}
Axes.Y = Axes((0, 1, 2), (1, 1, 1), "Y")
Axes.Z = Axes.from_table({"x": "x", "y": "z", "z": "-y"}, "Z")
_PRESETS.update({"Y": Axes.Y, "Z": Axes.Z})
