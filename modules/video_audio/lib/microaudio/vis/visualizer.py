# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Визуализация: форма волны и спектрограмма в байтовый буфер пикселей."""
import array
import math
import struct
import sys as _sys
from ..core.common import (ArgumentError, DEFAULT, Track, beast)
from ..core.formats import _finite_pcm
from ..dsp.fft import (rfft)
from ..dsp.tools import (gain)

# ==========================================================================
# ВИЗУАЛИЗАЦИЯ: waveform + спектрограмма прямо в байтовый буфер (BGRA 8/16/32 бит на канал)
# ==========================================================================
# Не пишет файлов и не кодирует картинок: рисует пиксели в переданный (w,h,fmt,data) или
# созданный буфер и отдаёт метаданные координат (время/амплитуда/частота/цвет->дБ) для шкал.
# ВЕГЕТАТИВКА (поверхность обработки, но вызывающий рулит размерами -- бояться обязаны):
#   touch на render (крупная операция API); битовые гейты размеров холста ДО арифметики;
#   страх абсурдной ширины/высоты/fft_size/палитры (fear_value); пиксель и отсчёт -- дёшевы
#   (stress грубо); FFT оплачивается наперёд грубо; кортизол -- созданный буфер
#   (живёт с результатом) и хранилище столбцов спектрограммы (снимается после полосы).
# ПАМЯТЬ: отсчёты НЕ распаковываются в список: min/max столбца -- через memoryview.cast на
#   уровне C, спектрограмма берёт только окна FFT (распаковка часа стерео 48 кГц в список float
#   заняла бы ~5.5 ГБ на канал).

_VIS_FORMATS = {'bgra8': (4, 255, 'B'), 'bgra16': (8, 65535, 'H'), 'bgra32': (16, 4294967295, 'I')}

_VIS_CAST = {'s16': ('h', 1.0 / 32768.0, 0.0), 's32': ('i', 1.0 / 2147483648.0, 0.0),
             'f32': ('f', 1.0, 0.0), 'f64': ('d', 1.0, 0.0), 'u8': ('B', 1.0 / 128.0, 128.0)}


class _VisSource:
    """Доступ к отсчётам дорожки без распаковки целиком. Нормировка в -1..+1."""
    __slots__ = ('track', 'n', 'view', 'scale', 'off', 'bps', 'fmt')

    def __init__(self, track):
        import sys as _sys
        self.track = track
        self.fmt = track.sample_format
        self.bps = track.bytes_per_sample
        self.n = track.sample_count
        self.view = None
        c = _VIS_CAST.get(self.fmt)
        if c is not None and _sys.byteorder == 'little':
            mv = memoryview(track.samples)
            self.view = mv[:self.n * self.bps].cast(c[0])
            self.scale = c[1]
            self.off = c[2]
        else:
            self.scale = 1.0
            self.off = 0.0

    def _slow(self, a, b, step=1):
        out = []
        raw = self.track.samples
        bps = self.bps
        for i in range(a, b, step):
            o = i * bps
            if self.fmt == 's24':
                v = raw[o] | raw[o + 1] << 8 | raw[o + 2] << 16
                if v & 0x800000:
                    v -= 0x1000000
                out.append(v / 8388608.0)
            elif self.fmt == 's16':
                out.append(struct.unpack_from('<h', raw, o)[0] / 32768.0)
            elif self.fmt == 's32':
                out.append(struct.unpack_from('<i', raw, o)[0] / 2147483648.0)
            elif self.fmt == 'f32':
                out.append(_finite_pcm(struct.unpack_from('<f', raw, o)[0]))
            elif self.fmt == 'f64':
                out.append(_finite_pcm(struct.unpack_from('<d', raw, o)[0]))
            elif self.fmt == 'u8':
                out.append((raw[o] - 128) / 128.0)
            else:
                out.append(0.0)
        return out

    def minmax(self, a, b, step=1):
        if b <= a:
            return 0.0, 0.0
        if self.view is not None:
            seg = self.view[a:b:step]
            if self.fmt in ('f32', 'f64'):
                low = high = _finite_pcm(seg[0])
                for sample in seg[1:]:
                    sample = _finite_pcm(sample)
                    low, high = min(low, sample), max(high, sample)
                return low, high
            return (min(seg) - self.off) * self.scale, (max(seg) - self.off) * self.scale
        v = self._slow(a, b, step)
        return min(v), max(v)

    def values(self, a, b):
        if self.view is not None:
            if self.fmt in ('f32', 'f64'):
                return [_finite_pcm(x) for x in self.view[a:b]]
            sc = self.scale
            off = self.off
            return [(x - off) * sc for x in self.view[a:b]]
        return self._slow(a, b)

    def window(self, a, n):
        """n отсчётов с позиции a (за пределами трека -- нули)."""
        lo = max(0, a)
        hi = min(self.n, a + n)
        v = self.values(lo, hi) if hi > lo else []
        return [0.0] * (lo - a) + v + [0.0] * (n - (lo - a) - len(v))


