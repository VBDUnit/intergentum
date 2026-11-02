# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы рисования (арх §7.8): плоские примитивы — ради гранулярности прав (роль выдаёт прямоугольники и не выдаёт
окружности), и объединённый `image_draw_shape` — ради компактности; роль выдаёт либо дробные, либо общий. Заливка —
цвет или градиент (`linear:`, `radial:`, `conic:`, `corner:`). Координаты — пиксели от левого верхнего угла.
Снапшот-контракт «рестарт»."""
from kernel.tools import ToolArgument
from modules.images import limits, ops, parse
from modules.images.tools.common import GROUP_DRAW, coordinates, descriptor, refusing, text_within, transform

IMAGE = ToolArgument('image', 'chunks', {'ru': 'изображение, по которому рисовать', 'en': 'the image to draw on'})
COLOR_HELP = {'ru': 'цвет: имя, #RRGGBB, transparent', 'en': 'colour: a name, #RRGGBB, transparent'}
FILL_HELP = {'ru': 'заливка: цвет или градиент linear:c1,c2 / radial: / conic: / corner:tl,tr,br,bl',
             'en': 'fill: a colour or a gradient linear:c1,c2 / radial: / conic: / corner:tl,tr,br,bl'}


def _paint(value):
    return parse.paint(value) if value and value.strip() else None


def _color(value):
    return parse.color(value) if value and value.strip() else None


def _width(value):
    return parse.number(value, 'width', minimum=limits.LINE_WIDTH[0], maximum=limits.LINE_WIDTH[1])


def _xy(xy, what='xy', **counts):
    """Координаты фигуры: конечные числа, не больше вершин потолка, в пределах `±limits.COORD`."""
    return coordinates(parse.numbers(xy, what=what, maximum=2 * limits.VERTICES, **counts), what)


async def _shape(image, shape, xy, fill=None, outline=None, width='1'):
    xy = _xy(xy) if isinstance(xy, str) else coordinates(xy, 'xy')
    if shape in ('line', 'polygon') and len(xy) % 2:
        raise ValueError(f'xy: x,y pairs are expected, got an odd count of numbers ({len(xy)})')
    fill, outline = _paint(fill), _color(outline)
    if shape in ('line', 'arc') and outline is None and fill is not None:
        outline = fill[1] if fill[0] == 'solid' else fill[1][0]
    if fill is None and outline is None:
        outline = (0, 0, 0, 255)
    return await transform(image, ops.draw_shape, shape, xy, fill, outline, _width(width))


@refusing
async def image_draw_rectangle(image, xy, width, outline=None, fill=None):
    return await _shape(image, 'rectangle', xy, fill, outline, width)


@refusing
async def image_draw_ellipse(image, xy, width, outline=None, fill=None):
    return await _shape(image, 'ellipse', xy, fill, outline, width)


@refusing
async def image_draw_line(image, xy, width, fill=None):
    return await _shape(image, 'line', xy, None, fill or 'black', width)


@refusing
async def image_draw_polygon(image, xy, width, outline=None, fill=None):
    return await _shape(image, 'polygon', xy, fill, outline, width)


@refusing
async def image_draw_arc(image, xy, start, sweep, width, fill=None):
    values = _xy(xy, count=4) + [parse.number(start, 'start', minimum=-limits.COORD, maximum=limits.COORD),
                                 parse.number(sweep, 'sweep', minimum=-limits.COORD, maximum=limits.COORD)]
    return await _shape(image, 'arc', values, None, fill or 'black', width)


@refusing
async def image_draw_shape(image, type, xy, width, fill=None, outline=None):
    if type not in ops.SHAPES:
        raise ValueError(f'type: one of {", ".join(ops.SHAPES)}')
    if type == 'arc':
        values = _xy(xy, 'xy (cx,cy,rx,ry,start,sweep)', count=6)
        return await _shape(image, 'arc', values, None, outline or fill or 'black', width)
    return await _shape(image, type, xy, fill, outline, width)


@refusing
async def image_draw_text(image, xy, text, fill=None, size=None, align='left', valign='top', stroke_width='0',
                          stroke_fill=None, bg=None, bg_pad='4', bg_opacity='0.75'):
    x, y = _xy(xy, count=2)
    text_within(text, limits.TEXT_DRAW, 'text')
    return await transform(image, ops.draw_text, x, y, text, _color(fill) or (0, 0, 0, 255),
                           parse.number(size, 'size', minimum=limits.TEXT_SIZE[0], maximum=limits.TEXT_SIZE[1]),
                           align, valign,
                           int(parse.number(stroke_width, 'stroke_width', minimum=0, maximum=limits.STROKE_WIDTH)),
                           _color(stroke_fill) or (255, 255, 255, 255), _color(bg),
                           parse.number(bg_pad, 'bg_pad', minimum=0, maximum=limits.BG_PAD),
                           parse.number(bg_opacity, 'bg_opacity', minimum=0, maximum=1))


def tools(settings):
    t = settings.tools
    width = ToolArgument('width', 'text', {'ru': 'толщина линии, пикселей', 'en': 'line width, pixels'},
                         optional=True, default=str(t.line_width))
    outline = ToolArgument('outline', 'text', {'ru': 'цвет обводки', 'en': 'outline colour'}, optional=True)
    fill = ToolArgument('fill', 'text', FILL_HELP, optional=True)
    box = ToolArgument('xy', 'text', {'ru': 'x1,y1,x2,y2 — углы', 'en': 'x1,y1,x2,y2: the corners'})
    points = ToolArgument('xy', 'text', {'ru': 'x1,y1,x2,y2,… — точки', 'en': 'x1,y1,x2,y2,…: the points'})

    def shape(name, ru, en, arguments):
        return descriptor(name, {'ru': ru, 'en': en}, (IMAGE,) + arguments, group=GROUP_DRAW)
    return (
        (shape('image_draw_rectangle', 'Нарисовать прямоугольник: обводка и/или заливка (цвет или градиент).',
               'Draw a rectangle: outline and/or fill (a colour or a gradient).', (box, width, outline, fill)),
         image_draw_rectangle),
        (shape('image_draw_ellipse', 'Нарисовать эллипс (круг — квадратная рамка) по охватывающему прямоугольнику.',
               'Draw an ellipse (a circle for a square box) by its bounding rectangle.', (box, width, outline, fill)),
         image_draw_ellipse),
        (shape('image_draw_line', 'Нарисовать линию или ломаную через точки.', 'Draw a line or a polyline through '
               'points.', (points, width, ToolArgument('fill', 'text', COLOR_HELP, optional=True))), image_draw_line),
        (shape('image_draw_polygon', 'Нарисовать многоугольник по вершинам: обводка и/или заливка.',
               'Draw a polygon by its vertices: outline and/or fill.', (points, width, outline, fill)),
         image_draw_polygon),
        (shape('image_draw_arc', 'Нарисовать дугу эллипса: центр и радиусы, начальный угол и протяжённость.',
               'Draw an elliptic arc: centre and radii, the start angle and the sweep.',
               (ToolArgument('xy', 'text', {'ru': 'cx,cy,rx,ry — центр и радиусы', 'en': 'cx,cy,rx,ry: centre and '
                                                                                         'radii'}),
                ToolArgument('start', 'text', {'ru': 'начальный угол, градусы', 'en': 'start angle, degrees'}),
                ToolArgument('sweep', 'text', {'ru': 'протяжённость, градусы', 'en': 'sweep, degrees'}), width,
                ToolArgument('fill', 'text', COLOR_HELP, optional=True))), image_draw_arc),
        (shape('image_draw_shape', 'Нарисовать фигуру одного из видов (rectangle, ellipse, line, polygon, arc) одним '
               'тулом. Для arc xy — cx,cy,rx,ry,start,sweep.', 'Draw a shape of one kind (rectangle, ellipse, line, '
               'polygon, arc) with one tool. For arc xy is cx,cy,rx,ry,start,sweep.',
               (ToolArgument('type', 'text', {'ru': 'rectangle, ellipse, line, polygon или arc',
                                              'en': 'rectangle, ellipse, line, polygon or arc'}),
                ToolArgument('xy', 'text', {'ru': 'координаты по виду фигуры', 'en': 'coordinates for the shape'}),
                width, fill, outline)), image_draw_shape),
        (shape('image_draw_text', 'Написать текст на изображении. Обводка глифов (stroke_width, stroke_fill) и '
               'подложка (bg, bg_pad, bg_opacity) — когда текст теряется на фоне.', 'Write text on an image. Glyph '
               'outline (stroke_width, stroke_fill) and a plate (bg, bg_pad, bg_opacity) help when text gets lost on '
               'the background.',
               (ToolArgument('xy', 'text', {'ru': 'x,y — точка привязки текста', 'en': 'x,y: the text anchor'}),
                ToolArgument('text', 'text', {'ru': 'что написать', 'en': 'what to write'}),
                ToolArgument('fill', 'text', COLOR_HELP, optional=True),
                ToolArgument('size', 'text', {'ru': 'размер шрифта, пикселей', 'en': 'font size, pixels'},
                             optional=True, default=str(t.text_size)),
                ToolArgument('align', 'text', {'ru': 'left, center или right', 'en': 'left, center or right'},
                             optional=True, default='left'),
                ToolArgument('valign', 'text', {'ru': 'top, middle, baseline или bottom',
                                                'en': 'top, middle, baseline or bottom'}, optional=True, default='top'),
                ToolArgument('stroke_width', 'text', {'ru': 'толщина обводки глифов', 'en': 'glyph outline width'},
                             optional=True, default='0'),
                ToolArgument('stroke_fill', 'text', COLOR_HELP, optional=True),
                ToolArgument('bg', 'text', {'ru': 'цвет подложки; не задан — без подложки',
                                            'en': 'plate colour; none means no plate'}, optional=True),
                ToolArgument('bg_pad', 'text', {'ru': 'отступ подложки, пикселей', 'en': 'plate padding, pixels'},
                             optional=True, default=str(t.text_bg_pad)),
                ToolArgument('bg_opacity', 'text', {'ru': 'непрозрачность подложки 0..1', 'en': 'plate opacity 0..1'},
                             optional=True, default=str(t.text_bg_opacity)))), image_draw_text),
    )
