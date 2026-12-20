# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""core.linalg — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from .errors import (MalformedError)


class Vec3:
    """Вектор/точка 3D (x, y, z): арифметика, `dot`, `cross`, `length`, `normalized`; неизменяемый по
    смыслу (операции дают новый)."""
    __slots__ = ("x", "y", "z")

    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x = float(x); self.y = float(y); self.z = float(z)

    def __repr__(self):
        return "Vec3(%g, %g, %g)" % (self.x, self.y, self.z)

    def __iter__(self):
        yield self.x; yield self.y; yield self.z

    def __add__(self, o):
        return Vec3(self.x + o.x, self.y + o.y, self.z + o.z)

    def __sub__(self, o):
        return Vec3(self.x - o.x, self.y - o.y, self.z - o.z)

    def __mul__(self, s):
        return Vec3(self.x * s, self.y * s, self.z * s)

    def dot(self, o):
        return self.x * o.x + self.y * o.y + self.z * o.z

    def cross(self, o):
        return Vec3(self.y * o.z - self.z * o.y,
                    self.z * o.x - self.x * o.z,
                    self.x * o.y - self.y * o.x)

    def length(self):
        return math.sqrt(self.x * self.x + self.y * self.y + self.z * self.z)

    def normalized(self):
        L = self.length()
        if L == 0.0:
            return Vec3(0.0, 0.0, 0.0)
        return Vec3(self.x / L, self.y / L, self.z / L)


class Quat:
    """Кватернион (x,y,z,w). Единичный = поворот. Хранится нормированным по месту."""
    __slots__ = ("x", "y", "z", "w")

    def __init__(self, x=0.0, y=0.0, z=0.0, w=1.0):
        self.x = float(x); self.y = float(y); self.z = float(z); self.w = float(w)

    @staticmethod
    def identity():
        return Quat(0.0, 0.0, 0.0, 1.0)

    @staticmethod
    def from_axis_angle(axis, angle_rad):
        a = axis.normalized()
        h = 0.5 * angle_rad
        s = math.sin(h)
        return Quat(a.x * s, a.y * s, a.z * s, math.cos(h))

    @staticmethod
    def look_rotation(forward, up=None):
        """
        Кватернион, чей −Z смотрит вдоль `forward`, а +Y тянется к `up` (конвенция
        камеры: смотрит по −Z). Ортонормируем базис по Граму-Шмидту, извлекаем
        кватернион методом Шеппарда (устойчив, ветвление по наибольшему следу).
        Вырожденные случаи (нулевой forward, forward∥up) → безопасный fallback.
        """
        f = forward.normalized()
        if f.length() == 0.0:
            return Quat.identity()
        u = up if up is not None else Vec3(0.0, 1.0, 0.0)
        # right = up × (−forward)?  Работаем в конвенции взгляда по −Z:
        # z_axis смотрит НАЗАД (противоположно взгляду), т.е. +Z = −forward.
        zc = Vec3(-f.x, -f.y, -f.z)                     # столбец +Z локального базиса
        xc = u.cross(zc)
        if xc.length() < 1e-8:                          # up ∥ forward — берём другой up
            u = Vec3(0.0, 0.0, 1.0) if abs(f.y) > 0.9 else Vec3(0.0, 1.0, 0.0)
            xc = u.cross(zc)
        xc = xc.normalized()                            # +X локального базиса
        yc = zc.cross(xc)                               # +Y (уже орто-нормирован)
        # матрица поворота по столбцам (xc|yc|zc)
        return Quat.from_mat3((xc.x, yc.x, zc.x, xc.y, yc.y, zc.y, xc.z, yc.z, zc.z))

    @staticmethod
    def from_mat3(m):
        """Кватернион из матрицы поворота 3×3 (row-major кортеж из 9), метод Шеппарда — ветвление по
        наибольшему следу (устойчив)."""
        m00, m01, m02, m10, m11, m12, m20, m21, m22 = m
        tr = m00 + m11 + m22
        if tr > 0.0:
            s = math.sqrt(tr + 1.0) * 2.0
            w = 0.25 * s
            x = (m21 - m12) / s; y = (m02 - m20) / s; z = (m10 - m01) / s
        elif m00 > m11 and m00 > m22:
            s = math.sqrt(1.0 + m00 - m11 - m22) * 2.0
            w = (m21 - m12) / s
            x = 0.25 * s; y = (m01 + m10) / s; z = (m02 + m20) / s
        elif m11 > m22:
            s = math.sqrt(1.0 + m11 - m00 - m22) * 2.0
            w = (m02 - m20) / s
            x = (m01 + m10) / s; y = 0.25 * s; z = (m12 + m21) / s
        else:
            s = math.sqrt(1.0 + m22 - m00 - m11) * 2.0
            w = (m10 - m01) / s
            x = (m02 + m20) / s; y = (m12 + m21) / s; z = 0.25 * s
        return Quat(x, y, z, w).normalized()

    def normalized(self):
        n = math.sqrt(self.x * self.x + self.y * self.y +
                      self.z * self.z + self.w * self.w)
        if n == 0.0:
            return Quat.identity()
        return Quat(self.x / n, self.y / n, self.z / n, self.w / n)

    def conjugate(self):
        """Сопряжённый кватернион; для единичного = обратный поворот."""
        return Quat(-self.x, -self.y, -self.z, self.w)

    def to_mat3(self):
        q = self.normalized()
        x, y, z, w = q.x, q.y, q.z, q.w
        xx, yy, zz = x * x, y * y, z * z
        xy, xz, yz = x * y, x * z, y * z
        wx, wy, wz = w * x, w * y, w * z
        return (
            1.0 - 2.0 * (yy + zz), 2.0 * (xy - wz),       2.0 * (xz + wy),
            2.0 * (xy + wz),       1.0 - 2.0 * (xx + zz), 2.0 * (yz - wx),
            2.0 * (xz - wy),       2.0 * (yz + wx),       1.0 - 2.0 * (xx + yy),
        )

    def rotate(self, v):
        """Повернуть вектор (Vec3) этим поворотом."""
        m = self.to_mat3()
        return Vec3(m[0] * v.x + m[1] * v.y + m[2] * v.z, m[3] * v.x + m[4] * v.y + m[5] * v.z,
                    m[6] * v.x + m[7] * v.y + m[8] * v.z)

    def __mul__(self, o):
        """Произведение Гамильтона: (self*o) = повернуть сначала o, потом self."""
        w1, x1, y1, z1 = self.w, self.x, self.y, self.z
        w2, x2, y2, z2 = o.w, o.x, o.y, o.z
        return Quat(
            w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
            w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
            w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
            w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
        )

    def __repr__(self):
        return "Quat(%g, %g, %g, %g)" % (self.x, self.y, self.z, self.w)


