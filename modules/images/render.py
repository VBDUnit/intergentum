# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Генерация картинок из описания (арх §7 `image_render_diagram`, `image_render_chart`; §9 генераторы): полотно,
диаграмма «узлы и связи», график из рядов данных. Рисуется примитивами либы (пути, прямоугольники, текст); результат —
кадр `bgra8`. Описание — словарь (тул разбирает текст агента в словарь сам). Сторона без ядра.

Диаграмма — послойная раскладка: слой узла — длина самого длинного пути к нему от истоков (кольца рвутся по порядку
обхода), внутри слоя — порядок появления; стрелки — от края к краю. График — столбцы, линии, точки или круговая
диаграмма; оси с подписями делений, легенда при нескольких рядах."""
import math

from kernel.multimodal import Field, Schema
from modules.images import limits, parse
from modules.images.lib import microimg

PALETTE = ((31, 119, 180), (255, 127, 14), (44, 160, 44), (214, 39, 40), (148, 103, 189), (140, 86, 75),
           (227, 119, 194), (127, 127, 127), (188, 189, 34), (23, 190, 207))
CHART_TYPES = ('bar', 'line', 'scatter', 'pie')
DIRECTIONS = ('TB', 'LR')
#: Описания — схемы генераторов (лишние ключи вход генератора не пропускает — все поля объявлены).
DIAGRAM_SCHEMA = Schema((Field('nodes', 'list'), Field('edges', 'list', default=[]),
                         Field('direction', 'str', default='TB'), Field('font_size', 'float', default=14.0),
                         Field('background', 'str', default='white'), Field('line_color', 'str', default='#3c3c3c'),
                         Field('node_color', 'str', default='#e8f0fe')))
CHART_SCHEMA = Schema((Field('series', 'list'), Field('type', 'str', default='bar'), Field('title', 'str', default=''),
                       Field('x', 'list', default=[]), Field('labels', 'list', default=[]),
                       Field('width_px', 'int', default=800), Field('height_px', 'int', default=500),
                       Field('font_size', 'float', default=13.0), Field('background', 'str', default='white')))


def _rgba(value, default):
    if value is None:
        return default
    if isinstance(value, str):
        return parse.color(value)
    return tuple(value) + ((255,) if len(value) == 3 else ())


def canvas(spec):
    width, height = int(spec['width_px']), int(spec['height_px'])
    if width <= 0 or height <= 0:
        raise ValueError('canvas: width and height must be positive')
    target = microimg.Canvas(width, height, 'bgra8')
    target.graphics().fill(_rgba(spec.get('color'), (255, 255, 255, 255)))
    return target.to_frame()


# --- диаграмма ---

def _ranks(ids, edges):
    """Слой узла — длина самого длинного пути к нему; обратные рёбра (кольца) находятся обходом в глубину без
    рекурсии и в слои не считаются."""
    outgoing = {node: [] for node in ids}
    for source, target in edges:
        outgoing[source].append(target)
    state, back = {}, set()
    for root in ids:
        if root in state:
            continue
        state[root] = 1
        stack = [(root, iter(outgoing[root]))]
        while stack:
            node, children = stack[-1]
            child = next(children, None)
            if child is None:
                state[node] = 2
                stack.pop()
            elif state.get(child) == 1:
                back.add((node, child))
            elif child not in state:
                state[child] = 1
                stack.append((child, iter(outgoing[child])))
    incoming = {node: 0 for node in ids}
    for source, target in edges:
        if (source, target) not in back:
            incoming[target] += 1
    rank = {node: 0 for node in ids}
    ready = [node for node in ids if incoming[node] == 0]
    while ready:
        node = ready.pop()
        for target in outgoing[node]:
            if (node, target) in back:
                continue
            rank[target] = max(rank[target], rank[node] + 1)
            incoming[target] -= 1
            if incoming[target] == 0:
                ready.append(target)
    return rank


def _at_most(items, limit, what):
    if len(items) > limit:
        raise ValueError(f'{what}: at most {limit}, got {len(items)}')
    return items


def _font(spec, default):
    """Кегль описания — конечное число в пределах `limits.SPEC_FONT`."""
    value = spec.get('font_size', default)
    low, high = limits.SPEC_FONT
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) \
            or not low <= value <= high:
        raise ValueError(f'font_size: a number {low}..{high}, got {value!r}')
    return float(value)


def _canvas_within(width, height, what):
    if max(width, height) > limits.SIDE_OUT:
        raise ValueError(f'{what}: the picture would be {width}x{height} px, its long side must be at most '
                         f'{limits.SIDE_OUT}; give fewer nodes or a smaller font_size')


def diagram(spec):
    nodes = _at_most(spec.get('nodes') or [], limits.SPEC_NODES, 'diagram nodes')
    if not nodes:
        raise ValueError('diagram: give at least one node')
    labels, ids = {}, []
    for node in nodes:
        if isinstance(node, dict) and 'id' not in node:
            raise ValueError('diagram: a node given as a mapping needs an id')
        node_id = str(node['id'] if isinstance(node, dict) else node)
        labels[node_id] = str(node.get('label', node_id) if isinstance(node, dict) else node)
        ids.append(node_id)
    edges, edge_labels = [], {}
    for edge in _at_most(spec.get('edges') or [], limits.SPEC_EDGES, 'diagram edges'):
        if not isinstance(edge, dict):
            raise ValueError('diagram: every edge is a mapping {from, to, label}')
        source, target = str(edge.get('from')), str(edge.get('to'))
        if source not in labels or target not in labels:
            raise ValueError(f'diagram: edge {source} -> {target} names an unknown node')
        edges.append((source, target))
        if edge.get('label'):
            edge_labels[(source, target)] = str(edge['label'])
    direction = str(spec.get('direction', 'TB')).upper()
    if direction not in DIRECTIONS:
        raise ValueError('diagram: direction is TB (top to bottom) or LR (left to right)')
    size = _font(spec, 14.0)
    rank = _ranks(ids, edges)
    layers = {}
    for node in ids:
        layers.setdefault(rank[node], []).append(node)
    box_w = {node: microimg.measure_text(labels[node], size).advance_w + size * 1.6 for node in ids}
    box_h = size * 2.4
    gap_x, gap_y = size * 2.5, size * 3.5
    position = {}
    layer_extent = {}
    for depth in sorted(layers):
        row = layers[depth]
        cursor = 0.0
        for node in row:
            position[node] = cursor
            cursor += (box_w[node] if direction == 'TB' else box_h) + gap_x
        layer_extent[depth] = cursor - gap_x
    widest = max(layer_extent.values())
    margin = size * 2
    layer_width = max(box_w.values()) if direction == 'LR' else box_h
    count = len(layers)
    across = widest + 2 * margin
    along = count * layer_width + (count - 1) * gap_y + 2 * margin
    width, height = (round(across), round(along)) if direction == 'TB' else (round(along), round(across))
    _canvas_within(width, height, 'diagram')
    target = microimg.Canvas(max(1, width), max(1, height), 'bgra8')
    graphics = target.graphics()
    graphics.fill(_rgba(spec.get('background'), (255, 255, 255, 255)))
    boxes = {}
    for depth, row in layers.items():
        shift = (widest - layer_extent[depth]) / 2
        for node in row:
            along_pos = margin + depth * (layer_width + gap_y)
            across_pos = margin + shift + position[node]
            if direction == 'TB':
                boxes[node] = (across_pos, along_pos, box_w[node], box_h)
            else:
                boxes[node] = (along_pos, across_pos, box_w[node], box_h)
    line = _rgba(spec.get('line_color'), (60, 60, 60, 255))
    for source, target_node in edges:
        start, end = _edge_points(boxes[source], boxes[target_node], direction)
        graphics.line(start[0], start[1], end[0], end[1], microimg.Pen(line, 1.5))
        _arrow_head(graphics, start, end, size * 0.6, line)
        if (source, target_node) in edge_labels:
            graphics.text((start[0] + end[0]) / 2 + 4, (start[1] + end[1]) / 2, edge_labels[(source, target_node)],
                          size * 0.8, line, v_align='middle', bg_color=(255, 255, 255), bg_opacity=0.85)
    fill = _rgba(spec.get('node_color'), (232, 240, 254, 255))
    for node, (x, y, w, h) in boxes.items():
        graphics.fill_rect(x, y, w, h, fill)
        graphics.rect(x, y, w, h, microimg.Pen(line, 1.5))
        graphics.text(x + w / 2, y + h / 2, labels[node], size, (20, 20, 20, 255), h_align='center',
                      v_align='middle')
    return target.to_frame()


def _edge_points(source, target, direction):
    sx, sy, sw, sh = source
    tx, ty, tw, th = target
    if direction == 'TB':
        if ty > sy:
            return (sx + sw / 2, sy + sh), (tx + tw / 2, ty)
        return (sx + sw / 2, sy), (tx + tw / 2, ty + th)
    if tx > sx:
        return (sx + sw, sy + sh / 2), (tx, ty + th / 2)
    return (sx, sy + sh / 2), (tx + tw, ty + th / 2)


def _arrow_head(graphics, start, end, length, color):
    angle = math.atan2(end[1] - start[1], end[0] - start[0])
    left = (end[0] - length * math.cos(angle - 0.45), end[1] - length * math.sin(angle - 0.45))
    right = (end[0] - length * math.cos(angle + 0.45), end[1] - length * math.sin(angle + 0.45))
    graphics.fill_polygon([end, left, right], color)


# --- график ---

def _nice_ticks(low, high, count=5):
    if high <= low:
        high = low + 1
    raw = (high - low) / count
    step = 10 ** math.floor(math.log10(raw))
    for factor in (1, 2, 2.5, 5, 10):
        if raw <= step * factor:
            step *= factor
            break
    first = math.floor(low / step) * step
    ticks, value = [], first
    while value <= high + step * 0.001:
        ticks.append(round(value, 10))
        value += step
    return ticks


def _label(value):
    return f'{value:g}' if isinstance(value, (int, float)) else str(value)


def chart(spec):
    kind = str(spec.get('type', 'bar')).lower()
    if kind not in CHART_TYPES:
        raise ValueError(f'chart: type is one of {", ".join(CHART_TYPES)}')
    series = _at_most(spec.get('series') or [], limits.SPEC_SERIES, 'chart series')
    if not series:
        raise ValueError('chart: give at least one series ({name, values})')
    if not all(isinstance(item, dict) and isinstance(item.get('values', []), list) for item in series):
        raise ValueError('chart: every series is a mapping {name, values} with a list of values')
    values = [[_value(v) for v in _at_most(item.get('values', []), limits.SPEC_VALUES, 'chart values')]
              for item in series]
    if not all(values):
        raise ValueError('chart: every series needs values')
    _at_most(spec.get('x') or [], limits.SPEC_VALUES, 'chart x labels')
    _at_most(spec.get('labels') or [], limits.SPEC_VALUES, 'chart labels')
    width, height = int(spec.get('width_px', 800)), int(spec.get('height_px', 500))
    if not (1 <= width <= limits.SIDE_OUT and 1 <= height <= limits.SIDE_OUT):
        raise ValueError(f'chart: width_px and height_px are 1..{limits.SIDE_OUT}, got {width}x{height}')
    size = _font(spec, 13.0)
    target = microimg.Canvas(max(50, width), max(50, height), 'bgra8')
    graphics = target.graphics()
    graphics.fill(_rgba(spec.get('background'), (255, 255, 255, 255)))
    ink = (40, 40, 40, 255)
    top = size * 2.5 if spec.get('title') else size
    if spec.get('title'):
        graphics.text(width / 2, size * 0.6, str(spec['title']), size * 1.3, ink, h_align='center')
    names = [str(item.get('name', f'series {i + 1}')) for i, item in enumerate(series)]
    legend = len(series) > 1 or kind == 'pie'
    right = width - (max(microimg.measure_text(name, size).advance_w for name in names) + size * 3 if legend else
                     size)
    if kind == 'pie':
        _pie(graphics, values[0], spec.get('labels') or names, width, height, top, right, size)
    else:
        _axes_chart(graphics, kind, values, spec, width, height, top, right, size, ink)
    if legend:
        entries = spec.get('labels') if kind == 'pie' and spec.get('labels') else names
        for i, name in enumerate(entries):
            y = top + i * size * 1.6
            graphics.fill_rect(right + size, y, size, size, PALETTE[i % len(PALETTE)] + (255,))
            graphics.text(right + size * 2.5, y, str(name), size, ink)
    return target.to_frame()


def _value(value):
    """Значение ряда — конечное число (`nan` и `inf` ломают шкалу)."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f'chart: values are numbers, got {value!r}') from None
    if not math.isfinite(number):
        raise ValueError(f'chart: values are finite numbers, got {value!r}')
    return number


