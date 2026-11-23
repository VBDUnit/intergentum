# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Projection and measurements for the 8-bit color scopes."""

from collections import namedtuple
from functools import lru_cache
from itertools import islice
from math import isqrt
import re
from types import MappingProxyType

from ._analysis import Rect
from ._core import (
    Animation, Frame, _REC601_RGB, _REC601_HALF, _REC601_SHIFT,
    format_bits, format_channels, has_alpha, output_bytes, validate_buffer,
)

Y, R, G, B, S, CB, CR = range(7)
LEVELS = 256
_FAST_POSITIONS = 500_000
_WAVE_COLUMNS = 256
_CACHE_COLORS = 2048
_CACHE_BLOCK = 4096
_LAYOUTS = ("overlay", "parade")
_HISTOGRAMS = MappingProxyType({
    "brightness": (Y,),
    "r": (R,),
    "g": (G,),
    "b": (B,),
    "rgb-separate": (R, G, B),
    "rgb-stack": (R, G, B),
    "rgb-overlay": (R, G, B),
    "brightness-rgb": (Y, R, G, B),
})
_WAVES = MappingProxyType({
    "brightness-saturation": (Y, S),
    "rgb": (R, G, B),
    "yuv": (Y, CB, CR),
})
COLOR_SCOPE_PRESETS = MappingProxyType({
    "card": ("card-rgb", "card-yuv"),
    "vectorscope": ("vectorscope",),
    **{wave: tuple(f"{wave}-{layout}" for layout in _LAYOUTS) for wave in _WAVES},
    "histogram": tuple(f"histogram-{layout}" for layout in _HISTOGRAMS),
})
_PRESETS = MappingProxyType({
    preset: (kind, preset[len(kind) + 1:])
    for kind, presets in COLOR_SCOPE_PRESETS.items() for preset in presets
})
COLOR_SCOPE_LAYOUTS = MappingProxyType({
    "tone_layout": _LAYOUTS, "channel_layout": _LAYOUTS, "histogram_layout": tuple(_HISTOGRAMS),
})
_PANEL = namedtuple("_Panel", "kind layout channels")
_PROJECTION = namedtuple("_Projection", "histogram waves columns vector")
ColorScopeResult = namedtuple("ColorScopeResult", "frame stats text")

_RECT = re.compile(r"([0-9]{1,19})x([0-9]{1,19})\+([0-9]{1,19})\+([0-9]{1,19})", re.IGNORECASE)
_ONE = 1 << _REC601_SHIFT
_KR, _KG, _KB = _REC601_RGB
_U_RANGE = 2 * (_ONE - _KB)
_V_RANGE = 2 * (_ONE - _KR)


def _histogram(layout):
    return _PANEL("histogram", layout, _HISTOGRAMS[layout])


def _wave(kind, layout):
    return _PANEL(kind, layout, _WAVES[kind])


def _choice(value, choices, name):
    if type(value) is not str or len(value) > max(map(len, choices)) or value not in choices:
        raise ValueError(f"{name} must be one of {', '.join(choices)}")
    return value


def _panels(preset, tone_layout, channel_layout, histogram_layout):
    kind, layout = _PRESETS[_choice(preset, _PRESETS, "preset")]
    vector = _PANEL("vectorscope", "", (CB, CR))
    if kind == "card":
        return (
            vector, _wave("brightness-saturation", tone_layout or "overlay"),
            _histogram(histogram_layout or "brightness-rgb"),
            _wave(layout, channel_layout or "overlay"),
        )
    for name, value, allowed in (
        ("tone_layout", tone_layout, ("brightness-saturation",)),
        ("channel_layout", channel_layout, ("rgb", "yuv")),
        ("histogram_layout", histogram_layout, ("histogram",)),
    ):
        if value is not None and kind not in allowed:
            raise ValueError(f"{name} does not apply to {preset}")
    if kind == "vectorscope":
        return (vector,)
    if kind == "histogram":
        return (_histogram(histogram_layout or layout),)
    return (_wave(kind, tone_layout or channel_layout or layout),)