def _vis_palette_lookup(palette, t):
    """Линейная интерполяция по опорам [(pos,b,g,r,a),...]. t -- 0..1."""
    if t <= palette[0][0]:
        p = palette[0]
        return (p[1], p[2], p[3], p[4])
    if t >= palette[-1][0]:
        p = palette[-1]
        return (p[1], p[2], p[3], p[4])
    lo = palette[0]
    for hi in palette[1:]:
        if t <= hi[0]:
            span = hi[0] - lo[0]
            f = 0.0 if span <= 0 else (t - lo[0]) / span
            g = 1.0 - f
            return (lo[1] * g + hi[1] * f, lo[2] * g + hi[2] * f, lo[3] * g + hi[3] * f, lo[4] * g + hi[4] * f)
        lo = hi
    p = palette[-1]
    return (p[1], p[2], p[3], p[4])


_VIS_DEFAULT_PALETTE = [      # inferno-подобная (как спектрограмма Audition); опоры (позиция 0..1, b, g, r, a), цвет 0..1
    (0.00, 0.00, 0.00, 0.00, 1.0),
    (0.15, 0.25, 0.00, 0.15, 1.0),
    (0.35, 0.45, 0.05, 0.55, 1.0),
    (0.55, 0.20, 0.15, 0.85, 1.0),
    (0.75, 0.05, 0.45, 1.00, 1.0),
    (1.00, 0.55, 0.95, 1.00, 1.0),
]


def _vis_window(kind, n):
    if kind == 'rectangular' or n < 2:
        return [1.0] * n
    N = n - 1
    tp = 2.0 * math.pi
    if kind == 'hann':
        return [0.5 - 0.5 * math.cos(tp * i / N) for i in range(n)]
    if kind == 'hamming':
        return [0.54 - 0.46 * math.cos(tp * i / N) for i in range(n)]
    if kind == 'blackman':
        return [0.42 - 0.5 * math.cos(tp * i / N) + 0.08 * math.cos(2 * tp * i / N) for i in range(n)]
    if kind != 'blackman-harris':
        raise ArgumentError('unknown window %r' % (kind,))
    a0, a1, a2, a3 = 0.35875, 0.48829, 0.14128, 0.01168
    return [a0 - a1 * math.cos(tp * i / N) + a2 * math.cos(2 * tp * i / N) - a3 * math.cos(3 * tp * i / N) for i in range(n)]


def _vis_check_color(c, name):
    if not isinstance(c, (tuple, list)) or len(c) != 4:
        raise ArgumentError('%s must be (b,g,r,a) in 0..1' % name)
    for v in c:
        if not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ArgumentError('%s components must be finite numbers' % name)