_IDENTITY16 = (1.0, 0.0, 0.0, 0.0,
               0.0, 1.0, 0.0, 0.0,
               0.0, 0.0, 1.0, 0.0,
               0.0, 0.0, 0.0, 1.0)


class Mat4:
    """4x4 матрица, row-major, неизменяемая (хранит кортеж из 16 float)."""
    __slots__ = ("m",)

    def __init__(self, m=None):
        self.m = tuple(m) if m is not None else _IDENTITY16

    @property
    def reflected(self):
        """Whether baking this affine transform reverses face orientation."""
        a, b, c, _, d, e, f, _, g, h, i = self.m[:11]
        return a*(e*i - f*h) - b*(d*i - f*g) + c*(d*h - e*g) < 0

    @staticmethod
    def identity():
        return Mat4(_IDENTITY16)

    @staticmethod
    def from_trs(translation, rotation, scale):
        t = translation; q = rotation; s = scale
        r = q.to_mat3()
        sx, sy, sz = s.x, s.y, s.z
        return Mat4((
            r[0] * sx, r[1] * sy, r[2] * sz, t.x,
            r[3] * sx, r[4] * sy, r[5] * sz, t.y,
            r[6] * sx, r[7] * sy, r[8] * sz, t.z,
            0.0,       0.0,       0.0,       1.0,
        ))

    def __matmul__(self, b):
        a = self.m; bm = b.m
        out = [0.0] * 16
        for i in range(4):
            ai = i * 4
            a0, a1, a2, a3 = a[ai], a[ai + 1], a[ai + 2], a[ai + 3]
            for j in range(4):
                out[ai + j] = (a0 * bm[j] + a1 * bm[4 + j] +
                               a2 * bm[8 + j] + a3 * bm[12 + j])
        return Mat4(out)

    def transform_point(self, x, y, z):
        m = self.m
        ox = m[0] * x + m[1] * y + m[2] * z + m[3]
        oy = m[4] * x + m[5] * y + m[6] * z + m[7]
        oz = m[8] * x + m[9] * y + m[10] * z + m[11]
        ow = m[12] * x + m[13] * y + m[14] * z + m[15]
        if ow != 1.0 and ow != 0.0:
            return (ox / ow, oy / ow, oz / ow)
        return (ox, oy, oz)

    def transform_dir(self, x, y, z):
        m = self.m
        return (m[0] * x + m[1] * y + m[2] * z,
                m[4] * x + m[5] * y + m[6] * z,
                m[8] * x + m[9] * y + m[10] * z)

    def __repr__(self):
        return "Mat4(%s)" % (", ".join("%g" % v for v in self.m),)