def _integer(value, arg, org):
    # The same decimal form is used by the command and the library.
    if type(value) is str and 1 <= len(value) <= 19 and value.isascii() and value.isdecimal():
        value = int(value)
    if type(value) is not int:
        raise ValueError(f"{arg} must be an integer")
    org.bit_gate(value)
    return value


def _source_frame(image, frame, org):
    frame = _integer(frame, "frame", org)
    frames = image.frames if isinstance(image, Animation) else (image,)
    if frame < 0 or frame >= len(frames):
        raise ValueError(f"frame index must be in 0..{len(frames) - 1}")
    selected = frames[frame]
    if not isinstance(selected, Frame):
        raise ValueError("color_scope expects a raster Frame or Animation")
    width, height = selected.width, selected.height
    size = len(selected.data)
    if type(width) is not int or type(height) is not int or not (1 <= width <= size and 1 <= height <= size):
        raise ValueError("frame dimensions do not match the pixel buffer")
    validate_buffer(width, height, selected.pixel_format, selected.data)
    return selected


def _region(rect, source, org):
    if rect is None:
        return Rect(0, 0, source.width, source.height)
    org.stress()
    if type(rect) is str:
        match = _RECT.fullmatch(rect) if len(rect) <= 79 else None
        if match is None:
            raise ValueError("rect must be WxH+X+Y, in pixels")
        width, height, x, y = map(int, match.groups())
    elif isinstance(rect, (list, tuple)) and len(rect) == 4:
        x, y, width, height = (_integer(part, "rect coordinates", org) for part in rect)
    else:
        raise ValueError("rect must be WxH+X+Y or (x, y, width, height)")
    if (not 0 <= x < source.width or not 0 <= y < source.height
            or not 1 <= width <= source.width - x or not 1 <= height <= source.height - y):
        raise ValueError("rect must have positive sides and fit inside the selected frame")
    return Rect(x, y, width, height)