class AudioVisualizer:
    """База визуализаторов: формат пикселя, фон, сетка, полосы каналов, буфер, метаданные.

    pixel_format: 'bgra8' | 'bgra16' | 'bgra32' -- бит НА КАНАЛ (4 канала B,G,R,A, little-endian,
    без страйда). Цвета -- кортежи (b,g,r,a) в 0.0..1.0 (одна палитра для любой битности).
    render(audio, target, start_ms=None, end_ms=None, channel=-1, state=None, limits=DEFAULT)
      target: (w, h) -- создать буфер; (w, h, fmt, data) -- рисовать в свой.
      -> ((w, h, fmt, data), meta). meta -- координаты для шкал (время/амплитуда/частота/цвет)."""

    def __init__(self, pixel_format='bgra8'):
        if pixel_format not in _VIS_FORMATS:
            raise ArgumentError('pixel_format must be bgra8/bgra16/bgra32, got %r' % (pixel_format,))
        self.pixel_format = pixel_format
        self.bg_color = (0.0, 0.0, 0.0, 1.0)
        self.grid = False
        self.grid_color = (0.0, 0.35, 0.0, 1.0)
        self.grid_step_x = 0
        self.grid_step_y = 0
        self.channel_padding = 1
        self.divider = False
        self.divider_color = (0.2, 0.2, 0.2, 1.0)

    def _bpp(self):
        return _VIS_FORMATS[self.pixel_format][0]

    def _pack(self, color):
        bpp, m, code = _VIS_FORMATS[self.pixel_format]
        v = []
        for c in color:
            x = int(c * m + 0.5)
            v.append(0 if x < 0 else (m if x > m else x))
        return struct.pack('<4' + code, *v)

    def _resolve_target(self, target, h):
        if not isinstance(target, (tuple, list)) or len(target) not in (2, 4):
            raise ArgumentError('target must be (w, h) or (w, h, fmt, data)')
        w, hh = target[0], target[1]
        if not isinstance(w, int) or not isinstance(hh, int) or isinstance(w, bool) or isinstance(hh, bool):
            raise ArgumentError('width/height must be int')
        h.fear_bits(w, 20, 'vis.width')          # длинные числа из API -- ДО арифметики
        h.fear_bits(hh, 20, 'vis.height')
        if w <= 0 or hh <= 0:
            raise ArgumentError('width/height must be positive')
        h.fear_value(w, 65536, 64, 'vis.width')   # 8K..16K честно; сотни тысяч -- кусает; 10^7 -- смерть
        h.fear_value(hh, 65536, 64, 'vis.height')
        if len(target) == 4:
            fmt, data = target[2], target[3]
            if fmt not in _VIS_FORMATS:
                raise ArgumentError('buffer pixel_format invalid: %r' % (fmt,))
            self.pixel_format = fmt
            need = w * hh * self._bpp()
            if not isinstance(data, (bytearray, memoryview)):
                raise ArgumentError('buffer data must be writable (bytearray/memoryview)')
            if len(data) < need:
                raise ArgumentError('buffer too small: have %d bytes, need %d (%dx%d %s)' % (len(data), need, w, hh, fmt))
            return w, hh, fmt, data
        return w, hh, self.pixel_format, h.alloc_bytes(w * hh * self._bpp())   # кортизол: живёт с результатом

    # --- примитивы
    def _fill(self, data, w, y0, y1, packed):
        row = packed * w
        rb = len(row)
        for y in range(y0, y1 + 1):
            data[y * rb:(y + 1) * rb] = row

    def _hline(self, data, w, hh, x0, x1, y, packed, bpp):
        if y < 0 or y >= hh:
            return
        if x0 > x1:
            x0, x1 = x1, x0
        x0 = max(0, x0)
        x1 = min(w - 1, x1)
        if x1 < x0:
            return
        o = (y * w + x0) * bpp
        seg = packed * (x1 - x0 + 1)
        data[o:o + len(seg)] = seg

    def _vline(self, data, w, hh, x, y0, y1, packed, bpp):
        if x < 0 or x >= w:
            return
        if y0 > y1:
            y0, y1 = y1, y0
        y0 = max(0, y0)
        y1 = min(hh - 1, y1)
        stride = w * bpp
        o = (y0 * w + x) * bpp
        for _ in range(y1 - y0 + 1):
            data[o:o + bpp] = packed
            o += stride

    def _line(self, data, w, hh, x0, y0, x1, y1, packed, bpp):
        dx = abs(x1 - x0)
        dy = -abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx + dy
        while True:
            if 0 <= x0 < w and 0 <= y0 < hh:
                o = (y0 * w + x0) * bpp
                data[o:o + bpp] = packed
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    # --- каналы/время
    def _tracks_of(self, audio):
        if isinstance(audio, Track):
            return [audio]
        if hasattr(audio, 'tracks'):
            return list(audio.tracks)
        if isinstance(audio, (list, tuple)):
            return list(audio)
        raise ArgumentError('audio must be Sound, Track or list of Track')

    def _bands(self, tracks, channel, hh):
        if channel is None or channel < 0:
            idx = list(range(len(tracks)))
        else:
            if channel >= len(tracks):
                raise ArgumentError('channel %d out of range (have %d)' % (channel, len(tracks)))
            idx = [channel]
        n = len(idx)
        if n == 0:
            return []
        pad = max(0, int(self.channel_padding))
        if pad * (n - 1) >= hh:
            pad = 0
        band_h = max(1, (hh - pad * (n - 1)) // n)
        out = []
        for j, ci in enumerate(idx):
            y_top = min(hh - 1, j * (band_h + pad))
            y_bot = hh - 1 if j == n - 1 else min(hh - 1, y_top + band_h - 1)
            out.append((tracks[ci], ci, y_top, y_bot))
        return out

    @staticmethod
    def _ms_to_index(ms, sr, total, default):
        if ms is None:
            return default
        if not isinstance(ms, (int, float)) or isinstance(ms, bool) or not math.isfinite(ms):
            raise ArgumentError('start_ms/end_ms must be finite numbers')
        x = ms / 1000.0 * sr
        if x <= 0:                                # клампим ДО перевода в целое (огромный float -> длинное int)
            return 0
        if x >= total:
            return total
        return int(round(x))

    def _time_ticks(self, start_ms, end_ms, w):
        span = end_ms - start_ms
        if span <= 0 or w < 2:
            return []
        span_s = span / 1000.0
        steps = [0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600]
        step = steps[-1]
        for s in steps:
            if span_s / s <= 15:
                step = s
                break
        ticks = []
        t = math.ceil((start_ms / 1000.0) / step) * step
        end = end_ms / 1000.0 + 1e-9
        while t <= end and len(ticks) < 64:
            x = int(round((t - start_ms / 1000.0) / span_s * (w - 1)))
            mm = int(t // 60)
            ticks.append({'ms': t * 1000.0, 'x': x, 'label': '%d:%04.1f' % (mm, t - mm * 60)})
            t += step
        return ticks

    # --- шаблон
    def render(self, audio, target, start_ms=None, end_ms=None, channel=-1, state=None, limits=DEFAULT):
        h = beast(state, limits)
        h.touch('vis.render')
        for nm in ('bg_color', 'grid_color', 'divider_color'):
            _vis_check_color(getattr(self, nm), nm)
        self._check_props()
        w, hh, fmt, data = self._resolve_target(target, h)
        bpp = self._bpp()
        h.stress(w * hh, 'vis.pixels')                    # пиксель дёшев
        self._fill(data, w, 0, hh - 1, self._pack(self.bg_color))
        if self.grid:
            sx = self.grid_step_x
            sy = self.grid_step_y
            for v, nm in ((sx, 'grid_step_x'), (sy, 'grid_step_y')):
                if not isinstance(v, int) or v < 0:
                    raise ArgumentError('%s must be int >= 0' % nm)
            gp = self._pack(self.grid_color)
            if sx:
                h.stress((w // sx + 1) * hh, 'vis.grid')
                for x in range(0, w, sx):
                    self._vline(data, w, hh, x, 0, hh - 1, gp, bpp)
            if sy:
                h.stress((hh // sy + 1) * w, 'vis.grid')
                for y in range(0, hh, sy):
                    self._hline(data, w, hh, 0, w - 1, y, gp, bpp)
        tracks = self._tracks_of(audio)
        h.fear_value(len(tracks), 256, 1, 'vis.channels', power=3)
        bands = self._bands(tracks, channel, hh)
        meta_bands = []
        sr0 = bands[0][0].sample_rate if bands else 0
        eff = (0.0, 0.0)
        for (tr, ci, y_top, y_bot) in bands:
            total = tr.sample_count
            i0 = self._ms_to_index(start_ms, tr.sample_rate, total, 0)
            i1 = self._ms_to_index(end_ms, tr.sample_rate, total, total)
            if i1 < i0:
                i1 = i0
            if tr is bands[0][0]:
                eff = (i0 / tr.sample_rate * 1000.0, i1 / tr.sample_rate * 1000.0)
            src = _VisSource(tr)
            with h.scope():                               # временная память полосы -- снимается
                axis = self._draw_band(data, w, hh, src, tr.sample_rate, y_top, y_bot, i0, i1, h)
            meta_bands.append({'channel_index': ci, 'channel_role': tr.channel_role, 'y_top': y_top,
                               'y_bottom': y_bot, 'center_y': (y_top + y_bot) // 2, 'axis': axis})
        if self.divider and len(bands) > 1:
            dp = self._pack(self.divider_color)
            for (_t, _c, y_top, _b) in bands[1:]:
                self._hline(data, w, hh, 0, w - 1, y_top - 1, dp, bpp)
        meta = {'kind': self._kind(), 'width': w, 'height': hh, 'pixel_format': fmt,
                'channel_count': len(bands), 'channel_padding': self.channel_padding, 'sample_rate': sr0,
                'time': {'start_ms': eff[0], 'end_ms': eff[1], 'x_left': 0, 'x_right': w - 1,
                         'ticks': self._time_ticks(eff[0], eff[1], w)},
                'bands': meta_bands}
        return (w, hh, fmt, data), meta

    def _check_props(self):
        pass

    def _kind(self):
        return 'base'

    def _draw_band(self, data, w, hh, src, sr, y_top, y_bot, i0, i1, h):
        raise NotImplementedError


class WaveformVisualizer(AudioVisualizer):
    """Форма волны как в Audition: сами отсчёты ломаной (приближение) или min/max столбца
    (отдаление -- сливается в заливку, контур = огибающая); линия нуля по центру полосы."""

    def __init__(self, pixel_format='bgra8'):
        super().__init__(pixel_format)
        self.wave_color = (0.0, 0.55, 1.0, 1.0)       # оранжевый (BGRA)
        self.zero_line = True
        self.zero_line_color = (0.0, 0.0, 0.6, 1.0)   # красный
        self.samples_per_column = 0                    # 0 -- все отсчёты столбца; N -- выборка ~N
        self.amp_mode = 'fullscale'                    # 'fullscale' | 'auto'
        self.line_thickness = 1

    def _kind(self):
        return 'waveform'

    def _check_props(self):
        _vis_check_color(self.wave_color, 'wave_color')
        _vis_check_color(self.zero_line_color, 'zero_line_color')
        if self.amp_mode not in ('fullscale', 'auto'):
            raise ArgumentError("amp_mode must be 'fullscale' or 'auto'")
        for nm in ('samples_per_column', 'line_thickness'):
            v = getattr(self, nm)
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                raise ArgumentError('%s must be int >= 0' % nm)

    def _draw_band(self, data, w, hh, src, sr, y_top, y_bot, i0, i1, h):
        bpp = self._bpp()
        band_h = y_bot - y_top + 1
        cy = (y_top + y_bot) // 2
        half = max(1.0, band_h / 2.0 - 1.0)
        if self.zero_line:
            self._hline(data, w, hh, 0, w - 1, cy, self._pack(self.zero_line_color), bpp)
        n = i1 - i0
        h.stress(n, 'vis.samples')                     # отсчёт дёшев; скан min/max -- на уровне C
        h.stress(w * band_h, 'vis.wave')
        peak = 0.0
        if n > 0:
            lo, hi = src.minmax(i0, i1)
            peak = max(abs(lo), abs(hi))
        scale = 1.0 / peak if (self.amp_mode == 'auto' and peak > 1e-12) else 1.0
        wp = self._pack(self.wave_color)
        th = max(1, min(self.line_thickness, w))

        def y_of(v):
            v *= scale
            v = 1.0 if v > 1.0 else (-1.0 if v < -1.0 else v)
            return int(round(cy - v * half))
        if 0 < n <= w:
            vals = src.values(i0, i1)
            den = n - 1 if n > 1 else 1
            px = py = None
            for k, v in enumerate(vals):
                x = int(round(k / den * (w - 1)))
                y = y_of(v)
                if px is None:
                    self._line(data, w, hh, x, y, x, y, wp, bpp)
                else:
                    self._line(data, w, hh, px, py, x, y, wp, bpp)
                px, py = x, y
        elif n > w:
            spc = self.samples_per_column
            for x in range(w):
                a = i0 + x * n // w
                b = i0 + (x + 1) * n // w
                if b <= a:
                    b = a + 1
                step = (b - a) // spc if (spc and b - a > spc) else 1
                mn, mx = src.minmax(a, b, step)
                ya, yb = y_of(mx), y_of(mn)
                for xx in range(x - (th - 1) // 2, x + th // 2 + 1):
                    self._vline(data, w, hh, xx, ya, yb, wp, bpp)
        amp_top = 1.0 if self.amp_mode == 'fullscale' else (peak if peak > 0 else 1.0)
        return {'type': 'amplitude', 'mode': self.amp_mode, 'amp_top': amp_top, 'amp_bottom': -amp_top,
                'amp_center': 0.0, 'peak': peak, 'scale': scale,
                'ticks': [{'value': v * amp_top, 'y': int(round(cy - v * half)), 'label': '%g' % (v * amp_top)}
                          for v in (1.0, 0.5, 0.0, -0.5, -1.0)],
                'dbfs_ticks': [{'db': db, 'y_top_side': cy - int(round(10 ** (db / 20.0) * half)),
                                'y_bottom_side': cy + int(round(10 ** (db / 20.0) * half)), 'label': '%g' % db}
                               for db in (0.0, -6.0, -12.0, -21.0)]}


class SpectreVisualizer(AudioVisualizer):
    """Спектрограмма как в Audition: STFT, лог/линейная ось частот, fixed/auto диапазон дБ,
    палитра-градиент. Магнитуда нормирована на когерентный gain окна: синус полной шкалы = 0 dBFS.
    bgra32 -- цвет считается точно на каждый пиксель (без квантования палитры).
    palette -- список опор (позиция 0..1 по возрастанию, b, g, r, a): пятёрки, первым полем позиция."""

    def __init__(self, pixel_format='bgra8'):
        super().__init__(pixel_format)
        self.fft_size = 4096
        self.window = 'blackman-harris'
        self.freq_scale = 'log'
        self.db_mode = 'fixed'
        self.db_range = 132.0
        self.db_ceiling = 0.0
        self.min_freq = 20.0
        self.palette = list(_VIS_DEFAULT_PALETTE)

    def _kind(self):
        return 'spectrogram'

    def _check_props(self):
        fs = self.fft_size
        if not isinstance(fs, int) or isinstance(fs, bool) or fs < 16 or fs & (fs - 1):
            raise ArgumentError('fft_size must be a power of two >= 16')
        if self.freq_scale not in ('log', 'linear'):
            raise ArgumentError("freq_scale must be 'log' or 'linear'")
        if self.db_mode not in ('fixed', 'auto'):
            raise ArgumentError("db_mode must be 'fixed' or 'auto'")
        for nm in ('db_range', 'db_ceiling', 'min_freq'):
            v = getattr(self, nm)
            if not isinstance(v, (int, float)) or not math.isfinite(v):
                raise ArgumentError('%s must be a finite number' % nm)
        if self.db_range <= 0 or self.min_freq <= 0:
            raise ArgumentError('db_range and min_freq must be > 0')
        pal = self.palette
        if not isinstance(pal, (list, tuple)) or len(pal) < 1:
            raise ArgumentError('palette must be a non-empty list of (pos,b,g,r,a)')
        prev = -1.0
        for e in pal:
            if not isinstance(e, (tuple, list)) or len(e) != 5 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in e):
                raise ArgumentError('palette entries must be (pos,b,g,r,a) finite numbers')
            if e[0] < prev:
                raise ArgumentError('palette positions must be ascending')
            prev = e[0]

    def _freq_to_y(self, f, nyq, y_bot, band_h):
        if band_h < 2:
            return y_bot
        if self.freq_scale == 'log':
            mn = self.min_freq
            frac = 0.0 if f <= mn else math.log(f / mn) / math.log(nyq / mn)
        else:
            frac = f / nyq
        frac = 0.0 if frac < 0 else (1.0 if frac > 1 else frac)
        return int(round(y_bot - frac * (band_h - 1)))

    def _draw_band(self, data, w, hh, src, sr, y_top, y_bot, i0, i1, h):
        bpp = self._bpp()
        band_h = y_bot - y_top + 1
        nyq = sr / 2.0
        fs = self.fft_size
        h.fear_value(fs, 65536, 1024, 'vis.fft_size')          # честно до 32768 (Audition), дальше -- кусает
        h.fear_value(len(self.palette), 1024, 1, 'vis.palette')
        lg = fs.bit_length()
        n = i1 - i0
        h.stress(min(w, n + 1) * fs * lg, 'vis.fft')            # один FFT на уникальный центр окна
        h.stress(w * band_h, 'vis.paint')
        win = _vis_window(self.window, fs)
        gain = sum(win) / 2.0 or 1.0
        inv = 1.0 / gain
        n_bins = fs // 2 + 1
        mn = self.min_freq if self.freq_scale == 'log' else 0.0
        if self.freq_scale == 'log' and mn >= nyq:
            mn = nyq / 2.0
        ybin = []
        for r in range(band_h):                                # r=0 -- верх полосы
            frac = (band_h - 1 - r) / (band_h - 1) if band_h > 1 else 0.0
            f = mn * (nyq / mn) ** frac if self.freq_scale == 'log' else frac * nyq
            b = int(f / nyq * (n_bins - 1) + 0.5) if nyq > 0 else 0
            ybin.append(0 if b < 0 else (n_bins - 1 if b > n_bins - 1 else b))
        need = sorted(set(ybin))
        h.charge(w * band_h * 4, 'vis.columns')                # хранилище столбцов (снимется после полосы)
        cols = array.array('f', bytes(w * band_h * 4))
        gmax = -1e30
        eps = 1e-12
        rf = rfft
        previous_center = None
        levels = None
        for x in range(w):
            center = i0 + ((x * n + (w - 1) // 2) // (w - 1) if w > 1 else n // 2)
            if center != previous_center:
                start = center - fs // 2
                lo, hi = max(i0, start), min(i1, start + fs)
                seg = [0.0] * (lo - start) + src.window(lo, hi - lo) + [0.0] * (start + fs - hi)
                transform = rf([seg[k] * win[k] for k in range(fs)])
                dbb = {}
                for b in need:
                    c = transform[b]
                    magnitude = math.sqrt(c.real * c.real + c.imag * c.imag) * inv
                    dbb[b] = 20.0 * math.log10(magnitude + eps)
                gmax = max(gmax, max(dbb.values()))
                levels = array.array('f', (dbb[b] for b in ybin))
                previous_center = center
            base = x * band_h
            cols[base:base + band_h] = levels
        ceil_ = gmax if self.db_mode == 'auto' else float(self.db_ceiling)
        floor_ = ceil_ - float(self.db_range)
        span = ceil_ - floor_
        pal = self.palette
        if self.pixel_format == 'bgra32':
            for r in range(band_h):
                row = bytearray()
                for x in range(w):
                    t = (cols[x * band_h + r] - floor_) / span
                    row += self._pack(_vis_palette_lookup(pal, 0.0 if t < 0 else (1.0 if t > 1 else t)))
                o = (y_top + r) * w * bpp
                data[o:o + len(row)] = row
        else:
            L = 4096 if self.pixel_format == 'bgra8' else 65536
            lut = [self._pack(_vis_palette_lookup(pal, i / (L - 1))) for i in range(L)]
            k = (L - 1) / span
            for r in range(band_h):
                vals = cols[r::band_h]
                idx = [int((v - floor_) * k + 0.5) for v in vals]
                row = b''.join(lut[0 if i < 0 else (L - 1 if i > L - 1 else i)] for i in idx)
                o = (y_top + r) * w * bpp
                data[o:o + len(row)] = row
        del cols
        cands = [20, 50, 100, 200, 300, 500, 1000, 2000, 3000, 5000, 10000, 20000] if self.freq_scale == 'log' \
            else list(range(0, int(nyq) + 1, max(1, int(nyq // 8))))
        ticks = []
        for f in cands:
            if f < mn or f > nyq:
                continue
            ticks.append({'freq': float(f), 'y': self._freq_to_y(f, nyq, y_bot, band_h),
                          'label': ('%dk' % (f // 1000)) if f >= 1000 and f % 1000 == 0 else '%d' % f})
        stops = []
        for i in range(13):
            t = i / 12.0
            stops.append({'db': floor_ + t * span, 't': t, 'color': _vis_palette_lookup(pal, t)})
        return {'type': 'frequency', 'scale': self.freq_scale, 'freq_bottom': mn, 'freq_top': nyq,
                'nyquist': nyq, 'min_freq': self.min_freq, 'fft_size': fs, 'window': self.window,
                'bin_count': n_bins, 'ticks': ticks,
                'color_legend': {'db_ceiling': ceil_, 'db_floor': floor_, 'db_range': float(self.db_range),
                                 'db_mode': self.db_mode, 'palette': list(pal), 'stops': stops}}