def _mat3_to_quat(m):
    """Кватернион из поворотной части Mat4 (верхний-левый 3×3), метод Шеппарда.
    Матрица может нести масштаб — нормируем столбцы, иначе кватернион поплывёт."""
    # столбцы (могут быть масштабированы) → нормируем
    cx = math.sqrt(m[0]*m[0] + m[4]*m[4] + m[8]*m[8]) or 1.0
    cy = math.sqrt(m[1]*m[1] + m[5]*m[5] + m[9]*m[9]) or 1.0
    cz = math.sqrt(m[2]*m[2] + m[6]*m[6] + m[10]*m[10]) or 1.0
    m00, m01, m02 = m[0]/cx, m[1]/cy, m[2]/cz
    m10, m11, m12 = m[4]/cx, m[5]/cy, m[6]/cz
    m20, m21, m22 = m[8]/cx, m[9]/cy, m[10]/cz
    tr = m00 + m11 + m22
    if tr > 0.0:
        s = math.sqrt(tr + 1.0) * 2.0
        w = 0.25 * s; x = (m21 - m12) / s; y = (m02 - m20) / s; z = (m10 - m01) / s
    elif m00 > m11 and m00 > m22:
        s = math.sqrt(1.0 + m00 - m11 - m22) * 2.0
        w = (m21 - m12) / s; x = 0.25 * s; y = (m01 + m10) / s; z = (m02 + m20) / s
    elif m11 > m22:
        s = math.sqrt(1.0 + m11 - m00 - m22) * 2.0
        w = (m02 - m20) / s; x = (m01 + m10) / s; y = 0.25 * s; z = (m12 + m21) / s
    else:
        s = math.sqrt(1.0 + m22 - m00 - m11) * 2.0
        w = (m10 - m01) / s; x = (m02 + m20) / s; y = (m12 + m21) / s; z = 0.25 * s
    return Quat(x, y, z, w).normalized()


# ─────────────────────────────────────────────────────────────────────────────
# 8. КАМЕРА: инверсия матрицы, view/projection, публичные project/unproject,
#    луч, ограничивающая сфера, авто-кадрирование (PLAN §10½).
#    Конвенция: камера смотрит вдоль локального -Z (OpenGL), clip = [-1,1].
# ─────────────────────────────────────────────────────────────────────────────

def _mat4_inverse(m):
    """Общая инверсия 4x4 (Гаусс-Жордан). m — кортеж 16, row-major. → кортеж 16."""
    # дополненная матрица [M | I]
    a = [list(m[i * 4:i * 4 + 4]) + [1.0 if i == j else 0.0 for j in range(4)]
         for i in range(4)]
    for col in range(4):
        # частичный выбор ведущего
        piv = col
        best = abs(a[col][col])
        for r in range(col + 1, 4):
            if abs(a[r][col]) > best:
                best = abs(a[r][col]); piv = r
        if best < 1e-12:
            raise MalformedError("the matrix is singular, it cannot be inverted")
        if piv != col:
            a[col], a[piv] = a[piv], a[col]
        inv_p = 1.0 / a[col][col]
        for k in range(8):
            a[col][k] *= inv_p
        for r in range(4):
            if r == col:
                continue
            f = a[r][col]
            if f != 0.0:
                for k in range(8):
                    a[r][k] -= f * a[col][k]
    out = []
    for i in range(4):
        out.extend(a[i][4:8])
    return tuple(out)


