# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Effect class hierarchy (internal). Public API stays functional -- the thin
wrappers in __init__ build one of these and map it over frames via _effect.

Design: classes hold the shared, inheritable behaviour;
they are pure (w,h,fmt,data) -> (w,h,fmt,data) transforms with NO frame/animation
plumbing (that lives in the functional layer, so this module never imports from
__init__). CurveEffect owns the curve->256-LUT->translate engine (via
_apply_color_curve); subclasses only supply the curve.
"""
from ._core import DecodeError, armed, need_organism
from ._resize import (
    _apply_color_curve, _curve_from_points, _brightness_curve,
    _contrast_curve, _levels_curve,
)


class Effect:
    """Base: a pure image transform. Subclasses implement _apply_raw."""

    def _apply_raw(self, img, org=None, parallel=None):  # (w,h,fmt,data) -> (w,h,fmt,data)
        need_organism(org, "Effect._apply_raw")   # internal layer, organism must be threaded
        raise NotImplementedError


class CurveEffect(Effect):
    """Tone via a curve [0,1]->[0,1] baked into a 256-entry LUT and applied per
    colour channel (alpha untouched). Subclasses supply the curve."""

    def _curve(self):
        raise NotImplementedError

    def _apply_raw(self, img, org=None, parallel=None):
        need_organism(org, "CurveEffect._apply_raw")   # internal layer, organism must be threaded
        from ._parallel import parallel_color_curve as pcc
        return pcc(img, self._curve(), org, parallel)


class Curve(CurveEffect):
    """Public face of the curve family: an arbitrary curve from (x,y) points."""

    def __init__(self, points):
        self.points = points

    def _curve(self):
        return _curve_from_points(self.points)


class Brightness(CurveEffect):
    def __init__(self, amount):
        self.amount = amount

    def _curve(self):
        return _brightness_curve(self.amount)


class Contrast(CurveEffect):
    def __init__(self, amount):
        self.amount = amount

    def _curve(self):
        return _contrast_curve(self.amount)


class Levels(CurveEffect):
    def __init__(self, in_black=0.0, in_white=1.0, out_black=0.0,
                 out_white=1.0, gamma=1.0):
        self.args = (in_black, in_white, out_black, out_white, gamma)

    def _curve(self):
        return _levels_curve(*self.args)


class Gamma(CurveEffect):
    """Per-channel gamma out = x**g, i.e. (s/max)**g scaled back."""

    def __init__(self, g):
        if not (isinstance(g, (int, float)) and g > 0):
            raise DecodeError("gamma_filter: g must be a positive number")
        self.g = float(g)

    def _curve(self):
        g = self.g
        return lambda x: x ** g
