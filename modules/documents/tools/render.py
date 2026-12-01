# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы рисования страниц (арх §7): `render_page`, `render_pages`, `render_pages_overview`. Вход — pdf, docx, pptx,
xlsx (`microviz` 1.0.1 рисует все четыре; решение владельца 27.10). Мира не меняют — снапшот-контракт «рестарт».

Растр — png (по умолчанию) или bmp, вектор — svg: буквы текстом (ищутся и копируются) или кривыми (точная геометрия
без шрифта). Сглаживание у библиотеки всегда включено — аргумента `antialias` нет. Фон — подложка под прозрачную
страницу pdf. Много страниц — по чанку на страницу, кэп `[render].max_pages_per_call` (арх §7б). Обзорный лист —
модуль посредник между либами: мелкие страницы рисует библиотека документов, сшивает с подписями номеров своя копия
microimg (решение владельца 27.10)."""
from kernel.tools import ToolArgument
from modules.documents import engine, texts
from modules.documents.tools.common import (GROUP, Refusal, argument_text, check_pages, choice, descriptor, document,
                                            effector, integer, page_count, refusing)

FILE = ToolArgument('file_path', 'chunks', argument_text('документ: pdf, docx, pptx или xlsx',
                                                         'a document: pdf, docx, pptx or xlsx'))
OUTPUTS = ('png', 'bmp', 'svg')
SINGLE_OUTPUTS = OUTPUTS + ('layout',)
GLYPHS = ('text', 'curves')


def _arguments(settings, page_argument, *, single=False):
    render = settings.render
    return (FILE, page_argument,
            ToolArgument('dpi', 'text', argument_text('разрешение растра, точек на дюйм', 'raster resolution, dpi'),
                         optional=True, default=str(render.default_dpi)),
            ToolArgument('format', 'text', argument_text(
                'png, bmp, svg или layout (текстовая проверка)' if single else 'png, bmp или svg',
                'png, bmp, svg or layout (text check)' if single else 'png, bmp or svg'), optional=True,
                         default='png'),
            ToolArgument('glyphs', 'text', argument_text('для svg: text — буквы текстом, curves — кривыми',
                                                         'for svg: text keeps letters as text, curves as outlines'),
                         optional=True, default='text'),
            ToolArgument('background', 'text', argument_text('фон: white, black, #rrggbb; пусто — прозрачный у pdf',
                                                             'background: white, black, #rrggbb; empty keeps pdf '
                                                             'transparent'), optional=True, default=''))


async def _render(chunk, pages, dpi, format, glyphs, background):
    out = choice(format, 'format', OUTPUTS)
    glyph_mode = choice(glyphs, 'glyphs', GLYPHS)
    resolution = integer(dpi, 'dpi', 10, 1200)
    if background.strip():
        # Цвет разбирается здесь, а не только в воркере: отказ пула приходит исключением, а не текстом агенту.
        engine.color(background)
    return await effector(f'converter_document_render_{out}').invoke_async(
        chunk, {'pages': pages, 'dpi': resolution, 'glyphs': glyph_mode, 'background': background.strip()})


def _layout_text(facts, page):
    def present(key):
        value = facts[key]
        return texts.text('unknown' if value is None else ('yes' if value else 'no'))

    fmt = facts['format']
    lines = [texts.text('layout_' + fmt, page=page, source=facts['source'], name=facts['name'])]
    if fmt == 'docx':
        for band in ('header', 'footer'):
            lines.append(texts.text('layout_' + band, present=present(band),
                                    field=facts[band + '_page'] or texts.text('no')))
    else:
        lines.append(texts.text('layout_bands_unknown'))
    lines.append(texts.text('layout_objects', images=facts['images'], tables=present('tables'),
                            shapes=facts['shapes']))
    check = 'layout_outside' if facts['outside'] else ('layout_inside' if facts['anchors'] else 'layout_no_points')
    lines.append(texts.text(check))
    return '\n'.join(lines)


@refusing('render_failed')
async def render_page(file_path, page='1', dpi='150', format='png', glyphs='text', background=''):
    chunk, _fmt = await document(file_path)
    number = integer(page, 'page', 1)
    check_pages(str(number), await page_count(chunk))
    out = choice(format, 'format', SINGLE_OUTPUTS)
    if out == 'layout':
        facts = await effector('analyzer_document_layout').invoke_async(chunk, {'page': number})
        return _layout_text(facts, number)
    made = await _render(chunk, str(number), dpi, out, glyphs, background)
    return made[0]


@refusing('render_failed')
async def render_pages(file_path, pages='', dpi='150', format='png', glyphs='text', background=''):
    from modules.documents import state
    chunk, _fmt = await document(file_path)
    picked = check_pages(pages, await page_count(chunk))
    limit = state.SETTINGS.render.max_pages_per_call
    if len(picked) > limit:
        raise Refusal(texts.text('too_many_pages', count=len(picked), limit=limit))
    return tuple(await _render(chunk, pages, dpi, format, glyphs, background))


@refusing('render_failed')
async def render_pages_overview(file_path, pages='', columns='0', thumb_width='160'):
    from modules.documents import state
    chunk, _fmt = await document(file_path)
    picked = check_pages(pages, await page_count(chunk))
    limit = state.SETTINGS.render.max_pages_per_call * 10
    if len(picked) > limit:
        raise Refusal(texts.text('too_many_pages', count=len(picked), limit=limit))
    return await effector('converter_document_overview').invoke_async(
        chunk, {'pages': pages, 'columns': integer(columns, 'columns', 0, 50),
                'thumb_width': integer(thumb_width, 'thumb_width', 32, 1024)})


def tools(settings):
    render = settings.render
    one = ToolArgument('page', 'text', argument_text('номер страницы (слайда, листа) с единицы',
                                                     'page (slide, sheet) number from one'), optional=True, default='1')
    many = ToolArgument('pages', 'text', argument_text('страницы «1-5», «2,4»; пусто — все',
                                                       'pages "1-5", "2,4"; empty means all'), optional=True,
                        default='')
    return (
        (descriptor('render_page', {
            'ru': 'Отрисовать одну страницу документа (pdf, docx, pptx, xlsx) картинкой: png или bmp в заданном '
                  'dpi, либо svg — буквы текстом или кривыми. format=layout возвращает краткую проверку страницы текстом.',
            'en': 'Render one page of a document (pdf, docx, pptx, xlsx) as a picture: png or bmp at a given dpi, or '
                  'svg with letters as text or outlines. Use format=layout for a short text check of this page.'},
            _arguments(settings, one, single=True), group=GROUP), render_page),
        (descriptor('render_pages', {
            'ru': f'Отрисовать несколько страниц — по файлу на страницу (не больше {render.max_pages_per_call} за '
                  f'вызов). Для «что в этом документе» дешевле render_pages_overview.',
            'en': f'Render several pages — one file per page (at most {render.max_pages_per_call} per call). For '
                  f'"what is in this document" render_pages_overview is cheaper.'},
            _arguments(settings, many), group=GROUP), render_pages),
        (descriptor('render_pages_overview', {
            'ru': 'Обзорный лист: мелкие превью страниц, сшитые в одну картинку с номерами. Брать, чтобы одним '
                  'взглядом увидеть документ целиком и проверить вёрстку.',
            'en': 'An overview sheet: small page previews stitched into one picture with page numbers. Use it to see '
                  'the whole document at a glance and check the layout.'},
            (FILE, many,
             ToolArgument('columns', 'text', argument_text('колонок в сетке; 0 — сам', 'grid columns; 0 picks itself'),
                          optional=True, default='0'),
             ToolArgument('thumb_width', 'text', argument_text('ширина превью, пикселей', 'thumbnail width, pixels'),
                          optional=True, default=str(render.thumb_width))), group=GROUP), render_pages_overview),
    )