def _mat4_mul(a, b):
    out = [0.0] * 16
    for i in range(4):
        ai = i * 4
        a0, a1, a2, a3 = a[ai], a[ai + 1], a[ai + 2], a[ai + 3]
        for j in range(4):
            out[ai + j] = (a0 * b[j] + a1 * b[4 + j] +
                           a2 * b[8 + j] + a3 * b[12 + j])
    return tuple(out)


def _transform4(m, x, y, z, w=1.0):
    """Полное умножение без деления на w (нужно для clip-пространства)."""
    return (m[0] * x + m[1] * y + m[2] * z + m[3] * w,
            m[4] * x + m[5] * y + m[6] * z + m[7] * w,
            m[8] * x + m[9] * y + m[10] * z + m[11] * w,
            m[12] * x + m[13] * y + m[14] * z + m[15] * w)


def _rotate_about_axis(p, ap, ad, ang):
    """Повернуть точку p вокруг оси (точка ap, направление ad — единичное) на ang радиан."""
    px = p[0] - ap[0]; py = p[1] - ap[1]; pz = p[2] - ap[2]
    c = math.cos(ang); s = math.sin(ang)
    dot = px*ad[0] + py*ad[1] + pz*ad[2]
    cx = ad[1]*pz - ad[2]*py; cy = ad[2]*px - ad[0]*pz; cz = ad[0]*py - ad[1]*px
    rx = px*c + cx*s + ad[0]*dot*(1.0 - c)
    ry = py*c + cy*s + ad[1]*dot*(1.0 - c)
    rz = pz*c + cz*s + ad[2]*dot*(1.0 - c)
    return (rx + ap[0], ry + ap[1], rz + ap[2])


def _unproject(pts2d, plane):
    """2D-точки в базисе плоскости → обратно в 3D (точно: они лежат в плоскости)."""
    origin, u, v, _n = plane
    return [(origin[0] + p[0]*u[0] + p[1]*v[0],
             origin[1] + p[0]*u[1] + p[1]*v[1],
             origin[2] + p[0]*u[2] + p[1]*v[2]) for p in pts2d]


def _solve_quadratic(a, b, c, tol=1e-9):
    """Корни a·t²+b·t+c=0 при t>tol, отсортированы. Обрабатывает a≈0 (линейный)."""
    if abs(a) < tol:
        if abs(b) < tol:
            return []
        tt = -c / b
        return [tt] if tt > tol else []
    disc = b * b - 4 * a * c
    if disc < 0:
        return []
    sq = math.sqrt(disc)
    t1 = (-b - sq) / (2 * a); t2 = (-b + sq) / (2 * a)
    return sorted([x for x in (t1, t2) if x > tol])


# ═════════════════════════════════════════════════════════════════════════════
# B-3.5.1+ — ОБЩИЙ БУЛЕАН v0 (Fable, заход 2026-07-17). 4 фазы БЕЗ хардкода осей/граней.
# Скоуп v0: трансверсальные ЗАМКНУТЫЕ окружности (plane⊥cylinder). Разомкнутые кривые /
# эллипсы / квартики / ON-грани → честный NotImplementedError (этапы 3.5.2 / 3.5.4 / v2).
# Классификация — ray casting по ДРУГОМУ телу (_point_in_brep_solid): работает на невыпуклых
# телах → повторная резка результата. Ловушка №1 (общие вершины): seed кольца = точка шва
# боковины, split-точки согласованы между телами ДО imprint.
# ═════════════════════════════════════════════════════════════════════════════


def as_vec3(v, what="vector"):
    """Поза/точка → Vec3: Vec3 или 3 конечных числа; иначе MalformedError сразу (не в рендере)."""
    if isinstance(v, Vec3):
        t = (v.x, v.y, v.z)
    else:
        try:
            t = tuple(float(x) for x in v)
        except (TypeError, ValueError):
            raise MalformedError("%s: Vec3 or 3 numbers (given %r)" % (what, v)) from None
        if len(t) != 3:
            raise MalformedError("%s: 3 numbers (given %d)" % (what, len(t)))
    if not all(math.isfinite(x) for x in t):
        raise MalformedError("%s: non-finite numbers %r" % (what, t))
    return v if isinstance(v, Vec3) else Vec3(*t)


