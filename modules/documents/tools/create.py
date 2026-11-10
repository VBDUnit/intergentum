# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы создания и правки (арх §7): `create_document`, `create_document_gost`, `convert_document`, `edit_document`,
`add_office_chart`, `add_office_shape`, `merge_pdf`, `split_pdf`. Порождают файл — снапшот-контракт «обрыв»: повтор после загрузки снимка сделал
бы его второй раз.

Решения владельца 27.10: в готовый документ библиотеки умеют только текст (замена, ячейки, абзацы, порядок слайдов) —
диаграмма и автофигура Office кладутся в новый документ, `insert_svg` и вложения правки не регистрируются. Склейка,
разбивка pdf и перевод office → pdf — с семейства microdoc 1.2.0 (решение владельца 28.10). Адрес правки `at` (арх §18 TODO — форма выбрана здесь, в отчёт архитектору):
`text:<что заменить>` — во всех форматах; xlsx — `<лист>!<ячейка>`, `<ячейка>`, `<лист>!append`, `<лист>!row:<N>`;
docx — `paragraph:<N>`; pptx — `slide:<N>`.

Формулы Excel (решение владельца 03.11) — только явным режимом `formulas=true` и по белому списку функций
(`modules/documents/formulas.py`): без режима ячейка xlsx с «=» в начале при создании книги пишется текстом, правка
такой ячейки — отказ."""
from kernel.tools import ToolArgument
from modules.documents import engine, formats, formulas as formula_rules, state, texts
from modules.documents.effectors.make import WARNINGS_KEY
from modules.documents.tools.common import (Refusal, argument_text, choice, descriptor, document, effector, extractor,
                                            flag, page_count, parse_yaml, refusing, single, typed)

TARGETS = ('docx', 'pptx', 'xlsx', 'pdf')
CONVERT_TARGETS = ('markdown', 'html', 'docx', 'pptx', 'xlsx', 'pdf')
CHART_TYPES = ('bar', 'line', 'pie')
CHART_FORMATS = ('docx', 'pptx', 'xlsx')
#: Положения легенды диаграммы Office (`microooxml.Chart.set_legend`): иное библиотека не проверяет — проверка здесь.
LEGENDS = ('none', 'top', 'bottom', 'left', 'right')
SHAPE_FORMATS = ('pptx', 'docx')
GOST = ('gost-7.32', 'gost-2.105-eskd', 'gost-r-7.0.97')
#: Картинки для вставки едут во входе генератора — в пределах потолка структуры менеджера (1 МиБ по умолчанию).
IMAGES_LIMIT = 900 * 1024
TEXT_HINTS = ('text/markdown', 'text/html', 'text/plain', 'text/x-markdown')
#: Сколько предупреждений создания показать агенту строками; остальные — числом.
WARNINGS_SHOWN = 20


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


async def _office(to, content, markup, images=None, profile=None, formulas=False):
    if to == 'xlsx':
        content = formula_rules.workbook(content, formulas)
    if to == 'pdf':
        return await effector('generator_document_pdf').invoke_async(
            {'content': content, 'markup': markup, 'profile': profile, 'images': images or {}})
    if to in ('pptx', 'xlsx') and markup != 'html':
        raise Refusal(texts.text('markdown_office', format=to))
    return await effector('generator_document_office').invoke_async(
        {'content': content, 'markup': markup, 'format': to, 'profile': profile, 'images': images or {}})


def _with_warnings(chunk):
    """Документ создан; что из разметки не подействовало (канал предупреждений microdoc 1.4.0) — агенту строками
    рядом с файлом: это подсказка, как писать разметку (письмо автора microdoc 10.11). Без предупреждений — файл."""
    found, warnings = chunk.meta.find_visible(WARNINGS_KEY)
    if not found or not warnings:
        return chunk
    lines = [texts.text('created_with_warnings', count=len(warnings))]
    lines += [f'  {line}' for line in warnings[:WARNINGS_SHOWN]]
    if len(warnings) > WARNINGS_SHOWN:
        lines.append(texts.text('more_warnings', count=len(warnings) - WARNINGS_SHOWN))
    return '\n'.join(lines), chunk


@refusing(broken='bad_markup')
async def create_document(content, format, objects=(), formulas='false'):
    to = choice(format, 'format', TARGETS)
    allow = flag(formulas, 'formulas')
    return _with_warnings(await _office(to, content, _markup(content), await _images(objects), formulas=allow))


@refusing(broken='bad_markup')
async def create_document_gost(content, standard='gost-7.32'):
    style = choice(standard, 'standard', GOST)
    return _with_warnings(await _office('pdf', content, _markup(content), profile=style))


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
async def convert_document(file_path, to, formulas='false'):
    target = choice(to, 'to', CONVERT_TARGETS)
    allow = flag(formulas, 'formulas')
    chunk = single(file_path)
    fmt = await formats.recognize_chunk(chunk) if hasattr(chunk, 'try_read') else None
    if fmt is None:
        if chunk.type_hint not in TEXT_HINTS and hasattr(chunk, 'try_read'):
            raise Refusal(texts.text('not_document', name=chunk.visible_name))
        text = await _source_text(chunk)
        if target in ('markdown', 'html'):
            raise Refusal(texts.text('same_format', name=chunk.visible_name, format='text'))
        return await _office(target, text, _markup(text), formulas=allow)
    if fmt.name == target:
        raise Refusal(texts.text('same_format', name=chunk.visible_name, format=fmt.name))
    chunk = typed(chunk, fmt)
    if target == 'pdf':
        return await effector('converter_document_to_pdf').invoke_async(chunk)
    markup = 'html' if target in ('html', 'pptx', 'xlsx') else 'markdown'
    made = await extractor(fmt).invoke_async(chunk, {'part': 'content', 'format': markup, 'hidden': 'ignore'})
    if target in ('markdown', 'html'):
        return _text_file(made[0].text, target)
    return await _office(target, made[0].text, markup, formulas=allow)


async def _pdf(chunk):
    if await formats.recognize_chunk(chunk) is not formats.PDF:
        raise Refusal(texts.text('not_pdf', name=chunk.visible_name))
    return typed(chunk, formats.PDF)


def _ranges(value):
    """Диапазоны страниц через «;»: «1-3; ; 2-4» → ['1-3', '', '2-4'] (пусто — все страницы)."""
    return [part.strip() for part in value.split(';')] if value.strip() else []


@refusing
async def merge_pdf(inputs, pages=''):
    if not inputs:
        raise Refusal(texts.text('one_file', argument='inputs', count=0))
    chunks = [await _pdf(chunk) for chunk in inputs]
    picks = _ranges(pages)
    if len(picks) > len(chunks):
        raise Refusal(texts.text('pages_count', count=len(chunks)))
    return await effector('processor_document_pdf_merge').invoke_async(chunks, {'pages': picks})


@refusing
async def split_pdf(file_path, pages=''):
    chunk = await _pdf(single(file_path))
    ranges = _ranges(pages)
    limit = state.SETTINGS.pdf.split_max_parts
    count = len(ranges) if ranges else await page_count(chunk)
    if count > limit:
        raise Refusal(texts.text('split_parts', count=count, limit=limit))
    return list(await effector('processor_document_pdf_split').invoke_async(chunk, {'ranges': ranges}))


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


def _steps(at, content, fmt, formulas=False):
    """Адрес правки → шаги обработчика `processor_document_apply`; значения ячеек xlsx — через правила формул."""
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
            return [{'op': 'append_row', 'sheet': sheet,
                     'values': [formula_rules.cell_value(_number(v), formulas) for v in content.split(';')]}]
        if cell.casefold().startswith('row:'):
            return [{'op': 'delete_row', 'sheet': sheet, 'row': int(cell[4:])}]
        if cell and cell[0].isalpha() and cell[-1].isdigit():
            return [{'op': 'set_cell', 'sheet': sheet, 'cell': cell.upper(),
                     'value': formula_rules.cell_value(_number(content), formulas)}]
    raise Refusal(texts.text('edit_at', value=at))


@refusing
async def edit_document(file_path, at, content='', formulas='false'):
    allow = flag(formulas, 'formulas')
    chunk, fmt = await document(file_path)
    if fmt is formats.PDF:
        raise Refusal(texts.text('edit_format', format='pdf'))
    steps = _steps(at, content, fmt, allow)
    made = await effector('processor_document_apply').invoke_async(chunk, {'steps': steps})
    return (texts.text('edited', what=at), made)


@refusing
async def add_office_chart(type, series, format='docx', title='', legend='', stacked='false'):
    kind = type.strip().casefold()
    if kind not in CHART_TYPES:
        raise Refusal(texts.text('chart_type', value=type))
    data = parse_yaml(series, 'series')
    shape = 'series: "name: [values]" or "name:" with "category: value" lines'
    if not isinstance(data, dict) or not data or not all(isinstance(values, (list, dict)) and values
                                                         for values in data.values()):
        raise Refusal(texts.text('bad_argument', error=shape))
    to = choice(format, 'format', CHART_FORMATS)
    where = choice(legend, 'legend', LEGENDS) if legend.strip() else None
    series = [[str(name), list(values.items()) if isinstance(values, dict) else values]
              for name, values in data.items()]
    chart = {'type': kind, 'series': series, 'title': title, 'legend': where, 'stacked': flag(stacked, 'stacked')}
    return await effector('generator_document_office').invoke_async({'format': to, 'chart': chart})


@refusing
async def add_office_shape(shape, format='pptx', text='', style=''):
    to = choice(format, 'format', SHAPE_FORMATS)
    name = shape.strip()
    if name not in engine.SHAPES:
        # Имя уходит в атрибут разметки документа как есть: вне перечня — отказ, а не вставка в XML.
        raise Refusal(texts.text('shape_name', value=shape))
    return await effector('generator_document_office').invoke_async(
        {'format': to, 'shape': {'shape': name, 'text': text, 'style': style}})


FORMAT = ToolArgument('format', 'text', argument_text('docx, pptx, xlsx или pdf', 'docx, pptx, xlsx or pdf'))
#: Режим формул Excel: умолчание — выключен, всегда (решение владельца 03.11: формула — только явным режимом), поэтому
#: оно не настройка оператора, а свойство тула.
FORMULAS_OFF = 'false'
FORMULAS = ToolArgument('formulas', 'text', argument_text(
    'true — ячейки xlsx с «=» в начале записать формулами (только распространённые функции, без ссылок наружу); '
    'false — текстом',
    'true writes xlsx cells starting with "=" as formulas (common functions only, no outside links); false writes '
    'them as text'), optional=True, default=FORMULAS_OFF)
EDIT_FORMULAS = ToolArgument('formulas', 'text', argument_text(
    'true — значение ячейки xlsx с «=» в начале записать формулой (только распространённые функции, без ссылок '
    'наружу); false — такое значение не записывается',
    'true writes an xlsx cell value starting with "=" as a formula (common functions only, no outside links); with '
    'false such a value is not written'), optional=True, default=FORMULAS_OFF)


def tools(settings):
    return (
        (descriptor('create_document', {
            'ru': 'Создать документ docx, pptx, xlsx или pdf из markdown или псевдо-html. markdown — для текста '
                  '(docx, pdf); псевдо-html — когда нужна вёрстка, и обязательно для pptx (<presentation><slide>…) '
                  'и xlsx (<workbook><sheet name="…">…). Картинки — вложениями в objects, в тексте — по имени '
                  'файла: ![](схема.png) или <img src="схема.png"/>. Родная диаграмма Office — <chart>. В xlsx ячейка '
                  'таблицы с «=» в начале пишется текстом; формулой Excel она станет только с formulas=true.',
            'en': 'Create a docx, pptx, xlsx or pdf document from markdown or pseudo-html. Markdown is for text (docx, '
                  'pdf); pseudo-html is for layout and required for pptx (<presentation><slide>…) and xlsx '
                  '(<workbook><sheet name="…">…). Images go as attachments in objects and are referenced by file name: '
                  '![](diagram.png) or <img src="diagram.png"/>. A native Office chart is <chart>. In xlsx a table '
                  'cell starting with "=" is written as text; it becomes an Excel formula only with formulas=true.'},
            (ToolArgument('content', 'text', argument_text('markdown или псевдо-html', 'markdown or pseudo-html')),
             FORMAT,
             ToolArgument('objects', 'chunks', argument_text('картинки для вставки', 'images to insert'),
                          optional=True), FORMULAS)), create_document),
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
                  'html → docx, pptx, xlsx, pdf. Вёрстка при переводе упрощается — кроме docx, pptx и xlsx → pdf: '
                  'там страницы как в документе, текст остаётся текстом (ищется и копируется).',
            'en': 'Convert a document to another format: to markdown or html (as a file), pdf → docx, markdown or '
                  'html text → docx, pptx, xlsx, pdf. Layout is simplified on the way — except docx, pptx and xlsx → '
                  'pdf: pages stay as in the document and text stays text (searchable and copyable).'},
            (ToolArgument('file_path', 'chunks', argument_text('документ или текстовый файл', 'a document or a text file')),
             ToolArgument('to', 'text', argument_text('markdown, html, docx, pptx, xlsx или pdf',
                                                      'markdown, html, docx, pptx, xlsx or pdf')), FORMULAS)),
         convert_document),
        (descriptor('merge_pdf', {
            'ru': 'Склеить несколько pdf в один по порядку файлов. pages — какие страницы брать из каждого, через «;» '
                  'по порядку файлов: «; 2-4» — первый целиком, из второго 2–4; «z» — последняя, «r2» — вторая с '
                  'конца. Закладки и ссылки внутри страниц сохраняются; теги и вложенные файлы — нет.',
            'en': 'Merge several pdf files into one in the order given. pages says which pages to take from each, '
                  'separated by ";" in file order: "; 2-4" takes the first whole and pages 2-4 of the second; "z" is '
                  'the last page, "r2" the second from the end. Bookmarks and links inside pages are kept; tags and '
                  'embedded files are not.'},
            (ToolArgument('inputs', 'chunks', argument_text('pdf-файлы по порядку, по одному на строке',
                                                            'pdf files in order, one per line')),
             ToolArgument('pages', 'text', argument_text('страницы каждого через «;»', 'pages of each, separated by ;'),
                          optional=True, default=''))), merge_pdf),
        (descriptor('split_pdf', {
            'ru': 'Разбить pdf на части — по файлу на часть. pages — части через «;»: «1-3; 4-z» — два файла; '
                  '«2,5» — один файл из страниц 2 и 5. Пусто — по файлу на каждую страницу.',
            'en': 'Split a pdf into parts, one file per part. pages lists the parts separated by ";": "1-3; 4-z" '
                  'gives two files; "2,5" gives one file of pages 2 and 5. Empty gives one file per page.'},
            (ToolArgument('file_path', 'chunks', argument_text('один pdf', 'one pdf')),
             ToolArgument('pages', 'text', argument_text('части через «;»', 'parts separated by ;'), optional=True,
                          default=''))), split_pdf),
        (descriptor('edit_document', {
            'ru': 'Поправить готовый docx или xlsx на месте — всё прочее оформление остаётся как было. at — что '
                  'править: «text:<старый текст>» — заменить его на content (и в pptx); xlsx: «Лист1!B2» или «B2» — '
                  'вписать content в ячейку (число, текст или =формула — только с formulas=true), «Лист1!append» — дописать строку (значения '
                  'через ;), «Лист1!row:5» — удалить строку; docx: «paragraph:3» — вставить абзац content перед '
                  'третьим (пустой content — удалить его); pptx: «slide:2» — удалить слайд, content «to:5» — '
                  'переставить. pdf и вёрстку pptx не правят: соберите документ заново create_document.',
            'en': 'Edit a docx or xlsx in place — all other formatting stays as it was. at says what to edit: '
                  '"text:<old text>" — replace it with content (also in pptx); xlsx: "Sheet1!B2" or "B2" — put content '
                  'into the cell (number, text or =formula — only with formulas=true), "Sheet1!append" — add a row (values separated by ;), '
                  '"Sheet1!row:5" — delete a row; docx: "paragraph:3" — insert the content paragraph before the third '
                  '(empty content deletes it); pptx: "slide:2" — delete the slide, content "to:5" moves it. pdf and '
                  'pptx layout are not edited: rebuild the document with create_document.'},
            (ToolArgument('file_path', 'chunks', argument_text('документ docx, xlsx или pptx',
                                                               'a docx, xlsx or pptx document')),
             ToolArgument('at', 'text', argument_text('что править (см. описание)', 'what to edit (see the description)')),
             ToolArgument('content', 'text', argument_text('новый текст или значение', 'the new text or value'),
                          optional=True, default=''), EDIT_FORMULAS)), edit_document),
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
