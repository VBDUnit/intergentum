# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ряд панелей NVIDIA Surround по областям вывода или текущему режиму."""
from itertools import combinations

from .fields import MAX_SURROUND_PANELS

_MODES = (
    (1280, 720), (1360, 768), (1366, 768), (1600, 900), (1920, 1080), (1920, 1200),
    (2560, 1080), (2560, 1440), (2560, 1600), (3440, 1440), (3840, 1080), (3840, 1600),
    (3840, 2160), (4096, 2160), (5120, 1440), (5120, 2160), (7680, 2160), (7680, 4320),
)
_ORIENTED_MODES = frozenset(_MODES) | frozenset((height, width) for width, height in _MODES)
_AXES = ('horizontal', 'vertical')
_BEZEL_FRACTION_DENOMINATOR = 20  # Не более 5% стороны панели на стык при оценке.


def is_surround_name(name):
    return bool(name and ' '.join(name.casefold().split()) == 'nv surround')


def estimate_layout(resolution):
    if resolution is None:
        return None
    candidates = []
    for axis, orientation in enumerate(_AXES):
        transverse = 1 - axis
        for mode in _ORIENTED_MODES:
            if resolution[transverse] != mode[transverse]:
                continue
            width = mode[axis]
            for count in range(2, 6):
                extra = resolution[axis] - count * width
                if 0 <= extra * _BEZEL_FRACTION_DENOMINATOR <= (count - 1) * width:
                    candidates.append((count, orientation))
    return candidates[0] if len(candidates) == 1 else None


def _overlap(first, second):
    return (max(first[0], second[0]) < min(first[2], second[2])
            and max(first[1], second[1]) < min(first[3], second[3]))


def driver_layout(regions):
    if not 2 <= len(regions) <= MAX_SURROUND_PANELS or any(_overlap(a, b) for a, b in combinations(regions, 2)):
        return None
    for axis, orientation in enumerate(_AXES):
        transverse = 1 - axis
        if len({(region[transverse], region[transverse + 2]) for region in regions}) == 1:
            return len(regions), orientation
    return len(regions), None


def describe(name, resolution, layout, bezel, confirmed_single):
    if layout is not None:
        count, axis = layout
        return dict(state='active', source='nvapi', panel_count=count, axis=axis, layout_source='driver',
                    bezel_corrected=bezel)
    if is_surround_name(name):
        estimated = estimate_layout(resolution)
        count, axis = estimated or (None, None)
        return dict(state='active', source='windows_label', panel_count=count, axis=axis,
                    layout_source='estimate' if estimated else None, bezel_corrected=None)
    return dict(state='inactive', source='nvapi' if confirmed_single else 'default', panel_count=None, axis=None,
                layout_source=None, bezel_corrected=None)
