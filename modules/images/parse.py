# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разбор аргументов изображений из текста (арх §7): цвета, точки, прямоугольники, размеры в формах ImageMagick,
градиенты, кривые. Ошибка разбора — `ValueError` с текстом для агента (английский: тексты исключений — по-английски;
тул отдаёт их агенту как отказ по вине вызвавшего). Сторона без ядра."""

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


def color(text):
    """Цвет → кортеж `(r, g, b, a)` 0..255."""
    value = text.strip().lower()
    if value in ('transparent', 'none'):
        return (0, 0, 0, 0)
    if value in NAMED_COLORS:
        return NAMED_COLORS[value] + (255,)
    if value.startswith('#'):
        digits = value[1:]
        if len(digits) in (3, 4):
            digits = ''.join(char * 2 for char in digits)
        if len(digits) in (6, 8) and all(char in '0123456789abcdef' for char in digits):
            parts = tuple(int(digits[i:i + 2], 16) for i in range(0, len(digits), 2))
            return parts if len(parts) == 4 else parts + (255,)
    for prefix in ('rgba(', 'rgb('):
        if value.startswith(prefix) and value.endswith(')'):
            parts = [part.strip() for part in value[len(prefix):-1].split(',')]
            if len(parts) in (3, 4):
                rgb = tuple(_channel(part) for part in parts[:3])
                alpha = 255 if len(parts) == 3 else round(min(1.0, max(0.0, float(parts[3]))) * 255)
                return rgb + (alpha,)
    raise ValueError(f'unknown colour {text!r}: use a name (red), #RRGGBB, #RRGGBBAA or rgb(r, g, b)')


def _channel(text):
    if text.endswith('%'):
        return round(min(100.0, max(0.0, float(text[:-1]))) * 2.55)
    return min(255, max(0, int(float(text))))


def numbers(text, *, count=None, minimum=None, what='numbers'):
    """Числа через запятую или пробел."""
    try:
        values = [float(part) for part in text.replace(';', ',').replace(',', ' ').split()]
    except ValueError:
        raise ValueError(f'{what}: expected numbers separated by commas, got {text!r}') from None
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


def point_list(text, what='points'):
    """Точки `x,y; x,y; …` (через точку с запятой)."""
    result = []
    for part in text.split(';'):
        if part.strip():
            result.append(tuple(numbers(part, count=2, what=what)))
    if not result:
        raise ValueError(f'{what}: no points in {text!r}')
    return result


def rect(text, width, height):
    """`WxH+X+Y` → `(x, y, w, h)` внутри картинки."""
    value = text.strip().lower()
    try:
        size, _, rest = value.partition('+')
        w, h = (int(float(part)) for part in size.split('x'))
        offsets = rest.replace('-', '+-').split('+') if rest else ['0', '0']
        offsets = [part for part in offsets if part]
        x, y = (int(float(part)) for part in (offsets + ['0', '0'])[:2])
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
        factor = float(value[:-1]) / 100
        if factor <= 0:
            raise ValueError(f'size {text!r}: the percentage must be positive')
        return max(1, round(width * factor)), max(1, round(height * factor))
    flag = value[-1] if value and value[-1] in '!><^' else ''
    body = value[:-1] if flag else value
    if 'x' not in body:
        raise ValueError(f'size {text!r}: use 50%, WxH, WxH!, WxH>, WxH<, WxH^, x100 or 200x')
    left, right = body.split('x', 1)
    try:
        target_w = float(left) if left else None
        target_h = float(right) if right else None
    except ValueError:
        raise ValueError(f'size {text!r}: width and height must be numbers') from None
    if target_w is None and target_h is None or (target_w or 1) <= 0 or (target_h or 1) <= 0:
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
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f'{what}: expected a number, got {text!r}') from None
    if minimum is not None and value < minimum or maximum is not None and value > maximum:
        raise ValueError(f'{what}: expected a number in {minimum}..{maximum}, got {text!r}')
    return value


def paint(text):
    """Заливка: цвет или градиент `linear:c1,c2,…`, `radial:…`, `conic:…`, `corner:tl,tr,br,bl` → описание
    `('solid', цвет)` либо `(вид, [цвета])`."""
    value = text.strip()
    kind, colon, rest = value.partition(':')
    if colon and kind.lower() in GRADIENTS:
        colours = [color(part) for part in rest.split(',') if part.strip()]
        if kind.lower() == 'corner' and len(colours) != 4:
            raise ValueError('corner gradient: give four colours (top-left, top-right, bottom-right, bottom-left)')
        if len(colours) < 2:
            raise ValueError(f'{kind} gradient: give at least two colours')
        return kind.lower(), colours
    return 'solid', color(value)


def curve(text, what):
    """Точки кривой `x,y; x,y; …` в долях 0..1 (или 0..255 — приводятся)."""
    pts = point_list(text, what)
    scale = 255.0 if any(x > 1 or y > 1 for x, y in pts) else 1.0
    return [(min(1.0, max(0.0, x / scale)), min(1.0, max(0.0, y / scale))) for x, y in pts]
