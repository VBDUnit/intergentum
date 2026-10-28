# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы создания и правки (арх §7): `create_document`, `create_document_gost`, `convert_document`, `edit_document`,
`add_office_chart`, `add_office_shape`. Порождают файл — снапшот-контракт «обрыв»: повтор после загрузки снимка сделал
бы его второй раз.

Решения владельца 27.10: в готовый документ библиотеки умеют только текст (замена, ячейки, абзацы, порядок слайдов) —
диаграмма и автофигура Office кладутся в новый документ, `insert_svg` и вложения правки не регистрируются; перевода
office → pdf в первой версии нет. Адрес правки `at` (арх §18 TODO — форма выбрана здесь, в отчёт архитектору):
`text:<что заменить>` — во всех форматах; xlsx — `<лист>!<ячейка>`, `<ячейка>`, `<лист>!append`, `<лист>!row:<N>`;
docx — `paragraph:<N>`; pptx — `slide:<N>`."""
from kernel.tools import ToolArgument
from modules.documents import formats, state, texts
from modules.documents.tools.common import (Refusal, argument_text, choice, descriptor, document, effector, extractor,
                                            parse_yaml, refusing, single)

TARGETS = ('docx', 'pptx', 'xlsx', 'pdf')
CONVERT_TARGETS = ('markdown', 'html', 'docx', 'pptx', 'xlsx', 'pdf')
CHART_TYPES = ('bar', 'line', 'pie')
GOST = ('gost-7.32', 'gost-2.105-eskd', 'gost-r-7.0.97')
#: Картинки для вставки едут во входе генератора — в пределах потолка структуры менеджера (1 МиБ по умолчанию).
IMAGES_LIMIT = 900 * 1024
TEXT_HINTS = ('text/markdown', 'text/html', 'text/plain', 'text/x-markdown')


def _markup(content):
    return 'html' if content.lstrip().startswith('<') else 'markdown'


async def _images(objects):
    found, total = {}, 0
    for chunk in objects or ():
        data = bytes(await chunk.read_all_async()) if hasattr(chunk, 'read_all_async') else chunk.text.encode()
        total += len(data)
        found[chunk.visible_name] = data
    if total > IMAGES_LIMIT:
        raise Refusal(texts.text('images_too_big', limit=IMAGES_LIMIT // 1024))
    return found


async def _office(to, content, markup, images=None, profile=None):
    if to == 'pdf':
        return await effector('generator_document_pdf').invoke_async(
            {'content': content, 'markup': markup, 'profile': profile, 'images': images or {}})
    if to in ('pptx', 'xlsx') and markup != 'html':
        raise Refusal(texts.text('markdown_office', format=to))
    return await effector('generator_document_office').invoke_async(
        {'content': content, 'markup': markup, 'format': to, 'profile': profile, 'images': images or {}})


@refusing
async def create_document(content, format, objects=()):
    to = choice(format, 'format', TARGETS)
    return await _office(to, content, _markup(content), await _images(objects))


@refusing
async def create_document_gost(content, standard='gost-7.32'):
    style = choice(standard, 'standard', GOST)
    return await _office('pdf', content, _markup(content), profile=style)


def _text_file(text, to):
    hint, extension = ('text/html', 'html') if to == 'html' else ('text/markdown', 'md')
    return state.CTX.kernel_create_binary_chunk_from_bytes_atomic(text.encode('utf-8'), type_hint=hint,
                                                                  extension=extension)


async def _source_text(chunk):
    """Текстовый источник перевода: текстовый чанк или бинарный текст (`.md`, `.html`)."""
    if not hasattr(chunk, 'read_all_async'):
        return chunk.text
    return bytes(await chunk.read_all_async()).decode('utf-8')


@refusing
async def convert_document(file_path, to):
    target = choice(to, 'to', CONVERT_TARGETS)
    chunk = single(file_path)
    fmt = await formats.recognize_chunk(chunk) if hasattr(chunk, 'try_read') else None
    if fmt is None:
        if chunk.type_hint not in TEXT_HINTS and hasattr(chunk, 'try_read'):
            raise Refusal(texts.text('not_document', name=chunk.visible_name))
        text = await _source_text(chunk)
        if target in ('markdown', 'html'):
            raise Refusal(texts.text('same_format', name=chunk.visible_name, format='text'))
        return await _office(target, text, _markup(text))
    if fmt.name == target:
        raise Refusal(texts.text('same_format', name=chunk.visible_name, format=fmt.name))
    if target == 'pdf':
        raise Refusal(texts.text('office_to_pdf'))
    markup = 'html' if target in ('html', 'pptx', 'xlsx') else 'markdown'
    made = await extractor(fmt).invoke_async(chunk, {'part': 'content', 'format': markup, 'hidden': 'ignore'})
    if target in ('markdown', 'html'):
        return _text_file(made[0].text, target)
    return await _office(target, made[0].text, markup)


def _number(value):
    text = value.strip()
    if text.startswith('='):
        return text
    for kind in (int, float):
        try:
            return kind(text)
        except ValueError:
            pass
    return value


def _steps(at, content, fmt):
    """Адрес правки → шаги обработчика `processor_document_apply`."""
    spot = at.strip()
    if spot.casefold().startswith('text:'):
        old = spot[5:]
        if not old:
            raise Refusal(texts.text('edit_at', value=at))
        return [{'op': 'replace_text', 'old': old, 'new': content}]
    lowered = spot.casefold()
    if fmt is formats.DOCX and lowered.startswith('paragraph:'):
        index = int(spot.split(':', 1)[1]) - 1
        if content:
            return [{'op': 'insert_paragraph', 'index': index, 'text': content}]
        return [{'op': 'delete_paragraph', 'index': index}]
    if fmt is formats.PPTX and lowered.startswith('slide:'):
        index = int(spot.split(':', 1)[1]) - 1
        if content.strip().casefold().startswith('to:'):
            return [{'op': 'move_slide', 'from': index, 'to': int(content.strip()[3:]) - 1}]
        return [{'op': 'delete_slide', 'index': index}]
    if fmt is formats.XLSX:
        sheet, _, cell = spot.rpartition('!')
        if cell.casefold() == 'append':
            return [{'op': 'append_row', 'sheet': sheet, 'values': [_number(v) for v in content.split(';')]}]
        if cell.casefold().startswith('row:'):
            return [{'op': 'delete_row', 'sheet': sheet, 'row': int(cell[4:])}]
        if cell and cell[0].isalpha() and cell[-1].isdigit():
            return [{'op': 'set_cell', 'sheet': sheet, 'cell': cell.upper(), 'value': _number(content)}]
    raise Refusal(texts.text('edit_at', value=at))


@refusing
async def edit_document(file_path, at, content=''):
    chunk, fmt = await document(file_path)
    if fmt is formats.PDF:
        raise Refusal(texts.text('edit_format', format='pdf'))
    steps = _steps(at, content, fmt)
    made = await effector('processor_document_apply').invoke_async(chunk, {'steps': steps})
    return (texts.text('edited', what=at), made)


@refusing
async def add_office_chart(type, series, format='docx', title='', legend='', stacked='false'):
    kind = type.strip().casefold()
    if kind not in CHART_TYPES:
        raise Refusal(texts.text('chart_type', value=type))
    data = parse_yaml(series, 'series')
    if not isinstance(data, dict) or not data:
        raise Refusal(texts.text('bad_argument', error='series: "name: [values]" or "name:" with "category: value" lines'))
    to = choice(format, 'format', ('docx', 'pptx', 'xlsx'))
    series = [[str(name), list(values.items()) if isinstance(values, dict) else values]
              for name, values in data.items()]
    chart = {'type': kind, 'series': series, 'title': title, 'legend': legend.strip().casefold() or None,
             'stacked': stacked.strip().casefold() == 'true'}
    return await effector('generator_document_office').invoke_async({'format': to, 'chart': chart})


@refusing
async def add_office_shape(shape, format='pptx', text='', style=''):
    to = choice(format, 'format', ('docx', 'pptx'))
    return await effector('generator_document_office').invoke_async(
        {'format': to, 'shape': {'shape': shape.strip(), 'text': text, 'style': style}})


FORMAT = ToolArgument('format', 'text', argument_text('docx, pptx, xlsx или pdf', 'docx, pptx, xlsx or pdf'))


def tools(settings):
    return (
        (descriptor('create_document', {
            'ru': 'Создать документ docx, pptx, xlsx или pdf из markdown или псевдо-html. markdown — для текста '
                  '(docx, pdf); псевдо-html — когда нужна вёрстка, и обязательно для pptx (<presentation><slide>…) '
                  'и xlsx (<workbook><sheet name="…">…). Картинки — вложениями в objects, в тексте — по имени '
                  'файла: ![](схема.png) или <img src="схема.png"/>. Родная диаграмма Office — <chart>.',
            'en': 'Create a docx, pptx, xlsx or pdf document from markdown or pseudo-html. Markdown is for text (docx, '
                  'pdf); pseudo-html is for layout and required for pptx (<presentation><slide>…) and xlsx '
                  '(<workbook><sheet name="…">…). Images go as attachments in objects and are referenced by file name: '
                  '![](diagram.png) or <img src="diagram.png"/>. A native Office chart is <chart>.'},
            (ToolArgument('content', 'text', argument_text('markdown или псевдо-html', 'markdown or pseudo-html')),
             FORMAT,
             ToolArgument('objects', 'chunks', argument_text('картинки для вставки', 'images to insert'),
                          optional=True))), create_document),
        (descriptor('create_document_gost', {
            'ru': 'PDF по ГОСТ из markdown, шрифты встроены. standard: gost-7.32 — отчёт о НИР (по умолчанию), '
                  'gost-2.105-eskd — текстовый документ ЕСКД с рамкой, gost-r-7.0.97 — организационно-распорядительный '
                  'документ (приказ, письмо).',
            'en': 'A GOST-styled PDF from markdown, fonts embedded. standard: gost-7.32 — a research report (default), '
                  'gost-2.105-eskd — an ESKD text document with a frame, gost-r-7.0.97 — an administrative document '
                  '(order, letter).'},
            (ToolArgument('content', 'text', argument_text('markdown', 'markdown')),
             ToolArgument('standard', 'text', argument_text('gost-7.32, gost-2.105-eskd или gost-r-7.0.97',
                                                            'gost-7.32, gost-2.105-eskd or gost-r-7.0.97'),
                          optional=True, default=settings.gost.default_style))), create_document_gost),
        (descriptor('convert_document', {
            'ru': 'Перевести документ в другой формат: в markdown или html (файлом), pdf → docx, текст markdown или '
                  'html → docx, pptx, xlsx, pdf. Вёрстка при переводе упрощается. Перевода docx, pptx и xlsx в pdf '
                  'пока нет — страницы можно отрисовать render_pages.',
            'en': 'Convert a document to another format: to markdown or html (as a file), pdf → docx, markdown or '
                  'html text → docx, pptx, xlsx, pdf. Layout is simplified on the way. docx, pptx and xlsx cannot be '
                  'converted to pdf yet — render the pages with render_pages.'},
            (ToolArgument('file_path', 'chunks', argument_text('документ или текстовый файл', 'a document or a text file')),
             ToolArgument('to', 'text', argument_text('markdown, html, docx, pptx, xlsx или pdf',
                                                      'markdown, html, docx, pptx, xlsx or pdf')))), convert_document),
        (descriptor('edit_document', {
            'ru': 'Поправить готовый docx или xlsx на месте — всё прочее оформление остаётся как было. at — что '
                  'править: «text:<старый текст>» — заменить его на content (и в pptx); xlsx: «Лист1!B2» или «B2» — '
                  'вписать content в ячейку (число, текст или =формула), «Лист1!append» — дописать строку (значения '
                  'через ;), «Лист1!row:5» — удалить строку; docx: «paragraph:3» — вставить абзац content перед '
                  'третьим (пустой content — удалить его); pptx: «slide:2» — удалить слайд, content «to:5» — '
                  'переставить. pdf и вёрстку pptx не правят: соберите документ заново create_document.',
            'en': 'Edit a docx or xlsx in place — all other formatting stays as it was. at says what to edit: '
                  '"text:<old text>" — replace it with content (also in pptx); xlsx: "Sheet1!B2" or "B2" — put content '
                  'into the cell (number, text or =formula), "Sheet1!append" — add a row (values separated by ;), '
                  '"Sheet1!row:5" — delete a row; docx: "paragraph:3" — insert the content paragraph before the third '
                  '(empty content deletes it); pptx: "slide:2" — delete the slide, content "to:5" moves it. pdf and '
                  'pptx layout are not edited: rebuild the document with create_document.'},
            (ToolArgument('file_path', 'chunks', argument_text('документ docx, xlsx или pptx',
                                                               'a docx, xlsx or pptx document')),
             ToolArgument('at', 'text', argument_text('что править (см. описание)', 'what to edit (see the description)')),
             ToolArgument('content', 'text', argument_text('новый текст или значение', 'the new text or value'),
                          optional=True, default=''))), edit_document),
        (descriptor('add_office_chart', {
            'ru': 'Новый документ с родной диаграммой Office (bar, line, pie): в Word, Excel и PowerPoint у неё '
                  'работает «Изменить данные». Это не картинка, в отличие от plot_chart. series — YAML: ряд на '
                  'строке «Выручка: [10, 12, 15]» или с категориями — «Выручка:» и под ним «2024: 10», «2025: 12».',
            'en': 'A new document with a native Office chart (bar, line, pie): "Edit data" works on it in Word, Excel '
                  'and PowerPoint. Unlike plot_chart it is not a picture. series is YAML: one series per line '
                  '"Revenue: [10, 12, 15]", or with categories — "Revenue:" with "2024: 10", "2025: 12" under it.'},
            (ToolArgument('type', 'text', argument_text('bar, line или pie', 'bar, line or pie')),
             ToolArgument('series', 'text', argument_text('ряды данных в YAML', 'data series as YAML')),
             ToolArgument('format', 'text', argument_text('docx, pptx или xlsx', 'docx, pptx or xlsx'), optional=True,
                          default='docx'),
             ToolArgument('title', 'text', argument_text('заголовок', 'title'), optional=True, default=''),
             ToolArgument('legend', 'text', argument_text('none, top, bottom, left или right',
                                                          'none, top, bottom, left or right'), optional=True,
                          default=''),
             ToolArgument('stacked', 'text', argument_text('true — накопление', 'true: stacked'), optional=True,
                          default='false'))), add_office_chart),
        (descriptor('add_office_shape', {
            'ru': 'Новый документ с автофигурой Office (стрелка, выноска, скруглённый прямоугольник — rightArrow, '
                  'wedgeRectCallout, roundRect и другие имена ECMA-376): она редактируется в Office, это не картинка. '
                  'style — CSS: background, border, color, font-size.',
            'en': 'A new document with an Office autoshape (arrow, callout, rounded rectangle — rightArrow, '
                  'wedgeRectCallout, roundRect and other ECMA-376 names): it stays editable in Office, it is not a '
                  'picture. style is CSS: background, border, color, font-size.'},
            (ToolArgument('shape', 'text', argument_text('имя автофигуры', 'the autoshape name')),
             ToolArgument('format', 'text', argument_text('pptx или docx', 'pptx or docx'), optional=True,
                          default='pptx'),
             ToolArgument('text', 'text', argument_text('подпись внутри', 'text inside'), optional=True, default=''),
             ToolArgument('style', 'text', argument_text('CSS-стиль', 'CSS style'), optional=True, default=''))),
         add_office_shape),
    )