def _axes_chart(graphics, kind, values, spec, width, height, top, right, size, ink):
    labels = [str(label) for label in (spec.get('x') or range(1, max(len(v) for v in values) + 1))]
    low = min(0.0, min(min(v) for v in values))
    high = max(max(v) for v in values)
    ticks = _nice_ticks(low, high)
    low, high = min(low, ticks[0]), max(high, ticks[-1])
    left = max(microimg.measure_text(_label(t), size).advance_w for t in ticks) + size * 1.5
    bottom = height - size * 3
    plot_w, plot_h = right - left, bottom - top

    def y_of(value):
        return bottom - (value - low) / (high - low) * plot_h
    grid = (225, 225, 225, 255)
    for tick in ticks:
        y = y_of(tick)
        graphics.line(left, y, right, y, microimg.Pen(grid, 1))
        graphics.text(left - size * 0.5, y, _label(tick), size, ink, h_align='right', v_align='middle')
    graphics.line(left, top, left, bottom, microimg.Pen(ink, 1))
    graphics.line(left, y_of(max(low, 0.0)), right, y_of(max(low, 0.0)), microimg.Pen(ink, 1))
    count = len(labels)
    slot = plot_w / max(1, count)
    step = max(1, math.ceil(count * size * 4 / max(1.0, plot_w)))
    for i, label in enumerate(labels):
        if i % step == 0:
            graphics.text(left + slot * (i + 0.5), bottom + size * 0.5, label, size, ink, h_align='center')
    for s, series in enumerate(values):
        color = PALETTE[s % len(PALETTE)] + (255,)
        if kind == 'bar':
            bar = slot * 0.8 / len(values)
            for i, value in enumerate(series):
                x = left + slot * i + slot * 0.1 + bar * s
                y0, y1 = y_of(max(low, 0.0)), y_of(value)
                graphics.fill_rect(x, min(y0, y1), max(1.0, bar - 1), abs(y1 - y0), color)
        else:
            pts = [(left + slot * (i + 0.5), y_of(value)) for i, value in enumerate(series)]
            if kind == 'line' and len(pts) > 1:
                graphics.polyline(pts, microimg.Pen(color, 2))
            for x, y in pts:
                graphics.ellipse(x - 3, y - 3, 6, 6, color)


def _pie(graphics, values, labels, width, height, top, right, size):
    total = sum(v for v in values if v > 0)
    if total <= 0:
        raise ValueError('chart: a pie needs positive values')
    radius = min(right - size, height - top - size) / 2
    cx, cy = (right) / 2, top + radius
    start = -90.0
    for i, value in enumerate(values):
        if value <= 0:
            continue
        sweep = 360.0 * value / total
        pts = [(cx, cy)]
        steps = max(2, int(sweep / 3))
        for k in range(steps + 1):
            angle = math.radians(start + sweep * k / steps)
            pts.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
        graphics.fill_polygon(pts, PALETTE[i % len(PALETTE)] + (255,))
        start += sweep
