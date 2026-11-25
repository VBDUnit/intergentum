# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Поля и шкалы PNG-спектрограммы по геометрии и палитре microaudio."""
from dataclasses import dataclass
import math

from modules.video_audio.lib import microimg

BACKGROUND = bytes((30, 24, 20, 255))
INK = (245, 245, 245, 255)
TICK = bytes((144, 132, 122, 255))
SUMMARY = 'video_audio.spectrogram_summary'
CHANNEL_ROLES = {'left': 'L', 'right': 'R', 'center': 'C', 'lfe': 'LFE', 'front_left': 'FL', 'front_right': 'FR',
                 'surround_left': 'SL', 'surround_right': 'SR', 'rear_left': 'RL', 'rear_right': 'RR'}


@dataclass(frozen=True)
class Layout:
    width: int
    height: int
    font: int
    left: int
    top: int
    right: int
    bottom: int

    @property
    def plot_size(self):
        return self.width - self.left - self.right, self.height - self.top - self.bottom

    def readable_at(self, width, height, channels):
        plot_width, plot_height = self.plot_size
        band_height = (plot_height - channels + 1) // channels
        font = _frequency_font(self.font, band_height)
        scale = min(width / self.width, height / self.height)
        return font * scale >= 12 and band_height >= 2.25 * font and plot_width * scale >= 144


