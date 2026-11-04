# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Операции над картинкой либы (`microimg.Animation`) — общие у обработчика `processor_image_apply` и тулов (арх §7,
§9): геометрия, тон, свёртки, рисование, наложение, анимация. Каждая — функция «картинка → новая картинка»: вход не
меняется, кадры анимации обрабатываются все, длительности сохраняются. Сторона без ядра; тела тулов зовут эти функции в
потоке слоя `sync` (тяжёлая работа не душит цикл событий)."""
import array
import math
import sys

from modules.images import limits, parse
from modules.images.lib import microimg

#: Фильтры масштаба: имена канона (Pillow) и имена либы.
FILTERS = {'lanczos': None, 'smooth': None, 'box': 'nearest', 'nearest': 'nearest', 'bilinear': 'bilinear',
           'area': 'area'}
SHAPES = ('rectangle', 'ellipse', 'line', 'polygon', 'arc')


def as_animation(image):
    return microimg.still_animation(image) if isinstance(image, microimg.Frame) else image


def _rebuild(image, frames):
    if len(frames) == 1 and frames[0].meta.duration_ms < 0:
        return microimg.still_animation(frames[0], source_format=image.meta.source_format)
    return microimg.build_animation(frames, direction=image.meta.direction, loop_count=image.meta.loop_count,
                                    source_format=image.meta.source_format)


def _with_timing(frame, like):
    meta = like.meta
    return microimg.make_frame(frame.meta.width, frame.meta.height, frame.meta.pixel_format, frame.data,
                               duration_ms=meta.duration_ms, pixel_aspect=meta.pixel_aspect, dpi_x=meta.dpi_x,
                               dpi_y=meta.dpi_y)


def color_format(fmt):
    """Цветной формат с прозрачностью той же глубины: float остаётся float (канон v26.170), 16 бит — 16, прочее — 8."""
    if microimg.format_kind(fmt) == 'float':
        return 'bgra32f'
    return 'bgra16' if fmt in ('gray16', 'bgr16') else 'bgra8'


def _drawable(frame):
    """Кадр в формате с цветом и прозрачностью — рисовать по серому нечем."""
    fmt = frame.meta.pixel_format
    if fmt in ('bgra8', 'bgra16', 'bgra32f'):
        return frame
    return microimg.convert(frame, color_format(fmt))


def each_frame(image, paint):
    """`paint(graphics, кадр)` по каждому кадру на его полотне."""
    image = as_animation(image)
    out = []
    for frame in image.frames:
        canvas = microimg.Canvas.from_frame(_drawable(frame))
        paint(canvas.graphics(), frame)
        out.append(_with_timing(canvas.to_frame(), frame))
    return _rebuild(image, out)


# --- геометрия ---

def resize(image, width, height, filter='lanczos'):
    image = as_animation(image)
    if filter not in FILTERS:
        raise ValueError(f'filter {filter!r}: use lanczos or box')
    method = FILTERS[filter]
    if method is None:
        method = 'area' if width * height < image.frames[0].meta.width * image.frames[0].meta.height else 'bilinear'
    return microimg.resize(image, width, height, method=method)


def rotate(image, degrees, background=None):
    """Поворот по часовой. Кратный 90 — без потерь; иначе открывшиеся углы — `background`, а без него прозрачные
    (у картинки с альфой) или `fallback` вызывающего."""
    image = as_animation(image)
    turns, rest = divmod(degrees, 90.0)
    if abs(rest) < 1e-9:
        times = int(turns) % 4
        return microimg.rotate90(image, times) if times else image
    angle = math.radians(degrees)
    cos, sin = math.cos(angle), math.sin(angle)
    first = image.frames[0].meta
    width = math.ceil(abs(first.width * cos) + abs(first.height * sin) - 1e-9)
    height = math.ceil(abs(first.width * sin) + abs(first.height * cos) - 1e-9)
    if max(width, height) > limits.SIDE_IN:
        raise ValueError(f'rotate: the result would be {width}x{height}; its long side must be at most '
                         f'{limits.SIDE_IN} px — crop or shrink the image first')
    cx, cy, ncx, ncy = first.width / 2, first.height / 2, width / 2, height / 2
    transform = (cos, sin, -sin, cos, ncx - (cos * cx - sin * cy), ncy - (sin * cx + cos * cy))
    out = []
    for frame in image.frames:
        frame = _drawable(frame)
        source = microimg.Canvas.from_frame(frame)
        target = microimg.Canvas(width, height, frame.meta.pixel_format)
        graphics = target.graphics()
        if background is not None:
            graphics.fill(background)
        graphics.draw_image(source, transform)
        out.append(_with_timing(target.to_frame(), frame))
    return _rebuild(image, out)


def crop(image, x, y, width, height):
    return microimg.crop(as_animation(image), (x, y, width, height))


def flip(image):
    return microimg.flip_v(as_animation(image))


def flop(image):
    return microimg.flip_h(as_animation(image))


#: Пометки EXIF «как держали камеру» (тег 0x0112), при которых снимок лежит не прямо, и те из них, где стороны
#: меняются местами (5…8 — поворот на четверть). Ставит прямо либа: `microimg.upright` (1.2.0+).
EXIF_TURNED = frozenset((2, 3, 4, 5, 6, 7, 8))
EXIF_SIDEWAYS = frozenset((5, 6, 7, 8))


def jpeg_scale(stored_width, stored_height, want_width, want_height):
    """Шаг уменьшенного декода jpeg (либа: 1, 2, 4, 8 — по коэффициентам блоков, без полного раскрытия): самый крупный,
    при котором картинка ещё не меньше нужной по обеим сторонам. Размеры — как лежат в файле; нужные — в той же
    ориентации."""
    scale = 1
    while scale < 8 and stored_width // (scale * 2) >= want_width and stored_height // (scale * 2) >= want_height:
        scale *= 2
    return scale


def exif_orientation(data):
    """Пометка EXIF о повороте снимка по шапке файла (сейчас её отдаёт только jpeg) либо `None`."""
    meta = microimg.probe(data)
    for details in (meta.format_details, meta.frame_metas[0].format_details if meta.frame_metas else None):
        if details is not None and details.get('exif_orientation') is not None:      # словарь только для чтения
            return details['exif_orientation']
    return None


def extent(image, width, height, background=(0, 0, 0, 0), x=0, y=0):
    """Холст другого размера с картинкой в точке `(x, y)`."""
    image = as_animation(image)
    out = []
    for frame in image.frames:
        frame = _drawable(frame)
        target = microimg.Canvas(width, height, frame.meta.pixel_format)
        graphics = target.graphics()
        graphics.fill(background)
        graphics.blit(microimg.Canvas.from_frame(frame), x, y)
        out.append(_with_timing(target.to_frame(), frame))
    return _rebuild(image, out)


# --- тон и цвет ---

def _channel_curve(image, channel, points):
    plane = microimg.extract_channel(image, channel)
    return microimg.insert_channel(image, channel, microimg.apply_curve(plane, points))


def _gain(image, channel, factor):
    """Канал × коэффициент (кривая из двух точек, верх срезается)."""
    return _channel_curve(image, channel, [(0.0, 0.0), (1.0, min(1.0, factor))] if factor <= 1
                          else [(0.0, 0.0), (1.0 / factor, 1.0), (1.0, 1.0)])


def adjust_color(image, brightness=None, contrast=None, saturation=None, temperature=None):
    """Множители яркости, контраста, насыщенности (1 — без изменений) и сдвиг температуры (−1 холодно … +1 тепло)."""
    image = as_animation(image)
    if any(frame.meta.pixel_format.startswith('gray') for frame in image.frames) and (saturation or temperature):
        image = microimg.convert(image, color_format(image.frames[0].meta.pixel_format))
    if brightness is not None and brightness != 1:
        if brightness < 0:
            raise ValueError('brightness: the multiplier must not be negative')
        image = microimg.levels(image, out_white=min(1.0, brightness)) if brightness < 1 else \
            microimg.levels(image, in_white=1.0 / brightness)
    if contrast is not None and contrast != 1:
        image = microimg.contrast(image, max(-0.99, min(0.99, contrast - 1)))
    if saturation is not None and saturation != 1:
        image = _saturate(image, saturation)
    if temperature:
        shift = max(-1.0, min(1.0, temperature)) * 0.25
        image = _gain(_gain(image, 'r', 1 + shift), 'b', 1 - shift)
    return image


def _saturate(image, factor):
    out = []
    for frame in image.frames:
        frame = _drawable(frame)
        if frame.meta.pixel_format != 'bgra8':
            frame = microimg.convert(frame, 'bgra8')
        data = bytearray(frame.data)
        for i in range(0, len(data), 4):
            b, g, r = data[i], data[i + 1], data[i + 2]
            luma = 0.299 * r + 0.587 * g + 0.114 * b
            data[i] = min(255, max(0, round(luma + (b - luma) * factor)))
            data[i + 1] = min(255, max(0, round(luma + (g - luma) * factor)))
            data[i + 2] = min(255, max(0, round(luma + (r - luma) * factor)))
        out.append(_with_timing(microimg.make_frame(frame.meta.width, frame.meta.height, 'bgra8', bytes(data)), frame))
    return _rebuild(image, out)


def curves(image, r=None, g=None, b=None):
    image = as_animation(image)
    if image.frames[0].meta.pixel_format.startswith('gray'):
        image = microimg.convert(image, color_format(image.frames[0].meta.pixel_format))
    for channel, points in (('r', r), ('g', g), ('b', b)):
        if points:
            image = _channel_curve(image, channel, points)
    return image


# --- свёртки и пороги (функции либы над одним кадром) ---

def per_frame(image, operation):
    """`operation(кадр)` → кадр или полотно, по каждому кадру."""
    image = as_animation(image)
    out = []
    for frame in image.frames:
        made = operation(frame)
        out.append(_with_timing(made.to_frame() if isinstance(made, microimg.Canvas) else made, frame))
    return _rebuild(image, out)


def blur(image, radius):
    return per_frame(image, lambda frame: microimg.blur(frame, int(radius)))


def convolve(image, kernel, scale=None, offset=0):
    if len(kernel) != 9:
        raise ValueError('convolve: the kernel is nine numbers, row by row (3x3)')
    return per_frame(image, lambda frame: microimg.convolve(frame, [float(v) for v in kernel], scale, offset))


def sharpen(image, amount=1.0):
    k = float(amount)
    return convolve(image, [0, -k, 0, -k, 1 + 4 * k, -k, 0, -k, 0], scale=1)


def edge(image):
    return per_frame(image, microimg.sobel)


# --- рисование ---

def brush(spec, box=None):
    """Заливка из разбора `parse.paint`: цвет — как есть, градиент — кисть либы под рамку `box`."""
    kind, value = spec
    if kind == 'solid':
        return value
    stops = [(i / (len(value) - 1), colour) for i, colour in enumerate(value)]
    if kind == 'linear':
        return microimg.linear_brush(stops)
    if kind == 'radial':
        return microimg.radial_brush(stops)
    if kind == 'conic':
        return microimg.conic_brush(stops)
    return microimg.corner_brush(*value)


def draw_shape(image, shape, xy, fill=None, outline=None, width=1):
    """Фигура: `rectangle`/`ellipse` — `x1,y1,x2,y2`; `line`/`polygon` — точки; `arc` — `cx,cy,rx,ry` + углы в xy
    (`start`, `sweep` — пятый и шестой числа)."""
    if shape not in SHAPES:
        raise ValueError(f'shape {shape!r}: use one of {", ".join(SHAPES)}')
    values = parse.numbers(xy, what='xy') if isinstance(xy, str) else list(xy)

    def paint(graphics, frame):
        pen = microimg.Pen(outline, width) if outline is not None else None
        if shape in ('rectangle', 'ellipse'):
            if len(values) != 4:
                raise ValueError(f'{shape}: xy is x1,y1,x2,y2')
            x1, y1, x2, y2 = values
            x, y, w, h = min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1)
            if fill is not None:
                (graphics.fill_rect if shape == 'rectangle' else graphics.ellipse)(x, y, w, h, brush(fill))
            if pen is not None:
                (graphics.rect if shape == 'rectangle' else graphics.ellipse_outline)(x, y, w, h, pen)
        elif shape == 'line':
            pts = [(values[i], values[i + 1]) for i in range(0, len(values) - 1, 2)]
            if len(pts) < 2:
                raise ValueError('line: xy needs at least two points')
            graphics.polyline(pts, microimg.Pen(outline if outline is not None else (0, 0, 0, 255), width))
        elif shape == 'polygon':
            pts = [(values[i], values[i + 1]) for i in range(0, len(values) - 1, 2)]
            if len(pts) < 3:
                raise ValueError('polygon: xy needs at least three points')
            if fill is not None:
                graphics.fill_polygon(pts, brush(fill))
            if pen is not None:
                graphics.polyline(pts, pen, closed=True)
        else:
            if len(values) != 6:
                raise ValueError('arc: give cx,cy,rx,ry and the start and sweep angles')
            cx, cy, rx, ry, start, sweep = values
            graphics.arc(cx, cy, rx, ry, start, sweep, microimg.Pen(outline if outline is not None
                                                                    else (0, 0, 0, 255), width))
    return each_frame(image, paint)


def draw_text(image, x, y, text, color=(0, 0, 0, 255), size=16, align='left', valign='top', stroke_width=0,
              stroke_fill=None, bg=None, bg_pad=4, bg_opacity=0.75):
    if align not in ('left', 'center', 'right'):
        raise ValueError('align: left, center or right')
    if valign not in ('top', 'middle', 'baseline', 'bottom'):
        raise ValueError('valign: top, middle, baseline or bottom')

    def paint(graphics, frame):
        graphics.text(x, y, text, size, color, h_align=align, v_align=valign, bg_color=bg, bg_opacity=bg_opacity,
                      bg_pad=bg_pad, outline_color=stroke_fill if stroke_width else None,
                      outline_width=stroke_width)
    return each_frame(image, paint)


# --- наложение ---

def _sprite(overlay, pixel_format, src_rect=None):
    frame = as_animation(overlay).frames[0]
    if src_rect is not None:
        frame = microimg.crop(frame, src_rect)
    if frame.meta.pixel_format != pixel_format:
        frame = microimg.convert(frame, pixel_format)
    return microimg.Canvas.from_frame(frame)


def paste(base, overlay, x, y, mask=None, opacity=1.0, src_rect=None):
    """Вставить первый кадр `overlay` в каждый кадр `base`; `mask` — картинка-маска (яркость = покрытие)."""
    base = as_animation(base)
    coverage = None
    if mask is not None:
        plane = microimg.convert(as_animation(mask).frames[0], 'gray8')
        if src_rect is not None:
            plane = microimg.crop(plane, src_rect) if (plane.meta.width, plane.meta.height) != src_rect[2:] else plane
        coverage = plane.data

    def paint(graphics, frame):
        sprite = _sprite(overlay, graphics.pixel_format, src_rect)
        if coverage is not None and len(coverage) != sprite.width * sprite.height:
            raise ValueError('mask: its size must match the pasted image (or src_rect)')
        graphics.alpha_blit(sprite, int(x), int(y), opacity=opacity, mask=coverage)
    return each_frame(base, paint)


def watermark(image, text=None, mark=None, mode='single', opacity=0.3, color=(255, 255, 255, 255), gap_x=None,
              gap_y=None, wobble=0.0):
    """Водяной знак текстом (одиночная плашка или плитка по диагонали) или картинкой (в правом нижнем углу либо
    плиткой)."""
    if mode not in ('single', 'tile'):
        raise ValueError('mode: single or tile')
    image = as_animation(image)
    if text is not None:
        out = []
        for frame in image.frames:
            frame = _drawable(frame)
            if mode == 'tile':
                made = microimg.tile_watermark(frame, text, color=color[:3], opacity=opacity, gap_x=gap_x,
                                               gap_y=gap_y, wobble=microimg.Wobble(letter_amp=wobble) if wobble
                                               else None)
            else:
                made = microimg.watermark(frame, text, color=color[:3], opacity=opacity)
            out.append(_with_timing(made, frame))
        return _rebuild(image, out)
    first = image.frames[0].meta

    def paint(graphics, frame):
        sprite = _sprite(mark, graphics.pixel_format)
        if mode == 'single':
            graphics.alpha_blit(sprite, first.width - sprite.width, first.height - sprite.height, opacity=opacity)
            return
        step_x = sprite.width + int(gap_x if gap_x is not None else sprite.width)
        step_y = sprite.height + int(gap_y if gap_y is not None else sprite.height)
        for row, top in enumerate(range(0, first.height, step_y)):
            shift = int(wobble * sprite.width * ((row % 3) - 1))
            for left in range(-step_x, first.width, step_x):
                graphics.alpha_blit(sprite, left + shift + (step_x // 2 if row % 2 else 0), top, opacity=opacity)
    return each_frame(image, paint)


def caption(image, text, position='bottom', bg_color=(0, 0, 0, 255), text_color=(255, 255, 255, 255), wrap=True):
    if position not in ('bottom', 'top'):
        raise ValueError('position: bottom or top')
    image = as_animation(image)
    out = []
    for frame in image.frames:
        made = microimg.add_caption(_drawable(frame), text, position=position, bg_color=bg_color[:3],
                                    text_color=text_color[:3], wrap='word' if wrap else 'none')
        out.append(_with_timing(made, frame))
    return _rebuild(image, out)


# --- чтение ---

def sample_colors(image, pts, absolute=False):
    """Цвета в точках: `#RRGGBB` у непрозрачного пикселя, `#RRGGBBAA` у полупрозрачного (альфа не врёт)."""
    frame = microimg.convert(as_animation(image).frames[0], 'bgra8')
    width, height = frame.meta.width, frame.meta.height
    out = []
    for px, py in pts:
        x, y = (px, py) if absolute else (px * (width - 1), py * (height - 1))
        x, y = int(round(x)), int(round(y))
        if not (0 <= x < width and 0 <= y < height):
            raise ValueError(f'point {px},{py} is outside the {width}x{height} image')
        i = (y * width + x) * 4
        b, g, r, a = frame.data[i:i + 4]
        out.append(f'#{r:02X}{g:02X}{b:02X}' + ('' if a == 255 else f'{a:02X}'))
    return out


# --- анимация ---

def animate(frames, direction='forward', loop=0, duration=100):
    if direction not in ('forward', 'pingpong'):
        raise ValueError('direction: forward or pingpong')
    flat = []
    for image in frames:
        flat.extend(as_animation(image).frames)
    if not flat:
        raise ValueError('frames: give at least one image')
    first = flat[0].meta
    out = []
    for frame in flat:
        frame = _drawable(frame)
        if (frame.meta.width, frame.meta.height) != (first.width, first.height):
            frame = microimg.resize(frame, first.width, first.height, method='bilinear')
        if frame.meta.pixel_format != 'bgra8':
            frame = microimg.convert(frame, 'bgra8')
        out.append(microimg.make_frame(frame.meta.width, frame.meta.height, 'bgra8', frame.data,
                                       duration_ms=max(1, int(duration))))
    if direction == 'pingpong' and len(out) > 2:
        out = out + out[-2:0:-1]
    return microimg.build_animation(out, loop_count=int(loop))


def split_frames(image):
    image = as_animation(image)
    return [microimg.still_animation(_with_timing(frame, frame)) for frame in image.frames]


# --- float-сырьё и битность (канон v26.170, решение владельца 03.11) ---

#: Перевод float в целые: `normalize` — диапазон значений кадра → 0…1 (по умолчанию), `clamp` — 0…1 как есть.
MAPPINGS = ('normalize', 'clamp')
#: Отсчёты float-сырья либы — little-endian (`microimg`, реестр форматов: `byte_order = "le"`).
_SWAP = sys.byteorder != 'little'
#: Каналы цвета: у `bgra32f` прозрачность — четвёртый канал, её не растягивают (только 0…1 как есть).
_COLOR = {'gray32f': 1, 'bgra32f': 3}


def _clamp(value):
    """0…1 как есть; NaN — 0 (у либы перевод float → целые на NaN падает), ±∞ — края."""
    if value != value:
        return 0.0
    return 0.0 if value < 0.0 else (1.0 if value > 1.0 else value)


def _unit_frame(frame, mapping):
    fmt = frame.meta.pixel_format
    values = array.array('f')
    values.frombytes(bytes(frame.data))
    if _SWAP:
        values.byteswap()
    channels = microimg.format_channels(fmt)
    color = _COLOR[fmt]
    lanes = [values[index::channels] for index in range(channels)]
    low = high = None
    if mapping == 'normalize':
        finite = [value for lane in lanes[:color] for value in lane if math.isfinite(value)]
        if finite:
            low, high = min(finite), max(finite)
    out = array.array('f', values)
    for index, lane in enumerate(lanes):
        if index < color and low is not None and high > low:
            scale = 1.0 / (high - low)
            mapped = array.array('f', (_clamp((value - low) * scale) if math.isfinite(value)
                                       else (1.0 if value > 0 else 0.0) for value in lane))
        else:
            # `clamp`, прозрачность и кадр без диапазона (все значения равны или не конечны): растягивать нечего —
            # значения как есть в 0…1.
            mapped = array.array('f', (_clamp(value) for value in lane))
        out[index::channels] = mapped
    if _SWAP:
        out.byteswap()
    return _with_timing(microimg.make_frame(frame.meta.width, frame.meta.height, fmt, out.tobytes()), frame)


def to_unit(image, mapping='normalize'):
    """Float-картинка → float-картинка со значениями цвета в 0…1 по `mapping` (каждый кадр — по своему диапазону)."""
    if mapping not in MAPPINGS:
        raise ValueError(f'mapping is one of {", ".join(MAPPINGS)}, got {mapping!r}')
    image = as_animation(image)
    return _rebuild(image, [_unit_frame(frame, mapping) for frame in image.frames])


def depth(image, target, mapping='normalize'):
    """Битность сырья: 8 ↔ 16 бит; float → 8 / 16 бит через `mapping` (`to_unit`, затем 0…1 → целые); целые → float
    (0…1)."""
    if mapping not in MAPPINGS:
        raise ValueError(f'mapping is one of {", ".join(MAPPINGS)}, got {mapping!r}')
    image = as_animation(image)
    if microimg.format_kind(image.frames[0].meta.pixel_format) == 'float' and microimg.format_kind(target) != 'float':
        image = to_unit(image, mapping)
    return microimg.convert(image, target)


# --- инструкция `steps` обработчика ---

def _resize_step(image, step):
    first = image.frames[0].meta
    return resize(image, int(step.get('width_px', first.width)), int(step.get('height_px', first.height)),
                  step.get('filter', 'lanczos'))


STEPS = {
    'resize': _resize_step,
    'rotate': lambda image, step: rotate(image, float(step['angle_deg']), _colour(step.get('background'))),
    'crop': lambda image, step: crop(image, int(step['x_px']), int(step['y_px']), int(step['width_px']),
                                     int(step['height_px'])),
    'flip': lambda image, step: flip(image),
    'flop': lambda image, step: flop(image),
    'brightness': lambda image, step: adjust_color(image, brightness=float(step['value'])),
    'contrast': lambda image, step: adjust_color(image, contrast=float(step['value'])),
    'saturation': lambda image, step: adjust_color(image, saturation=float(step['value'])),
    'temperature': lambda image, step: adjust_color(image, temperature=float(step['value'])),
    'levels': lambda image, step: microimg.levels(image, step.get('in_black', 0.0), step.get('in_white', 1.0),
                                                   step.get('out_black', 0.0), step.get('out_white', 1.0),
                                                   step.get('gamma', 1.0)),
    'gamma': lambda image, step: microimg.gamma_filter(image, float(step['value'])),
    'curve': lambda image, step: curves(image, step.get('r'), step.get('g'), step.get('b')),
    'blur': lambda image, step: blur(image, step.get('radius_px', 1)),
    'sharpen': lambda image, step: sharpen(image, float(step.get('value', 1.0))),
    'convolve': lambda image, step: convolve(image, step['kernel'], step.get('scale'), step.get('offset', 0)),
    'edge': lambda image, step: edge(image),
    'threshold': lambda image, step: microimg.threshold(image, step.get('value')),
    'adaptive_threshold': lambda image, step: microimg.threshold_adaptive(image, int(step.get('radius_px', 8)),
                                                                          float(step.get('c', 0.0))),
    'extent': lambda image, step: extent(image, int(step['width_px']), int(step['height_px']),
                                         _colour(step.get('background')) or (0, 0, 0, 0), int(step.get('x_px', 0)),
                                         int(step.get('y_px', 0))),
    'draw_shape': lambda image, step: draw_shape(image, step['shape'], step['xy'],
                                                 parse.paint(step['fill']) if step.get('fill') else None,
                                                 _colour(step.get('outline')), int(step.get('width_px', 1))),
    'draw_text': lambda image, step: draw_text(image, float(step['x_px']), float(step['y_px']), str(step['text']),
                                               _colour(step.get('color')) or (0, 0, 0, 255),
                                               float(step.get('size_px', 16))),
}


def _colour(value):
    return parse.color(value) if isinstance(value, str) and value else None


def apply(image, steps):
    """Инструкция `steps` — список `{op, параметры}` — за один проход без кодирования между шагами."""
    image = as_animation(image)
    for number, step in enumerate(steps, 1):
        if not isinstance(step, dict) or step.get('op') not in STEPS:
            raise ValueError(f'step {number}: op must be one of {", ".join(sorted(STEPS))}')
        try:
            image = STEPS[step['op']](image, step)
        except KeyError as error:
            raise ValueError(f'step {number} ({step["op"]}): missing parameter {error}') from None
    return image
