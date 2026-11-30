# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы рисования и кодов (арх §7): `plot_chart`, `plot_3d`, `plot_stat`, `render_formula`, `generate_qr`,
`generate_barcode`, `read_qr`. Мира не меняют — снапшот-контракт «рестарт».

Графики и формулы по умолчанию — png (`[plot].default_format`): svg агент не увидит, вектор в инференс идёт текстом;
svg — когда результат идёт в документ. Имена типов графиков — значения аргумента из matplotlib и seaborn (модель
знает их весами). Данные — YAML в блочном стиле (строгим разбором ядра). Читаются только QR-коды; штрихкоды
генерируются."""
from kernel.tools import ToolArgument
from modules.documents import engine, state, texts
from modules.documents.effectors.pages import PHOTO_HINTS
from modules.documents.tools.common import (GROUP, GROUP_PLOT, Refusal, argument_text, choice, descriptor, effector,
                                            flag, integer, parse_yaml, refusing, single)

FORMAT = ('png', 'svg')
PROJECTIONS_2D = ('rect', 'log', 'polar')
PROJECTIONS_3D = ('cartesian', 'spherical')
ECC_LEVELS = ('l', 'm', 'q', 'h')
BARCODES = ('code128', 'ean13', 'ean8', 'upca')
#: Ёмкость QR версии 40 (цифровой режим): больше формат не кодирует ни в каком режиме — отказ до библиотеки.
QR_MAX_CHARS = 7089
#: Длина данных штрихкода: дальше библиотека считает вход вредным (code128 — «тяжело-честно» 200 символов), а
#: сканер такую полосу всё равно не прочтёт.
BARCODE_MAX_CHARS = 200
#: Поля ряда графика: ключи структуры менеджера — свои, `snake_case` (имена рядов — значением поля `name`).
SERIES_FIELDS = ('name', 'x', 'y', 'z', 'r', 'theta', 'phi', 'u', 'v', 'yerr', 'y1', 'y2', 'ys', 'values', 'labels')


def _series(values):
    """Данные графика от модели → `{'series': [ряд]}` с полями из `SERIES_FIELDS`; список чисел — один ряд y."""
    if isinstance(values, list):
        return {'series': [{'y': values}]}
    if not isinstance(values, dict):
        raise Refusal(texts.text('bad_argument', error='data: "x: […]" and "y: […]", or "series:" with "- name: …" items'))
    items = values['series'] if 'series' in values else [values]
    made = []
    for item in items:
        if not isinstance(item, dict) or not set(item) <= set(SERIES_FIELDS):
            unknown = sorted(set(item) - set(SERIES_FIELDS)) if isinstance(item, dict) else item
            raise Refusal(texts.text('bad_argument', error=f'data: unknown fields {unknown}; fields: '
                                                           f'{", ".join(SERIES_FIELDS)}'))
        made.append(dict(item))
    return {'series': made}


async def _chart(spec, format):
    out = choice(format, 'format', FORMAT)
    return await effector('generator_document_chart').invoke_async(spec, {'format': out})


@refusing('plot_failed')
async def plot_chart(data, type, projection='rect', format='png', theme='', title='', xlabel='', ylabel=''):
    kind = choice(type, 'type', engine.PLOT_2D)
    where = choice(projection, 'projection', PROJECTIONS_2D)
    look = choice(theme, 'theme', engine.THEMES) if theme.strip() else ''
    values = parse_yaml(data, 'data')
    named = isinstance(values, dict) and any(isinstance(item, dict) and item.get('name')
                                             for item in values.get('series') or ())
    spec = {'kind': '2d', 'type': kind, 'data': _series(values), 'projection': '' if where == 'rect' else where,
            'theme': look, 'title': title, 'xlabel': xlabel, 'ylabel': ylabel, 'legend': named}
    return await _chart(spec, format)


@refusing('plot_failed')
async def plot_3d(data, type, projection='cartesian', format='png', title=''):
    kind = choice(type, 'type', engine.PLOT_3D)
    where = choice(projection, 'projection', PROJECTIONS_3D)
    spec = {'kind': '3d', 'type': kind, 'data': _series(parse_yaml(data, 'data')), 'projection': where,
            'title': title}
    return await _chart(spec, format)


@refusing('plot_failed')
async def plot_stat(data, kind, x='', y='', hue='', ci='', format='png', title=''):
    chart = choice(kind, 'kind', engine.PLOT_STAT)
    columns = parse_yaml(data, 'data')
    if not isinstance(columns, dict):
        raise Refusal(texts.text('bad_argument', error='data: columns as "name: [values]" lines'))
    spec = {'kind': 'stat', 'type': chart, 'data': {'columns': [[str(name), values] for name, values in columns.items()]}, 'x': x, 'y': y, 'hue': hue, 'title': title,
            'ci': float(ci) if ci.strip() else None}
    return await _chart(spec, format)


@refusing('formula_failed')
async def render_formula(formula, format='png', dpi='200'):
    out = choice(format, 'format', FORMAT)
    size = max(8, round(16 * integer(dpi, 'dpi', 36, 1200) / 72))
    return await effector('generator_document_formula').invoke_async({'formula': formula, 'size': size},
                                                                      {'format': out, 'width': 0})


@refusing('code_failed')
async def generate_qr(data, error_correction='M', version='', module_shape='square', eye_shape='', gradient='',
                      logo='', frame=''):
    ecc = choice(error_correction, 'error_correction', ECC_LEVELS).upper()
    _length(data, 'data', QR_MAX_CHARS)
    spec = {'data': data, 'symbology': 'qr', 'ecc': ecc, 'shape': module_shape.strip(), 'eye_shape': eye_shape.strip(),
            'gradient': gradient.strip(), 'frame': frame.strip(),
            'version': integer(version, 'version', 1, 40) if version.strip() else None,
            'logo': float(logo) if logo.strip() else None}
    return await effector('generator_document_code').invoke_async(spec)


@refusing('code_failed')
async def generate_barcode(data, type='code128'):
    symbology = choice(type, 'type', BARCODES)
    _length(data, 'data', BARCODE_MAX_CHARS)
    return await effector('generator_document_code').invoke_async({'data': data, 'symbology': symbology})


def _length(value, argument, limit):
    if len(value) > limit:
        raise Refusal(texts.text('too_long', argument=argument, limit=limit, count=len(value)))


def _region(text):
    if not text.strip():
        return []
    parts = [float(part) for part in text.replace(' ', '').split(',')]
    if len(parts) != 4 or not all(0.0 <= part <= 1.0 for part in parts):
        raise Refusal(texts.text('bad_argument', error='region: x,y,w,h as fractions 0.0..1.0'))
    return parts


async def _photo(chunk):
    """Снимок с подсказкой по байтам (дверь ядра распознавания типа; распознаёт модуль изображений, если загружен):
    у вынутого из архива подсказка «двоичные данные», а конвертер принимает вход по подсказке. Копия на том же блоке
    (`kernel_copy_chunk_atomic`), байты не копируются; тип не снимок — как есть (конвертер откажет сам)."""
    if chunk.type_hint in PHOTO_HINTS or not hasattr(chunk, 'try_read'):
        return chunk
    ctx = state.CTX
    found = (await ctx.kernel_detect_content_type_or_ambiguity_async(chunk, chunk.extension)).content_type
    return ctx.kernel_copy_chunk_atomic(chunk, type_hint=found) if found in PHOTO_HINTS else chunk


@refusing('qr_read_failed')
async def read_qr(image, region='', max_pixels='1000000', max_version='20', all='false'):
    chunk = await _photo(single(image, 'image'))
    if chunk.type_hint not in PHOTO_HINTS:
        # Не снимок — отказ текстом здесь: конвертер пула отказал бы исключением о типе входа.
        raise Refusal(texts.text('not_image', name=chunk.visible_name))
    made = await effector('converter_document_qr_read').invoke_async(
        chunk, {'region': _region(region), 'max_pixels': integer(max_pixels, 'max_pixels', 10000),
                'max_version': integer(max_version, 'max_version', 1, 40), 'every': flag(all, 'all')})
    found = made.text.strip()
    return texts.text('qr_found', count=found.count('QR version '), text=found) if found else texts.text('no_qr')


def tools(settings):
    plot = settings.plot
    out = ToolArgument('format', 'text', argument_text('png (агент видит) или svg (в документ)',
                                                       'png (you can see it) or svg (for a document)'), optional=True,
                       default=plot.default_format)
    title = ToolArgument('title', 'text', argument_text('заголовок', 'title'), optional=True, default='')
    return (
        (descriptor('plot_chart', {
            'ru': 'График из данных — картинкой (для родной диаграммы Office — add_office_chart). type — как в '
                  'matplotlib: ' + ', '.join(engine.PLOT_2D) + '. data — YAML: строки «x: [1, 2, 3]» и «y: [3, 1, 2]»; '
                  'несколько рядов — «series:» и под ним «- name: …» с x и y. Построил — посмотри на png и поправь.',
            'en': 'A chart from data — as a picture (for a native Office chart use add_office_chart). type as in '
                  'matplotlib: ' + ', '.join(engine.PLOT_2D) + '. data is YAML: lines "x: [1, 2, 3]" and "y: [3, 1, 2]"; '
                  'several series go under "series:" as "- name: …" with x and y. Look at the png you made and fix '
                  'it.'},
            (ToolArgument('data', 'text', argument_text('данные в YAML', 'data as YAML')),
             ToolArgument('type', 'text', argument_text('тип графика', 'chart type')),
             ToolArgument('projection', 'text', argument_text('rect, log или polar', 'rect, log or polar'),
                          optional=True, default='rect'), out,
             ToolArgument('theme', 'text', argument_text('clean, default, ggplot или fivethirtyeight',
                                                         'clean, default, ggplot or fivethirtyeight'), optional=True,
                          default=plot.default_theme), title,
             ToolArgument('xlabel', 'text', argument_text('подпись оси x', 'x axis label'), optional=True, default=''),
             ToolArgument('ylabel', 'text', argument_text('подпись оси y', 'y axis label'), optional=True,
                          default='')), group=GROUP_PLOT), plot_chart),
        (descriptor('plot_3d', {
            'ru': 'Трёхмерный график: ' + ', '.join(engine.PLOT_3D) + '. Поверхность: data «z: [[0, 1], [1, 2]]»; '
                  'точки и линии — x, y, z; в сферических координатах — r (сетка), theta и phi (радианы) с '
                  'projection=spherical. data — YAML.',
            'en': 'A 3D chart: ' + ', '.join(engine.PLOT_3D) + '. A surface takes data "z: [[0, 1], [1, 2]]"; points '
                  'and lines take x, y, z; spherical coordinates take r (a grid), theta and phi (radians) with '
                  'projection=spherical. data is YAML.'},
            (ToolArgument('data', 'text', argument_text('данные в YAML', 'data as YAML')),
             ToolArgument('type', 'text', argument_text('тип графика', 'chart type')),
             ToolArgument('projection', 'text', argument_text('cartesian или spherical', 'cartesian or spherical'),
                          optional=True, default='cartesian'), out, title), group=GROUP_PLOT), plot_3d),
        (descriptor('plot_stat', {
            'ru': 'Статистический график в духе seaborn: агрегация, доверительные интервалы, KDE. kind: '
                  + ', '.join(engine.PLOT_STAT) + '. data — столбцы в YAML: «месяц: [май, июнь]», «выручка: [10, 12]»; x, y, hue — '
                  'имена столбцов. Брать вместо plot_chart, когда точек много или нужна агрегация.',
            'en': 'A statistical chart in the style of seaborn: aggregation, confidence intervals, KDE. kind: '
                  + ', '.join(engine.PLOT_STAT) + '. data is YAML columns: "month: [May, June]", "revenue: [10, 12]"; x, y, hue '
                  'are column names. Use it instead of plot_chart when there are many points or you need aggregation.'},
            (ToolArgument('data', 'text', argument_text('столбцы в YAML', 'columns as YAML')),
             ToolArgument('kind', 'text', argument_text('вид графика', 'chart kind')),
             ToolArgument('x', 'text', argument_text('столбец x', 'x column'), optional=True, default=''),
             ToolArgument('y', 'text', argument_text('столбец y', 'y column'), optional=True, default=''),
             ToolArgument('hue', 'text', argument_text('столбец группировки', 'grouping column'), optional=True,
                          default=''),
             ToolArgument('ci', 'text', argument_text('доверительный интервал, %', 'confidence interval, %'),
                          optional=True, default=''), out, title), group=GROUP_PLOT), plot_stat),
        (descriptor('render_formula', {
            'ru': 'Математическая формула в записи TeX → картинка: дроби \\frac{}{}, корни, степени ^{…}, '
                  'матрицы, cases, суммы, интегралы. Степень и индекс длиннее одного знака — в фигурных скобках. '
                  'Построил — посмотри на png: ошибка в скобках молча даёт другую формулу.',
            'en': 'A TeX formula → a picture: fractions \\frac{}{}, roots, powers ^{…}, matrices, cases, sums, '
                  'integrals. Put powers and indices longer than one sign in braces. Look at the png you made: a '
                  'bracket mistake silently gives another formula.'},
            (ToolArgument('formula', 'text', argument_text('запись TeX', 'TeX source')), out,
             ToolArgument('dpi', 'text', argument_text('разрешение png', 'png resolution'), optional=True,
                          default=str(plot.formula_dpi))), group=GROUP_PLOT),
         render_formula),
        (descriptor('generate_qr', {
            'ru': 'QR-код → svg. error_correction L, M, Q, H (под окно логотипа лучше H); module_shape — square, '
                  'rounded, dot, connected; eye_shape — square, rounded, circle; logo — пустое окно в центре под '
                  'логотип: сторона окна долей стороны кода, 0.01–0.39 (картинку логотипа тул не вставляет); '
                  'frame — цвет рамки: имя (navy, black) или #rgb, #rrggbb. Красивость против читаемости: держите '
                  'контраст.',
            'en': 'A QR code → svg. error_correction L, M, Q, H (H suits a logo window best); module_shape — square, '
                  'rounded, dot, connected; eye_shape — square, rounded, circle; logo — an empty window in the '
                  'centre for a logo: its side as a share of the code side, 0.01–0.39 (the tool does not insert a '
                  'logo picture); frame — the border colour: a name (navy, black) or #rgb, #rrggbb. Styling fights '
                  'readability: keep the contrast.'},
            (ToolArgument('data', 'text', argument_text('что закодировать', 'what to encode')),
             ToolArgument('error_correction', 'text', argument_text('L, M, Q или H', 'L, M, Q or H'), optional=True,
                          default='M'),
             ToolArgument('version', 'text', argument_text('версия 1–40; пусто — сам', 'version 1–40; empty picks '
                                                                                     'itself'), optional=True,
                          default=''),
             ToolArgument('module_shape', 'text', argument_text('форма модулей', 'module shape'), optional=True,
                          default='square'),
             ToolArgument('eye_shape', 'text', argument_text('форма «глаз»', 'finder shape'), optional=True,
                          default=''),
             ToolArgument('gradient', 'text', argument_text('пресет градиента', 'gradient preset'), optional=True,
                          default=''),
             ToolArgument('logo', 'text', argument_text('сторона пустого окна под логотип долей стороны кода, '
                                                        '0.01–0.39', 'side of the empty logo window as a share of '
                                                                     'the code side, 0.01–0.39'),
                          optional=True, default=''),
             ToolArgument('frame', 'text', argument_text('цвет рамки: имя или #rrggbb; пусто — без рамки',
                                                         'border colour: a name or #rrggbb; empty means no border'),
                          optional=True, default='')), group=GROUP), generate_qr),
        (descriptor('generate_barcode', {
            'ru': 'Штрихкод → svg: code128 — латинские буквы, цифры и знаки ASCII (не длиннее 80 символов: '
                  'длиннее сканер не прочтёт); ean13 — 12 цифр (+ контрольная); ean8 — 7 цифр; upca — 11 цифр.',
            'en': 'A barcode → svg: code128 — Latin letters, digits and ASCII signs (at most 80 characters: a '
                  'scanner will not read a longer one); ean13 — 12 digits (+ check digit); ean8 — 7 digits; upca — '
                  '11 digits.'},
            (ToolArgument('data', 'text', argument_text('что закодировать', 'what to encode')),
             ToolArgument('type', 'text', argument_text('code128, ean13, ean8 или upca', 'code128, ean13, ean8 or upca'),
                          optional=True, default='code128')), group=GROUP), generate_barcode),
        (descriptor('read_qr', {
            'ru': 'Прочитать QR-код с фотографии или картинки: под углом, в тени, с шумом. Читаются QR-коды. По '
                  'каждому — содержимое, версия, коррекция и положение box «x,y,w,h» в пикселях: им можно вырезать '
                  'или обвести код тулами картинок. region — примерная область «x,y,w,h» в долях кадра: быстрее и '
                  'точнее, когда код маленький. all=true — все коды на снимке (в несколько раз дольше).',
            'en': 'Read a QR code from a photo or picture: tilted, shaded, noisy. QR codes are read. For each: the '
                  'content, version, error correction and position box "x,y,w,h" in pixels — crop or outline the code '
                  'with the image tools by it. region is the rough area "x,y,w,h" as fractions of the frame: faster '
                  'and more accurate when the code is small. all=true reads every code in the picture (several '
                  'times slower).'},
            (ToolArgument('image', 'chunks', argument_text('одна картинка', 'one image')),
             ToolArgument('region', 'text', argument_text('область x,y,w,h в долях 0–1', 'area x,y,w,h as 0–1 '
                                                                                        'fractions'), optional=True,
                          default=''),
             ToolArgument('max_pixels', 'text', argument_text('до скольких пикселей уменьшать', 'shrink down to this '
                                                                                               'many pixels'),
                          optional=True, default='1000000'),
             ToolArgument('max_version', 'text', argument_text('предел версии QR', 'highest QR version'),
                          optional=True, default='20'),
             ToolArgument('all', 'text', argument_text('true — все коды на снимке', 'true: every code in the picture'),
                          optional=True, default='false')), group=GROUP), read_qr),
    )
