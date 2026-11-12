# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""mesh.sets — наборы отрезков и точек (вынесено из mesh.geometry: модуль > 2000 строк)."""

from ..core.errors import (MalformedError)
from .geometry import (_KernelGeometry)


class LineSet(_KernelGeometry):
    """Набор отрезков. segments — array 'I', 2 на отрезок."""
    persist = ("positions", "vertex_count", "segments", "segment_count", "channels")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("segments", "segment_count")
    type_name = "lineset"

    def describe(self):
        return "lines segs=%d verts=%d" % (self.segment_count, self.vertex_count)

    def _kernel_buffers(self):
        yield self.positions
        yield self.segments
        for (_comp, arr) in self.channels.values():
            yield arr

    def __init__(self, positions, vertex_count, segments, segment_count, channels=None):
        super().__init__(positions, vertex_count, channels)
        self.segments = segments
        self.segment_count = segment_count

    # ——— объектная модель ———————————————————————————————————————————————————
    def provides(self):
        return frozenset(super().provides() | {"edges"})

    def provide(self, what, context=None):
        want = set(what)
        out = {}
        if "edges" in want:
            out["edges"] = self.segments
            want.discard("edges")
        if want:
            out.update(super().provide(want, context))
        return out

    def validate(self, h):
        vc = self.vertex_count
        if len(self.positions) != 3 * vc:
            raise MalformedError("positions: length is not a multiple of 3*vertex_count")
        if len(self.segments) != 2 * self.segment_count:
            raise MalformedError("segments: length is not a multiple of 2*segment_count")
        h.stress()
        h.stress_amount(len(self.segments)   / 1024.0)
        for v in self.segments:
            if v >= vc:
                raise MalformedError("segment index out of range")
        return self

    def __repr__(self):
        return "LineSet(v=%d, seg=%d)" % (self.vertex_count, self.segment_count)


class PointSet(_KernelGeometry):
    """Облако точек. Только позиции + каналы (цвет/нормаль/плотность скана)."""
    persist = ("positions", "vertex_count", "channels")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ()
    type_name = "pointset"

    def describe(self):
        return "points verts=%d" % (self.vertex_count,)

    def provides(self):
        return frozenset(super().provides() | {"points"})

    def provide(self, what, context=None):
        want = set(what)
        out = {}
        if "points" in want:
            out["points"] = self.positions      # облако: точка = 3 float, индексов нет
            want.discard("points")
        if want:
            out.update(super().provide(want, context))
        return out

    def validate(self, h):
        vc = self.vertex_count
        if len(self.positions) != 3 * vc:
            raise MalformedError("positions: length is not a multiple of 3*vertex_count")
        for name, (comp, arr) in self.channels.items():
            if len(arr) != comp * vc:
                raise MalformedError("channel %r: length does not match" % name)
        return self

    def __repr__(self):
        return "PointSet(v=%d, channels=%s)" % (self.vertex_count, sorted(self.channels))
