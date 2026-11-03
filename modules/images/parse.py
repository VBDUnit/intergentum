# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разбор аргументов изображений из текста (арх §7): цвета, точки, прямоугольники, размеры в формах ImageMagick,
градиенты, кривые. Ошибка разбора — `ValueError` с текстом для агента (английский: тексты исключений — по-английски;
тул отдаёт их агенту как отказ по вине вызвавшего). Числа — только конечные: `nan` проходит любые сравнения
диапазона, а `inf` роняет перевод в целое (`OverflowError` — уже не отказ, а поломка тела). Сторона без ядра."""
import math

from modules.images import limits

#: Цвета по имени: базовые CSS и частые в речи. Остальное — `#RRGGBB`, `#RRGGBBAA`, `#RGB`, `rgb(…)`, `rgba(…)`.
NAMED_COLORS = {
    'black': (0, 0, 0), 'white': (255, 255, 255), 'red': (255, 0, 0), 'green': (0, 128, 0), 'lime': (0, 255, 0),
    'blue': (0, 0, 255), 'yellow': (255, 255, 0), 'cyan': (0, 255, 255), 'aqua': (0, 255, 255),
    'magenta': (255, 0, 255), 'fuchsia': (255, 0, 255), 'gray': (128, 128, 128), 'grey': (128, 128, 128),
    'silver': (192, 192, 192), 'maroon': (128, 0, 0), 'olive': (128, 128, 0), 'navy': (0, 0, 128),
    'purple': (128, 0, 128), 'teal': (0, 128, 128), 'orange': (255, 165, 0), 'pink': (255, 192, 203),
    'brown': (165, 42, 42), 'gold': (255, 215, 0), 'violet': (238, 130, 238), 'indigo': (75, 0, 130),
    'darkgray': (169, 169, 169), 'darkgrey': (169, 169, 169), 'lightgray': (211, 211, 211),
    'lightgrey': (211, 211, 211), 'darkred': (139, 0, 0), 'darkgreen': (0, 100, 0), 'darkblue': (0, 0, 139),
    'lightblue': (173, 216, 230), 'beige': (245, 245, 220), 'coral': (255, 127, 80), 'salmon': (250, 128, 114),
    'khaki': (240, 230, 140), 'crimson': (220, 20, 60), 'turquoise': (64, 224, 208), 'tan': (210, 180, 140),
}
GRADIENTS = ('linear', 'radial', 'conic', 'corner')


def color(text, *, strict=False, alpha=True):
    """Цвет → кортеж `(r, g, b, a)` 0..255.

    `strict` — форма, которую принимают права ролей (утверждение `image.is_color`): то, что тело молча зажимает в
    край, — отказ текстом: канал — простое десятичное (цифры, одна точка, `%` в конце; без знака, экспоненты, `_`) в
    0..255 или 0..100 %, прозрачность — 0..1. `alpha=False` — аргумент, у которого тело прозрачность отбрасывает:
    формы с прозрачностью (`transparent`, `none`, `#RGBA`, `#RRGGBBAA`, `rgba(…)`, четыре части в `rgb(…)`) — отказ."""
    value = text.strip().lower()
    if value in ('transparent', 'none'):
        _alpha_form(text, alpha)
        return (0, 0, 0, 0)
    if value in NAMED_COLORS:
        return NAMED_COLORS[value] + (255,)
    if value.startswith('#'):
        digits = value[1:]
        if len(digits) in (3, 4):
            digits = ''.join(char * 2 for char in digits)
        if len(digits) in (6, 8) and all(char in '0123456789abcdef' for char in digits):
            if len(digits) == 8:
                _alpha_form(text, alpha)
            parts = tuple(int(digits[i:i + 2], 16) for i in range(0, len(digits), 2))
            return parts if len(parts) == 4 else parts + (255,)
    for prefix in ('rgba(', 'rgb('):
        if value.startswith(prefix) and value.endswith(')'):
            parts = [part.strip() for part in value[len(prefix):-1].split(',')]
            if len(parts) in (3, 4):
                if prefix == 'rgba(' or len(parts) == 4:
                    _alpha_form(text, alpha)
                if strict:
                    for part in parts[:3]:
                        _strict_channel(part, text)
                    if len(parts) == 4:
                        _strict_alpha(parts[3], text)
                rgb = tuple(_channel(part) for part in parts[:3])
                alpha_value = 255 if len(parts) == 3 else round(
                    min(1.0, max(0.0, _finite(parts[3], 'colour alpha'))) * 255)
                return rgb + (alpha_value,)
    raise ValueError(f'unknown colour {text!r}: use a name (red), #RRGGBB, #RRGGBBAA or rgb(r, g, b)')


def _alpha_form(text, alpha):
    if not alpha:
        raise ValueError(f'colour {text!r}: this argument takes no transparency — use a name, #RGB, #RRGGBB or '
                         f'rgb(r, g, b)')


def _plain_decimal(text):
    """Простое десятичное без знака: цифры и не больше одной точки, хотя бы одна цифра (без `e`, `_`, `+`, `-`,
    юникодных цифр, `inf`, `nan` — всего, что `float` принял бы молча)."""
    return (text.count('.') <= 1 and any(char in '0123456789' for char in text)
            and all(char in '0123456789.' for char in text))


def _strict_channel(part, text):
    percent = part.endswith('%')
    number = part[:-1] if percent else part
    top = 100 if percent else 255
    if not _plain_decimal(number) or float(number) > top:
        raise ValueError(f'colour {text!r}: a channel is a plain number 0..255 or a percentage 0..100%, got {part!r}')


def _strict_alpha(part, text):
    if not _plain_decimal(part) or float(part) > 1:
        raise ValueError(f'colour {text!r}: transparency is a plain number 0..1, got {part!r}')


def _finite(text, what):
    """Строка → конечное число; иначе `ValueError` с текстом для агента."""
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f'{what}: expected a number, got {text!r}') from None
    if not math.isfinite(value):
        raise ValueError(f'{what}: expected a finite number, got {text!r}')
    return value


def _channel(text):
    if text.endswith('%'):
        return round(min(100.0, max(0.0, _finite(text[:-1], 'colour channel'))) * 2.55)
    return min(255, max(0, int(_finite(text, 'colour channel'))))


def numbers(text, *, count=None, minimum=None, maximum=None, what='numbers'):
    """Числа через запятую или пробел (конечные; `maximum` — не больше стольких)."""
    try:
        values = [float(part) for part in text.replace(';', ',').replace(',', ' ').split()]
    except ValueError:
        raise ValueError(f'{what}: expected numbers separated by commas, got {text!r}') from None
    if not all(math.isfinite(value) for value in values):
        raise ValueError(f'{what}: expected finite numbers, got {text!r}')
    if maximum is not None and len(values) > maximum:
        raise ValueError(f'{what}: expected at most {maximum} numbers, got {len(values)}')
    if count is not None and len(values) != count:
        raise ValueError(f'{what}: expected {count} numbers, got {len(values)}')
    if minimum is not None and len(values) < minimum:
        raise ValueError(f'{what}: expected at least {minimum} numbers, got {len(values)}')
    return values


def points(text, *, minimum=2, what='xy'):
    """Плоский список `x1,y1,x2,y2,…` → список пар."""
    values = numbers(text, what=what)
    if len(values) % 2 or len(values) < minimum * 2:
        raise ValueError(f'{what}: expected at least {minimum} x,y pairs, got {text!r}')
    return [(values[i], values[i + 1]) for i in range(0, len(values), 2)]


def point_list(text, what='points', *, most=limits.POINTS):
    """Точки `x,y; x,y; …` (через точку с запятой), не больше `most`."""
    result = []
    for part in text.split(';'):
        if part.strip():
            result.append(tuple(numbers(part, count=2, what=what)))
    if not result:
        raise ValueError(f'{what}: no points in {text!r}')
    if len(result) > most:
        raise ValueError(f'{what}: at most {most} points, got {len(result)}')
    return result


def rect(text, width, height):
    """`WxH+X+Y` → `(x, y, w, h)` внутри картинки."""
    value = text.strip().lower()
    try:
        size, _, rest = value.partition('+')
        w, h = (int(_finite(part, 'rectangle')) for part in size.split('x'))
        offsets = rest.replace('-', '+-').split('+') if rest else ['0', '0']
        offsets = [part for part in offsets if part]
        x, y = (int(_finite(part, 'rectangle')) for part in (offsets + ['0', '0'])[:2])
    except ValueError:
        raise ValueError(f'rectangle {text!r}: use WxH+X+Y, for example 200x100+10+20') from None
    if w <= 0 or h <= 0:
        raise ValueError(f'rectangle {text!r}: width and height must be positive')
    if x < 0 or y < 0 or x + w > width or y + h > height:
        raise ValueError(f'rectangle {text!r} does not fit the {width}x{height} image')
    return x, y, w, h


def size(text, width, height):
    """Размер в формах ImageMagick: `50%`, `WxH`, `WxH!`, `WxH>`, `WxH<`, `WxH^`, `x100`, `200x` → `(w, h)`."""
    value = text.strip().lower().replace(' ', '')
    if value.endswith('%'):
        factor = _finite(value[:-1], f'size {text!r}') / 100
        if not 0 < factor * 100 <= limits.PERCENT:
            raise ValueError(f'size {text!r}: the percentage must be above 0 and at most {limits.PERCENT}')
        return max(1, round(width * factor)), max(1, round(height * factor))
    flag = value[-1] if value and value[-1] in '!><^' else ''
    body = value[:-1] if flag else value
    if 'x' not in body:
        raise ValueError(f'size {text!r}: use 50%, WxH, WxH!, WxH>, WxH<, WxH^, x100 or 200x')
    left, right = body.split('x', 1)
    try:
        target_w = _finite(left, f'size {text!r}') if left else None
        target_h = _finite(right, f'size {text!r}') if right else None
    except ValueError:
        raise ValueError(f'size {text!r}: width and height must be numbers') from None
    if (target_w is None and target_h is None or target_w is not None and target_w <= 0
            or target_h is not None and target_h <= 0):
        raise ValueError(f'size {text!r}: give a positive width, height or both')
    if flag == '!' and target_w and target_h:
        return round(target_w), round(target_h)
    if target_w is None:
        scale = target_h / height
    elif target_h is None:
        scale = target_w / width
    elif flag == '^':
        scale = max(target_w / width, target_h / height)
    else:
        scale = min(target_w / width, target_h / height)
    if flag == '>' and scale >= 1 or flag == '<' and scale <= 1:
        return width, height
    return max(1, round(width * scale)), max(1, round(height * scale))


def flag(text, what):
    value = text.strip().lower()
    if value in ('true', 'yes', '1', 'on'):
        return True
    if value in ('false', 'no', '0', 'off', ''):
        return False
    raise ValueError(f'{what}: expected true or false, got {text!r}')


def number(text, what, *, minimum=None, maximum=None):
    """Конечное число в диапазоне (`nan` проходит сравнения, `inf` роняет перевод в целое — оба отказ текстом)."""
    value = _finite(text, what)
    if minimum is not None and value < minimum or maximum is not None and value > maximum:
        raise ValueError(f'{what}: expected a number in {minimum}..{maximum}, got {text!r}')
    return value


def paint(text, *, strict=False, alpha=True):
    """Заливка: цвет или градиент `linear:c1,c2,…`, `radial:…`, `conic:…`, `corner:tl,tr,br,bl` → описание
    `('solid', цвет)` либо `(вид, [цвета])`. `strict` и `alpha` — как у `color`; в строгом виде пустой цвет между запятыми — отказ (тело его
    молча пропускает)."""
    value = text.strip()
    kind, colon, rest = value.partition(':')
    if colon and kind.lower() in GRADIENTS:
        if strict and any(not part.strip() for part in rest.split(',')):
            raise ValueError(f'{kind} gradient: an empty colour between commas in {text!r}')
        colours = [color(part, strict=strict, alpha=alpha) for part in rest.split(',') if part.strip()]
        if len(colours) > limits.GRADIENT_COLORS:
            raise ValueError(f'{kind} gradient: at most {limits.GRADIENT_COLORS} colours, got {len(colours)}')
        if kind.lower() == 'corner' and len(colours) != 4:
            raise ValueError('corner gradient: give four colours (top-left, top-right, bottom-right, bottom-left)')
        if len(colours) < 2:
            raise ValueError(f'{kind} gradient: give at least two colours')
        return kind.lower(), colours
    return 'solid', color(value, strict=strict, alpha=alpha)


def curve(text, what):
    """Точки кривой `x,y; x,y; …` в долях 0..1 (или 0..255 — приводятся)."""
    pts = point_list(text, what, most=limits.CURVE_POINTS)
    scale = 255.0 if any(x > 1 or y > 1 for x, y in pts) else 1.0
    return [(min(1.0, max(0.0, x / scale)), min(1.0, max(0.0, y / scale))) for x, y in pts]
