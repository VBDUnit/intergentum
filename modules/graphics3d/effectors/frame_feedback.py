# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Bounded observations of the final display-referred pixels, in the render worker."""
from math import isqrt
from modules.graphics3d.lib.micro3d.scene.lights import hash32, r2_shift

from kernel.entities.meta import AREA_SEMILOCAL
from modules.graphics3d.schema import FrameWarningSettings
from modules.graphics3d.lib import micro3d_masks as masks

FEEDBACK_KEY = 'graphics3d.frame_feedback'
SAMPLE_LIMIT = 64_000


def positions(width, height):
    if width * height <= SAMPLE_LIMIT:
        for y in range(height):
            for x in range(width):
                yield x, y
        return
    cols = min(width, SAMPLE_LIMIT, max(1, isqrt(SAMPLE_LIMIT * width // height)))
    rows = min(height, SAMPLE_LIMIT // cols)
    for row in range(rows):
        top, bottom = row * height // rows, (row + 1) * height // rows
        for col in range(cols):
            left, right = col * width // cols, (col + 1) * width // cols
            bits = hash32(749, row * cols + col)
            yield left + (bits & 65535) * (right - left) // 65536, top + (bits >> 16) * (bottom - top) // 65536


def central_span(hist, total, tail_percent):
    cut = total * tail_percent / 100
    low = high = 0
    for i, weight in enumerate(hist):
        low += weight
        if low > cut:
            break
    for j in range(255, -1, -1):
        high += hist[j]
        if high > cut:
            break
    return j - i


def observation(pixel, width, height, thresholds=None):
    thresholds = thresholds or FrameWarningSettings()
    luminance = [0] * 256
    channels = [[0] * 256 for _ in range(3)]
    total = dark = bright = count = 0
    for x, y in positions(width, height):
        r, g, b, a = pixel(x, y)
        if not a:
            continue
        count += 1
        total += a
        channels[0][r] += a
        channels[1][g] += a
        channels[2][b] += a
        luma = (54*r + 183*g + 19*b) >> 8
        luminance[luma] += a
        if luma >= thresholds.bright_luma:
            bright += a
        if luma <= thresholds.dark_luma:
            dark += a
    if not total:
        return 'No visible pixels in the sample.'
    if count < min(thresholds.min_visible_samples, width * height):
        return ''
    if 100 * bright >= thresholds.extreme_percent * total:
        return 'Almost all sampled visible pixels are very bright.'
    if 100 * dark >= thresholds.extreme_percent * total:
        return 'Almost all sampled visible pixels are very dark.'
    if max(central_span(hist, total, thresholds.uniform_tail_percent) for hist in channels) <= thresholds.uniform_span:
        return 'Almost all sampled visible pixels have nearly the same colour.'
    if central_span(luminance, total, thresholds.contrast_tail_percent) <= thresholds.contrast_span:
        return 'The sampled frame has low luminance contrast. Check whether this is intentional.'
    return ''


def swatches(pixel, width, height):
    def window(fraction, length, shift):
        span = min(5, length)
        jitter = (shift - 0.5) * 0.016
        start = round((fraction+jitter)*(length-1) - (span-1)/2)
        start = max(0, min(length-span, start))
        return range(start, start+span)

    rows = []
    for fy in (0.05, 0.5, 0.95):
        row = []
        for fx in (0.05, 0.5, 0.95):
            dx, dy = r2_shift(239, len(rows) * 3 + len(row))
            xs, ys = window(fx, width, dx), window(fy, height, dy)
            sums = [0, 0, 0]
            alpha = 0
            for y in ys:
                for x in xs:
                    r, g, b, a = pixel(x, y)
                    alpha += a
                    for i, value in enumerate((r, g, b)):
                        sums[i] += value*a
            code = 'transparent'
            if alpha:
                code = '#' + ''.join(f'{round(value/alpha):02X}' for value in sums)
                if alpha < 255 * len(xs) * len(ys):
                    code += f'{round(alpha/(len(xs)*len(ys))):02X}'
            row.append(code)
        rows.append('  '.join(row))
    return rows


def frame_feedback(chunk, data, picture, frames, shots, parameters, *, budget, bgra=False, series=False):
    mode = parameters.get('color_samples', 'auto')
    markup = parameters['markup']
    technical = markup or parameters['engine'] == 'WORKBENCH'
    if technical and mode != 'always':
        return
    lines = []
    for index, (frame, shot) in enumerate(zip(frames, shots)):
        # In a collage each view has a caption above its tile. Ignore captions and unused cells.
        tile = next(iter(frame.values()))
        width, height = tile.width, tile.height
        cols = picture.width // width
        rows = (len(frames) + cols - 1) // cols
        stride = picture.height // rows
        left = (index % cols) * width
        top = (index // cols + 1) * stride - height

        def pixel(x, y):
            pos = ((top+y)*picture.width + left+x)*4
            r, g, b, a = data[pos:pos+4]
            return (b, g, r, a) if bgra else (r, g, b, a)

        note = ''
        if not technical:
            with budget.scope():
                budget.stress()
                budget.stress_amount(min(width * height, SAMPLE_LIMIT) / 256)
                budget.charge(48 * 1024)  # Four fixed-size histograms, integer bins and references.
                thresholds = FrameWarningSettings(**parameters.get('frame_warnings', {}))
                note = observation(pixel, width, height, thresholds)
        grid = mode == 'always' or (mode == 'auto' and not technical and (note or not (series or len(frames) > 1)))
        if not note and not grid:
            continue
        label = masks.shot_label(shot) or 'auto'
        lines.append(str(label) + (' (markup)' if markup else ' (standard lighting)' if technical else ''))
        if note:
            lines.append(note + ' Check subject coverage and lighting against the intended shot.')
            if frame.render_engine == 'native':
                lines.append('Compare the same scene, view and aspect with get_viewport_screenshot '
                             '(markup=false, hardware=false, max_size=320). If the symptom persists on scanline, '
                             'keep using GPU and inspect the scene. Otherwise check the GPU warnings and material support.')
        if grid:
            budget.stress()
            budget.stress_amount(9 * min(5, width) * min(5, height) / 256)
            lines.extend(['Color samples (5×5 mean sRGB, top to bottom):', *swatches(pixel, width, height)])
    if lines:
        chunk.meta.set(AREA_SEMILOCAL, FEEDBACK_KEY, lines)
