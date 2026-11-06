# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""geom.march — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..core.linalg import (Vec3)


def _march_newton_correct(surf_f, surf_g, p, iters=30, tol=1e-10):
    """
    Ньютон-коррекция: спроецировать точку p на обе поверхности f=0∩g=0 (C-4.A). Система [f;g]=0
    (2 ур, 3 неизв), псевдообратный Δx=−Jᵀ(JJᵀ)⁻¹[f;g]. Возвращает точку на кривой или None.
    """
    x = p if isinstance(p, Vec3) else Vec3(*p)
    for _ in range(iters):
        f = surf_f.implicit(x); g = surf_g.implicit(x)
        if abs(f) < tol and abs(g) < tol:
            return x
        gf = surf_f.gradient(x); gg = surf_g.gradient(x)
        # J = [gf; gg] (2×3). JJᵀ = [[gf·gf, gf·gg],[gf·gg, gg·gg]]
        a11 = gf.dot(gf); a12 = gf.dot(gg); a22 = gg.dot(gg)
        det = a11 * a22 - a12 * a12
        if abs(det) < 1e-18:
            return None                               # касание (∇f∥∇g) — вырождение
        # (JJᵀ)⁻¹ [f;g]
        inv11 = a22 / det; inv12 = -a12 / det; inv22 = a11 / det
        c1 = inv11 * f + inv12 * g
        c2 = inv12 * f + inv22 * g
        # Δx = −Jᵀ[c1;c2] = −(c1·gf + c2·gg)
        x = x - (gf * c1 + gg * c2)
    f = surf_f.implicit(x); g = surf_g.implicit(x)
    return x if (abs(f) < tol * 100 and abs(g) < tol * 100) else None


def _march_tangent(surf_f, surf_g, p):
    """Касательная к кривой пересечения: T = (∇f×∇g)/|∇f×∇g| (C-4.A)."""
    gf = surf_f.gradient(p); gg = surf_g.gradient(p)
    t = gf.cross(gg)
    tl = t.length()
    if tl < 1e-12:
        return None                                   # касание
    return t * (1.0 / tl)