def _sample_grid(width, height):
    # About square cells when both axes permit it, including tall and 1px-wide ROIs.
    nx = min(width, _FAST_POSITIONS, max(1, isqrt(_FAST_POSITIONS * width // height)))
    ny = min(height, _FAST_POSITIONS // nx)
    return min(width, _FAST_POSITIONS // ny), ny


def _positions(rect, grid, columns, row_bytes, step):
    """Yield offset in the original buffer and column in the plot for each position."""
    x, y, w, h = rect
    origin = y * row_bytes + x * step
    if grid is None:
        for row in range(origin, origin + h * row_bytes, row_bytes):
            for dx in range(w):
                yield row + dx * step, dx * columns // w
        return

    nx, ny = grid
    # Fixed nonzero xorshift32 state local to the pass. Independent jitter on
    # both axes avoids always selecting the same parity in tiled images.
    state = 0xB80D7B9F
    for j in range(ny):
        y0, y1 = j * h // ny, (j + 1) * h // ny
        left = 0
        for i in range(1, nx + 1):
            right = i * w // nx
            state ^= (state << 13) & 0xffffffff
            state ^= state >> 17
            state ^= (state << 5) & 0xffffffff
            dx = left + (state & 0xffff) * (right - left) // 0x10000
            dy = y0 + (state >> 16) * (y1 - y0) // 0x10000
            yield origin + dy * row_bytes + dx * step, dx * columns // w
            left = right


def _projector(saturation, chroma):
    def project(b, g, r):
        dot = _KR * r + _KG * g + _KB * b
        y = (dot + _REC601_HALF) >> _REC601_SHIFT
        s, cb, cr = 0, 128, 128
        if saturation:
            high, low = max(r, g, b), min(r, g, b)
            if high:
                s = ((high - low) * 255 + high // 2) // high
        if chroma:
            # Signed full-range excursion, nearest code (ties toward +inf).
            # An excursion of -127.5 rounds to code 1. +127.5 rounds to
            # code 256 and clips to 255.
            cb = min(255, 128 + ((b * _ONE - dot) + _U_RANGE // 2) // _U_RANGE)
            cr = min(255, 128 + ((r * _ONE - dot) + _V_RANGE // 2) // _V_RANGE)
        return y, r, g, b, s, cb, cr
    return project


def _pixels(source, positions):
    data = source.data
    step = format_channels(source.pixel_format)
    if step == 1:
        for offset, column in positions:
            code = data[offset]
            yield column, code, code, code
    else:
        alpha = step == 4
        for offset, column in positions:
            if not alpha or data[offset + 3]:
                yield column, data[offset], data[offset + 1], data[offset + 2]


def _codes(pixels, project, count, use_cache, org):
    if use_cache and count >= _CACHE_BLOCK:
        # Keys, values, links, and the cache index. Pay the peak before the
        # first miss; release it as soon as an unhelpful cache is dropped.
        org.stress(1 + _CACHE_COLORS // 64)
        with org.scope():
            org.charge(_CACHE_COLORS * 384)
            cached = lru_cache(maxsize=_CACHE_COLORS)(project)
            while True:
                before = cached.cache_info()
                for column, b, g, r in islice(pixels, _CACHE_BLOCK):
                    yield column, cached(b, g, r)
                after = cached.cache_info()
                hits, misses = after.hits - before.hits, after.misses - before.misses
                if hits + misses < _CACHE_BLOCK or hits < misses // 4:
                    break
            cached.cache_clear()
    for column, b, g, r in pixels:
        yield column, project(b, g, r)


def _bins(size, org):
    # Data lives in one contiguous unsigned buffer, even when all bins are hit.
    org.stress(1 + size // 4096)
    return memoryview(org.alloc_bytes(size * 8)).cast("Q")


def _accumulate(source, rect, grid, count, panels, org):
    wave_channels = sorted({channel for panel in panels if panel.kind in _WAVES for channel in panel.channels})
    vector = any(panel.kind == "vectorscope" for panel in panels)
    columns = min(rect.width, _WAVE_COLUMNS)
    org.stress(1 + count * (8 + len(wave_channels) + vector) // 128)
    hist = tuple(_bins(LEVELS, org) for _ in (Y, R, G, B))
    waves = {channel: _bins(columns * LEVELS, org) for channel in wave_channels}
    vec = _bins(LEVELS * LEVELS, org) if vector else None
    step = format_channels(source.pixel_format)
    positions = _positions(rect, grid, columns, source.width * step, step)
    pixels = _pixels(source, positions)
    saturation = S in waves
    chroma = vector or CB in waves
    project = _projector(saturation, chroma)
    h_y, h_r, h_g, h_b = hist
    traces = tuple(waves.items())
    included = 0
    for column, codes in _codes(pixels, project, count, step > 1 and (saturation or chroma), org):
        h_y[codes[Y]] += 1
        h_r[codes[R]] += 1
        h_g[codes[G]] += 1
        h_b[codes[B]] += 1
        if vec is not None:
            vec[codes[CR] * LEVELS + codes[CB]] += 1
        for channel, trace in traces:
            trace[codes[channel] * columns + column] += 1
        included += 1
    return _PROJECTION(hist, waves, columns, vec), included


def _readings(histograms, included, org):
    org.stress()
    org.charge(4096)   # four small, bounded descriptions, kept for the result
    levels = {}
    for name, hist in zip(("Y", "R", "G", "B"), histograms):
        first = next((code for code, count in enumerate(hist) if count), None)
        last = next((code for code in range(255, -1, -1) if hist[code]), None)
        levels[name] = {
            "min": first, "max": last, "at_0": hist[0], "at_255": hist[255],
            "at_0_pct": hist[0] * 100 / included if included else None,
            "at_255_pct": hist[255] * 100 / included if included else None,
        }
    return levels


def _summary(stats, language, org):
    org.stress()
    org.charge(4096)   # constant-size report with bounded numeric fields
    x, y, w, h = stats["rect"]
    fmt = stats["source_format"]
    if fmt != stats["analyzed_format"]:
        fmt += " → " + stats["analyzed_format"]
    positions, pixels = stats["positions"], stats["pixels"]
    if language == "ru":
        mode = "полный проход" if stats["sampling"] == "full" else "пространственная выборка"
        lines = [f'Кадр {stats["frame"]} · область {w}×{h}+{x}+{y} · {fmt} · {mode}.',
                 f"Проверено позиций {positions} из {w*h}. Учтено пикселей {pixels}.",
                 "Y — лума Rec.601. Доли на 0 и 255 рассчитаны по учтённым пикселям."]
    else:
        mode = "full scan" if stats["sampling"] == "full" else "spatial sample"
        lines = [f'Frame {stats["frame"]} · region {w}×{h}+{x}+{y} · {fmt} · {mode}.',
                 f"Checked {positions} of {w*h} positions. Measured {pixels} pixels.",
                 "Y is Rec.601 luma. Shares at 0 and 255 are relative to measured pixels."]
    for channel, data in stats["levels"].items():
        if pixels:
            lines.append(f'{channel}  {data["min"]}…{data["max"]} · '
                         f'0: {data["at_0_pct"]:.5g}% ({data["at_0"]}) · '
                         f'255: {data["at_255_pct"]:.5g}% ({data["at_255"]})')
    if not pixels:
        lines.append("В проверенных позициях нет измеряемых пикселей." if language == "ru"
                     else "No measurable pixels at the checked positions.")
    return "\n".join(lines)


def build_scope(image, preset, *, frame, rect, sampling, scales, captions, width, height,
                tone_layout, channel_layout, histogram_layout, language, org, convert):
    # Import here: the renderer uses the projection model and color constants.
    from ._scope_render import render

    org.stress()
    for name, value in (("tone_layout", tone_layout), ("channel_layout", channel_layout),
                        ("histogram_layout", histogram_layout)):
        if value is not None:
            _choice(value, COLOR_SCOPE_LAYOUTS[name], name)
    panels = _panels(preset, tone_layout, channel_layout, histogram_layout)
    _choice(sampling, ("fast", "full"), "sampling")
    _choice(language, ("en", "ru"), "language")
    if type(scales) is not bool or type(captions) is not bool:
        raise ValueError("scales and captions must be boolean")
    card = len(panels) > 1
    w = (1120 if card else 704) if width is None else _integer(width, "width", org)
    h = (840 if card else 440) if height is None else _integer(height, "height", org)
    min_w, min_h = (640, 480) if card else (320, 256)
    if w < min_w or h < min_h:
        raise ValueError(f"output size for {preset} must be at least {min_w}x{min_h}")
    org.require_geometry(w, h, "bgr8")
    source = _source_frame(image, frame, org)
    region = _region(rect, source, org)
    area = region.width * region.height
    grid = _sample_grid(region.width, region.height) if sampling == "fast" and area > _FAST_POSITIONS else None
    count = grid[0] * grid[1] if grid else area
    source_format = source.pixel_format
    fmt = source_format
    with org.scope():
        if format_bits(fmt) != 8:
            fmt = "gray8" if format_channels(fmt) == 1 else "bgra8" if has_alpha(fmt) else "bgr8"
            source = convert(source, fmt, homeostasis=org)
            org.charge(output_bytes(source.width, source.height, fmt))
        data, included = _accumulate(source, region, grid, count, panels, org)
        if fmt != source_format:
            org.release(len(source.data))
            del source
        stats = {
            "frame": int(frame), "rect": list(region), "source_format": source_format,
            "analyzed_format": fmt, "sampling": "sampled" if grid else "full",
            "positions": count, "pixels": included, "levels": _readings(data.histogram, included, org),
        }
        graphic = render(panels, data, region, w, h, scales, captions, language, org)
        return ColorScopeResult(graphic, stats, _summary(stats, language, org))