def as_quat(q, what="rotation"):
    """Поворот → Quat: Quat или 4 конечных числа (x, y, z, w), нормируется; нулевой — отказ."""
    if isinstance(q, Quat):
        t = (q.x, q.y, q.z, q.w)
    else:
        try:
            t = tuple(float(x) for x in q)
        except (TypeError, ValueError):
            raise MalformedError("%s: Quat or 4 numbers x, y, z, w (given %r)" % (what, q)) from None
        if len(t) != 4:
            raise MalformedError("%s: 4 numbers x, y, z, w (given %d)" % (what, len(t)))
    if not all(math.isfinite(x) for x in t):
        raise MalformedError("%s: non-finite numbers %r" % (what, t))
    n = math.sqrt(sum(x * x for x in t))
    if n < 1e-300:
        raise MalformedError("%s: zero quaternion" % what)
    if isinstance(q, Quat) and abs(n - 1.0) < 1e-12:
        return q
    return Quat(*(x / n for x in t))


def _vec3c(v):
    """Coerce → Vec3 (кортежи/списки допустимы)."""
    return v if isinstance(v, Vec3) else Vec3(*v)


def _rot_axis_angle(v, k, ca, sa):
    """Формула Родрига: поворот вектора v вокруг единичной оси k (cos/sin предвычислены)."""
    return v * ca + k.cross(v) * sa + k * (k.dot(v) * (1.0 - ca))


def normal_matrix(m):
    """Обратно-транспонированная 3×3 часть мировой матрицы: нормали при неравномерном масштабе
    остаются перпендикулярны поверхности. Вырожденная матрица — сама 3×3 (направление не
    определено, лучше чем ничего — честнее, чем NaN)."""
    a, b, c = m[0], m[1], m[2]
    d, e, f = m[4], m[5], m[6]
    g, h, i = m[8], m[9], m[10]
    A = e * i - f * h; B = -(d * i - f * g); C = d * h - e * g
    det = a * A + b * B + c * C
    if det == 0.0:
        return (a, b, c, d, e, f, g, h, i)
    inv = 1.0 / det
    # (M⁻¹)ᵀ = cof(M) / det
    D = -(b * i - c * h); E = a * i - c * g; F = -(a * h - b * g)
    G = b * f - c * e; H = -(a * f - c * d); I = a * e - b * d
    return (A * inv, B * inv, C * inv, D * inv, E * inv, F * inv, G * inv, H * inv, I * inv)


def _seg_seg_closest(p1, q1, p2, q2):
    """Ближайшие точки двух отрезков в 3D (параметры зажаты в [0, 1]); точки — кортежи (x, y, z),
    ответ — пара кортежей. Одна на либу: близость тел (`scene.proximity`), зазор контура до границ
    грани (`cad.features`, Extrude ADD/CUT)."""
    def sub(a, b):
        return (a[0] - b[0], a[1] - b[1], a[2] - b[2])

    def dot(a, b):
        return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]

    def lerp(a, b, t):
        return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)

    p1 = (p1[0], p1[1], p1[2]); q1 = (q1[0], q1[1], q1[2]); p2 = (p2[0], p2[1], p2[2]); q2 = (q2[0], q2[1], q2[2])
    d1 = sub(q1, p1); d2 = sub(q2, p2); r = sub(p1, p2)
    a = dot(d1, d1); e = dot(d2, d2); f = dot(d2, r)
    if a <= 1e-300 and e <= 1e-300:
        return p1, p2
    if a <= 1e-300:
        s = 0.0
        t = max(0.0, min(1.0, f / e))
    else:
        c = dot(d1, r)
        if e <= 1e-300:
            t = 0.0
            s = max(0.0, min(1.0, -c / a))
        else:
            b = dot(d1, d2)
            den = a * e - b * b
            s = max(0.0, min(1.0, (b * f - c * e) / den)) if den > 1e-300 else 0.0
            t = (b * s + f) / e
            if t < 0.0:
                t = 0.0
                s = max(0.0, min(1.0, -c / a))
            elif t > 1.0:
                t = 1.0
                s = max(0.0, min(1.0, (b - c) / a))
    return lerp(p1, q1, s), lerp(p2, q2, t)