def canvas(pixels):
    """Полотно спектрограммы площадью около `pixels`, вдвое шире высоты."""
    height = max(32, math.isqrt(max(2048, pixels) // 2))
    return height * 2, height


def layout(width, height, pixels, channels):
    """Уместить поля и по возможности дать каждой полосе место для нескольких подписей."""
    font = max(12, min(28, round(width / 59)))
    vertical_padding = 7 * font
    height = max(height, min(pixels // 224, channels * (font * 7 // 4) + vertical_padding))
    width = min(width, pixels // height)
    font = max(12, min(font, round(width / 32)))
    return Layout(width, height, font, 7 * font, 3 * font, 6 * font, 4 * font)


def _seconds(milliseconds):
    return f'{milliseconds / 1000:.6f}'.rstrip('0').rstrip('.')


def _frequency(hz):
    return f'{hz / 1000:g} kHz' if hz >= 1000 else f'{hz:g} Hz'


def _frequency_font(font, height):
    return min(font, max(1, height * 3 // 4), max(10, (height - 1) * 4 // 9))


def _scale_rows(canvas, layout, band):
    """Разместить деления в пределах одной полосы, отсекая тесные по высоте подписи."""
    top, bottom = layout.top + band['y_top'], layout.top + band['y_bottom']
    axis = band['axis']
    height = bottom - top + 1
    font = min(layout.font, max(1, height * 3 // 4))
    index = str(band['channel_index'] + 1)
    role = CHANNEL_ROLES.get(band['channel_role'])
    label = f'{index} {role}' if role else index
    if microimg.measure_text(label, font).advance_w > 3 * layout.font:
        label = index
    microimg.draw_text(canvas, layout.width, layout.height, layout.font // 4, (top + bottom) // 2, INK,
                       label, font, v_align='middle', fmt='bgra8')
    # Две крайние подписи имеют пространство под текст и зазор между строками.
    font = _frequency_font(layout.font, height)
    inset = font // 2
    candidates = [(top, axis['freq_top']), (bottom, axis['freq_bottom'])]
    candidates.extend((layout.top + tick['y'], tick['freq']) for tick in axis['ticks'])
    used = []
    for y, hz in candidates:
        center = max(top + inset, min(bottom - inset, y))
        if any(abs(center - other) < font * 5 / 4 for other in used):
            continue
        used.append(center)
        offset = (y * layout.width + layout.left - 6) * 4
        canvas[offset:offset + 24] = TICK * 6
        microimg.draw_text(canvas, layout.width, layout.height, layout.left - 10, center, INK,
                           _frequency(hz), font, h_align='right', v_align='middle', fmt='bgra8')


def _time_axis(canvas, layout, axis, origin_ms, time_basis):
    plot_width, plot_height = layout.plot_size
    ticks = [(0, axis['start_ms']), (plot_width - 1, axis['end_ms'])]
    ticks.extend((tick['x'], tick['ms']) for tick in axis['ticks'])
    y = layout.top + plot_height
    used = []
    for pos, ms in ticks:
        label = _seconds(origin_ms + ms)
        half = (microimg.measure_text(label, layout.font).advance_w + layout.font) / 2
        x = round(max(half, min(layout.width - half, layout.left + pos)))
        if any(abs(x - other) < half + other_half for other, other_half in used):
            continue
        used.append((x, half))
        for row in range(y, y + 6):
            offset = (row * layout.width + layout.left + pos) * 4
            canvas[offset:offset + 4] = TICK
        microimg.draw_text(canvas, layout.width, layout.height, x, y + 8, INK, label, layout.font,
                           h_align='center', fmt='bgra8')
    label = {'edited': 'Edited time (s)', 'video': 'Video time (s)', 'fragment': 'Fragment time (s)'}.get(
        time_basis, 'Time (s)')
    microimg.draw_text(canvas, layout.width, layout.height, layout.left + plot_width // 2,
                       y + layout.font * 2, INK, label, layout.font, h_align='center', fmt='bgra8')


def _legend(canvas, layout, legend):
    plot_width, plot_height = layout.plot_size
    x = layout.left + plot_width + layout.font
    bar_width = max(8, layout.font)
    stops = list(zip(legend['palette'], legend['palette'][1:]))
    for row in range(plot_height):
        fraction = 1 - row / max(1, plot_height - 1)
        low, high = next((pair for pair in stops if fraction <= pair[1][0]), stops[-1])
        t = (fraction - low[0]) / (high[0] - low[0])
        color = bytes(int(255 * (a + (b - a) * t) + 0.5) for a, b in zip(low[1:], high[1:]))
        offset = ((layout.top + row) * layout.width + x) * 4
        canvas[offset:offset + bar_width * 4] = color * bar_width
    divisions = max(1, min(6, plot_height // (2 * layout.font)))
    for index in range(divisions + 1):
        fraction = index / divisions
        level = legend['db_ceiling'] - legend['db_range'] * fraction
        y = layout.top + round((plot_height - 1) * fraction)
        microimg.draw_text(canvas, layout.width, layout.height, x + bar_width + 8, y, INK,
                           f'{level:g}', layout.font, v_align='middle', fmt='bgra8')
    microimg.draw_text(canvas, layout.width, layout.height, x, layout.top // 2,
                       INK, 'dBFS', layout.font, v_align='middle', fmt='bgra8')


def _interval(metadata, origin_ms):
    shown = metadata['time']
    start = _seconds(origin_ms + shown['start_ms'])
    end = _seconds(origin_ms + shown['end_ms'])
    window = metadata['bands'][0]['axis']['fft_size'] * 1000 / metadata['sample_rate']
    return f'{start} - {end} s', window


def summary(metadata, origin_ms, time_basis):
    interval, window = _interval(metadata, origin_ms)
    basis = {'edited': 'edited audio', 'video': 'source video', 'fragment': 'extracted fragment'}.get(
        time_basis, 'audio')
    return (f'Spectrogram image. {interval} on the {basis} timeline. '
            f'{metadata["channel_count"]} channel(s), FFT window {window:.3g} ms. '
            'A text rendering of this image describes pixels. '
            'Use audio_spectrogram on the saved audio attachment for native analysis when available.')


def _guide(canvas, layout, metadata, origin_ms):
    plot_width, _ = layout.plot_size
    interval, window = _interval(metadata, origin_ms)
    for text in (f'{interval} | FFT window {window:.3g} ms', interval):
        if microimg.measure_text(text, layout.font).advance_w <= plot_width:
            microimg.draw_text(canvas, layout.width, layout.height, layout.left, layout.font // 3, INK,
                               text, layout.font, fmt='bgra8')
            break
    guide = 'Time right | Frequency up | Level by color'
    if microimg.measure_text(guide, layout.font).advance_w <= plot_width:
        microimg.draw_text(canvas, layout.width, layout.height, layout.left, layout.font * 3 // 2, INK,
                           guide, layout.font, fmt='bgra8')
    microimg.draw_text(canvas, layout.width, layout.height, layout.font // 4, layout.font * 3 // 2, INK,
                       'Ch', layout.font, fmt='bgra8')


def draw(layout, plot, metadata, origin_ms, time_basis=None):
    """Сохранить поле спектра и отрисовать каждую шкалу на своём поле."""
    width, height, _, pixels = plot
    canvas = bytearray(BACKGROUND * (layout.width * layout.height))
    microimg.blit(canvas, layout.width, layout.height, pixels, width, height, layout.left, layout.top, 4)
    for band in metadata['bands']:
        _scale_rows(canvas, layout, band)
        y = layout.top + band['y_bottom']
        offset = (y * layout.width + layout.left - 8) * 4
        canvas[offset:offset + 32] = TICK * 8
    _time_axis(canvas, layout, metadata['time'], origin_ms, time_basis)
    _legend(canvas, layout, metadata['bands'][0]['axis']['color_legend'])
    _guide(canvas, layout, metadata, origin_ms)
    return layout.width, layout.height, canvas
