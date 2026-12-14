# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы создания и правки (арх §7): `create_document`, `create_document_gost`, `convert_document`, `edit_document`,
`add_office_chart`, `add_office_shape`, `merge_pdf`, `split_pdf`. Порождают файл — снапшот-контракт «обрыв»: повтор после загрузки снимка сделал
бы его второй раз.

Правка возвращает новый пакет Office. Замена текста доступна в docx, xlsx и pptx. Адресные операции Word
добавляют оформленные блоки и правят колонтитулы, поля номера и границы абзацев. В Excel адресуются ячейки
и строки, в PowerPoint — слайды.

Классификация формул разметки принадлежит писателю XLSX.
"""
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.multimodal import EffectorInputError
from kernel.tools import ToolArgument
from modules.documents import engine, formats, source_text, state, texts
from modules.documents.effectors.make import CELL_ADDRESSES_KEY, MARKUP_HINTS, WARNINGS_KEY
from modules.documents.tools.common import (Refusal, argument_text, choice, descriptor, document, effector, extract,
                                            flag, integer, page_count, parse_yaml, refusing, single, typed)

TARGETS = ('docx', 'pptx', 'xlsx', 'pdf')
CONVERT_TARGETS = ('markdown', 'html', 'docx', 'pptx', 'xlsx', 'pdf')
CHART_TYPES = ('bar', 'line', 'pie')
CHART_FORMATS = ('docx', 'pptx', 'xlsx')
#: Положения легенды диаграммы Office (`microooxml.Chart.set_legend`): иное библиотека не проверяет — проверка здесь.
LEGENDS = ('none', 'top', 'bottom', 'left', 'right')
SHAPE_FORMATS = ('pptx', 'docx')
GOST = ('gost-7.32', 'gost-2.105-eskd', 'gost-r-7.0.97')
GOST_TARGETS = ('docx', 'pdf')
#: Формат прежних вызовов закреплён договором тула.
GOST_DEFAULT_FORMAT = 'pdf'
#: Сколько предупреждений создания показать агенту строками; остальные — числом.
WARNINGS_SHOWN = 20


def _markup(content):
    return 'html' if content.lstrip().startswith('<') else 'markdown'


def _attachments(objects):
    distinct = {}
    for chunk in objects or ():
        if not isinstance(chunk, BinaryChunk):
            raise Refusal(texts.text('image_attachment_required', name=chunk.visible_name))
        distinct.setdefault(chunk.id, chunk)
    limit = state.SETTINGS.create.max_attachment_bytes
    if sum(chunk.size for chunk in distinct.values()) > limit:
        raise Refusal(texts.text('images_too_big', limit=limit))
    return list(distinct.values())


async def _generate(to, **source):
    if to == 'pdf':
        generator = 'generator_document_pdf'
    else:
        generator = 'generator_document_office'
        source['format'] = to
    try:
        chunk = await effector(generator).invoke_async(source)
    except EffectorInputError as refusal:
        raise Refusal(texts.text('bad_markup', error=refusal.text)) from refusal
    return _with_warnings(chunk)


async def _from_markup(to, content, markup, objects=(), profile=None, formulas=False):
    if to in ('pptx', 'xlsx') and markup != 'html':
        raise Refusal(texts.text('markdown_office', format=to))
    source = TextChunk(content, type_hint=MARKUP_HINTS[markup])
    try:
        chunk = await effector('converter_document_from_markup').invoke_async(
            [source, *_attachments(objects)], {'format': to, 'profile': profile, 'formulas': formulas, 'language': texts.language()})
    except EffectorInputError as refusal:
        raise Refusal(texts.text('bad_markup', error=refusal.text)) from refusal
    return _with_warnings(chunk)


def _warning_line(warning):
    where = ' '.join(str(spot) for spot in (warning['part'], warning['ref']) if spot)
    message = f'{where}: {warning["message"]}' if where else warning['message']
    count = warning['count']
    repeat = texts.text('warning_repeat', count=count) if count > 1 else ''
    return f'  [{warning["code"]}] {message}{repeat}'


def _with_warnings(chunk):
    """Показать предупреждения рядом с файлом. Полные записи остаются в метаданных."""
    found, warnings = chunk.meta.find_visible(WARNINGS_KEY)
    if not found or not warnings:
        return chunk
    lines = [texts.text('created_with_warnings', count=len(warnings))]
    lines.extend(_warning_line(warning) for warning in warnings[:WARNINGS_SHOWN])
    if len(warnings) > WARNINGS_SHOWN:
        lines.append(texts.text('more_warnings', count=len(warnings) - WARNINGS_SHOWN))
    return '\n'.join(lines), chunk


@refusing('create_failed')
async def create_document(content, format, objects=(), formulas='false'):
    to = choice(format, 'format', TARGETS)
    allow = flag(formulas, 'formulas')
    return await _from_markup(to, content, _markup(content), objects, formulas=allow)


@refusing('create_failed')
async def create_document_gost(content, standard='gost-7.32', format=GOST_DEFAULT_FORMAT):
    style = choice(standard, 'standard', GOST)
    target = choice(format, 'format', GOST_TARGETS)
    return await _from_markup(target, content, _markup(content), profile=style)


def _text_file(text, to):
    hint, extension = ('text/html', 'html') if to == 'html' else ('text/markdown', 'md')
    return state.CTX.kernel_create_binary_chunk_from_bytes_atomic(text.encode('utf-8'), type_hint=hint,
                                                                  extension=extension)


@refusing('convert_failed')
async def convert_document(file_path, to, formulas='false', standard=''):
    target = choice(to, 'to', CONVERT_TARGETS)
    allow = flag(formulas, 'formulas')
    profile = choice(standard, 'standard', ('', *GOST)) or None
    chunk = single(file_path)
    fmt = await formats.recognize_chunk(chunk) if hasattr(chunk, 'try_read') else None
    if profile and (fmt is not None or target not in GOST_TARGETS):
        raise Refusal(texts.text('standard_conversion'))
    if fmt is None:
        text = await source_text.read_async(chunk)
        if target in ('markdown', 'html'):
            raise Refusal(texts.text('same_format', name=chunk.visible_name, format='text'))
        return await _from_markup(target, text, _markup(text), profile=profile, formulas=allow)
    if fmt.name == target:
        raise Refusal(texts.text('same_format', name=chunk.visible_name, format=fmt.name))
    chunk = typed(chunk, fmt)
    if target == 'pdf':
        return _with_warnings(await effector('converter_document_to_pdf').invoke_async(chunk))
    markup = 'html' if target in ('html', 'pptx', 'xlsx') else 'markdown'
    made = await extract(
        fmt, chunk, {'part': 'content', 'format': markup, 'hidden': 'ignore', 'indexed': target in ('markdown', 'html')})
    if target in ('markdown', 'html'):
        return _text_file(made[0].text, target)
    return await _from_markup(target, made[0].text, markup, formulas=allow)


async def _pdf(chunk):
    if await formats.recognize_chunk(chunk) is not formats.PDF:
        raise Refusal(texts.text('not_pdf', name=chunk.visible_name))
    return typed(chunk, formats.PDF)


def _ranges(value):
    """Диапазоны страниц через «;»: «1-3; ; 2-4» → ['1-3', '', '2-4'] (пусто — все страницы)."""
    return [part.strip() for part in value.split(';')] if value.strip() else []


@refusing('merge_failed')
async def merge_pdf(inputs, pages=''):
    if not inputs:
        raise Refusal(texts.text('one_file', argument='inputs', count=0))
    chunks = [await _pdf(chunk) for chunk in inputs]
    picks = _ranges(pages)
    if len(picks) > len(chunks):
        raise Refusal(texts.text('pages_count', count=len(chunks)))
    return await effector('processor_document_pdf_merge').invoke_async(chunks, {'pages': picks})


@refusing('split_failed')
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


def _word_step(spot, content):
    operation, _, address = spot.partition(':')
    operation = operation.casefold()
    if operation in ('append', 'after-heading', 'after-paragraph'):
        step = {'op': 'insert_markup', 'markup': _markup(content), 'content': content}
        if operation == 'after-heading' and address.strip():
            step['heading'] = address.strip()
        elif operation == 'after-paragraph':
            step['paragraph'] = integer(address, 'at')
        elif operation != 'append' or address:
            raise Refusal(texts.text('edit_at', value=spot))
        return step
    if operation == 'paragraph-border':
        return {'op': 'format_paragraph_border', 'paragraph': integer(address, 'at'), 'content': content}
    if operation in ('header', 'footer', 'page-number'):
        if operation == 'page-number':
            kind, _, location = address.partition(':')
        else:
            kind, location = operation, address
        number, _, variant = location.partition(':')
        kind, variant = kind.casefold(), variant.casefold()
        if kind not in ('header', 'footer') or variant not in ('default', 'first', 'even') or not number.isdecimal():
            raise Refusal(texts.text('edit_at', value=spot))
        return {'op': 'format_page_number' if operation == 'page-number' else 'set_header_footer',
                'kind': kind, 'section': int(number), 'variant': variant, 'content': content, 'markup': _markup(content)}
    return None


def _steps(at, content, fmt, formulas=False):
    """Адрес правки → шаги обработчика `processor_document_apply`; значения ячеек xlsx — через правила формул."""
    spot = at.strip()
    if spot.casefold().startswith('text:'):
        old = spot[5:]
        if not old:
            raise Refusal(texts.text('edit_at', value=at))
        return [{'op': 'replace_text', 'old': old, 'new': content}]
    lowered = spot.casefold()
    if fmt is formats.DOCX:
        if lowered.startswith('paragraph:'):
            index = integer(spot.split(':', 1)[1], 'at') - 1
            if content:
                return [{'op': 'insert_paragraph', 'index': index, 'text': content}]
            return [{'op': 'delete_paragraph', 'index': index}]
        step = _word_step(spot, content)
        if step is not None:
            return [step]
    if fmt is formats.PPTX and lowered.startswith('add-slide:'):
        return [{'op': 'append_slide', 'layout': spot[len('add-slide:'):].strip(), 'content': content}]
    if fmt is formats.PPTX and lowered.startswith('slide:'):
        index = integer(spot.split(':', 1)[1], 'at') - 1
        instruction = content.strip()
        if instruction.casefold().startswith('to:'):
            return [{'op': 'move_slide', 'from': index, 'to': integer(instruction[3:], 'to') - 1}]
        if instruction:
            raise Refusal(texts.text('edit_slide_content'))
        return [{'op': 'delete_slide', 'index': index}]
    if fmt is formats.XLSX:
        if lowered.startswith('add-sheet:'):
            return [{'op': 'append_sheet', 'name': spot[len('add-sheet:'):],
                     'content': content, 'formulas': formulas}]
        sheet, _, cell = spot.rpartition('!')
        if cell.casefold() == 'append':
            return [{'op': 'append_row', 'sheet': sheet,
                     'values': [_number(v) for v in content.split(';')], 'formulas': formulas}]
        action, separator, number = cell.casefold().partition(':')
        if separator and action in ('row', 'clear-row'):
            if content:
                raise Refusal(texts.text('edit_row_content'))
            if not number.isascii() or not number.isdecimal() or len(number) > 8:
                raise Refusal(texts.text('edit_at', value=at))
            op = 'clear_row' if action == 'clear-row' else 'delete_row'
            return [{'op': op, 'sheet': sheet, 'row': int(number)}]
        if cell and cell[0].isalpha() and cell[-1].isdigit():
            return [{'op': 'set_cell', 'sheet': sheet, 'cell': cell.upper(),
                     'value': _number(content), 'formulas': formulas}]
    raise Refusal(texts.text('edit_at', value=at))


@refusing('edit_failed')
async def edit_document(file_path, at, content='', formulas='false', objects=()):
    allow = flag(formulas, 'formulas')
    chunk, fmt = await document(file_path)
    if fmt is formats.PDF:
        raise Refusal(texts.text('edit_format', format='pdf'))
    steps = _steps(at, content, fmt, allow)
    if objects and steps[0]['op'] not in ('insert_markup', 'set_header_footer', 'append_sheet', 'append_slide'):
        raise Refusal(texts.text('edit_images'))
    attachments = _attachments(objects)
    try:
        made = await effector('processor_document_apply').invoke_async(
            [chunk, *attachments] if attachments else chunk, {'steps': steps, 'language': texts.language()})
    except EffectorInputError as error:
        raise Refusal(texts.text('edit_input', at=at, error=error.text)) from error
    result = _with_warnings(made)
    found, addresses = made.meta.find_visible(CELL_ADDRESSES_KEY)
    what = ', '.join(addresses) if found and addresses else at
    return (texts.text('edited', what=what), *(result if isinstance(result, tuple) else (result,)))


@refusing('create_failed')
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
    return await _generate(to, chart=chart)


@refusing('create_failed')
async def add_office_shape(shape, format='pptx', text='', style=''):
    to = choice(format, 'format', SHAPE_FORMATS)
    name = shape.strip()
    if name not in engine.SHAPES:
        # Имя уходит в атрибут разметки документа как есть: вне перечня — отказ, а не вставка в XML.
        raise Refusal(texts.text('shape_name', value=shape))
    return await _generate(to, shape={'shape': name, 'text': text, 'style': style})


FORMAT = ToolArgument('format', 'text', argument_text('docx, pptx, xlsx или pdf', 'docx, pptx, xlsx or pdf'))
STANDARD = argument_text('gost-7.32, gost-2.105-eskd или gost-r-7.0.97',
                         'gost-7.32, gost-2.105-eskd or gost-r-7.0.97')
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
                  'и xlsx (<workbook><sheet name="…">…). Картинки — в objects, в разметке — точное видимое имя '
                  'вложения, например ![](Схема цеха.png) или <img src="Схема цеха.png"/>. В Office SVG по умолчанию '
                  'вставляется как PNG, атрибут svg="vector" сохраняет также вектор. Родная диаграмма Office — '
                  '<chart>. В xlsx ячейка '
                  'таблицы с «=» в начале пишется текстом; формулой Excel она станет только с formulas=true.',
            'en': 'Create a docx, pptx, xlsx or pdf document from markdown or pseudo-html. Markdown is for text (docx, '
                  'pdf); pseudo-html is for layout and required for pptx (<presentation><slide>…) and xlsx '
                  '(<workbook><sheet name="…">…). Put images in objects and use the exact visible attachment name, '
                  'for example ![](Floor plan.png) or <img src="Floor plan.png"/>. Office uses PNG for SVG by default. '
                  'The svg="vector" attribute also keeps the vector. A native Office chart is <chart>. In xlsx a table '
                  'cell starting with "=" is written as text; it becomes an Excel formula only with formulas=true.'},
            (ToolArgument('content', 'text', argument_text('markdown или псевдо-html', 'markdown or pseudo-html')),
             FORMAT,
             ToolArgument('objects', 'chunks', argument_text('картинки для вставки', 'images to insert'),
                          optional=True), FORMULAS)), create_document),
        (descriptor('create_document_gost', {
            'ru': 'Документ по ГОСТ из Markdown или псевдо-HTML. PDF по умолчанию, format=docx для Word. '
                  'gost-7.32 — отчёт о НИР, gost-r-7.0.97 — организационно-распорядительный документ. '
                  'Рамка и основная надпись gost-2.105-eskd доступны в PDF.',
            'en': 'Create a GOST document from Markdown or pseudo-HTML. Defaults to PDF, use format=docx for Word. '
                  'gost-7.32 is for research reports and gost-r-7.0.97 for administrative documents. '
                  'The gost-2.105-eskd page frame and title block are available in PDF.'},
            (ToolArgument('content', 'text', argument_text('markdown или псевдо-html', 'markdown or pseudo-html')),
             ToolArgument('standard', 'text', STANDARD, optional=True, default=settings.gost.default_style),
             ToolArgument('format', 'text', argument_text('pdf или docx', 'pdf or docx'),
                          optional=True, default=GOST_DEFAULT_FORMAT))), create_document_gost),
        (descriptor('convert_document', {
            'ru': 'Перевести документ в другой формат или выгрузить его в файл Markdown или HTML. Из Markdown и '
                  'TXT можно создать DOCX или PDF. Псевдо-HTML подходит также для XLSX и PPTX. Для источника '
                  'укажите полный ID вложения. Файл сначала загрузите через read_binary_file или read_file(mode=attachment). При переводе Office в PDF '
                  'сохраняется вид страницы и доступен поиск по тексту. При других переводах вёрстка упрощается. '
                  'Задайте standard для создания DOCX или PDF по ГОСТ из текстового файла.',
            'en': 'Convert a document or export it to a Markdown or HTML file. Make DOCX or PDF from Markdown '
                  'or plain text. Pseudo-HTML also supports XLSX and PPTX. Give the full ID of a document attachment. First load a workspace file with '
                  'read_binary_file or read_file(mode=attachment). Office to PDF preserves the page layout and searchable '
                  'text. Other conversions simplify the layout. Set standard to make GOST DOCX or PDF from a text file.'},
            (ToolArgument('file_path', 'chunks', argument_text('полный ID вложения документа или текстового файла',
                                                              'the full ID of a document or text attachment')),
             ToolArgument('to', 'text', argument_text('markdown, html, docx, pptx, xlsx или pdf',
                                                      'markdown, html, docx, pptx, xlsx or pdf')),
             FORMULAS, ToolArgument('standard', 'text', STANDARD, optional=True))),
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
            'ru': 'Создать исправленную копию готового docx, xlsx или pptx. at — что '
                  'править: «text:<старый текст>» — заменить его на content (и в pptx); xlsx: «Лист1!B2» или «B2» — '
                  'вписать content в ячейку (формула требует formulas=true), «add-sheet:Имя» — добавить в конец лист из разметки, «Лист1!append» — дописать строку (значения '
                  'через ;), «Лист1!row:5» удаляет строку со сдвигом, «Лист1!clear-row:5» очищает значения без сдвига. Оба без content. docx: «paragraph:3» — вставить абзац content перед '
                  'третьим (пустой content — удалить его). Для оформленного Markdown или HTML в Word используйте '
                  'at="append", "after-heading:Название" или "after-paragraph:3". Картинки передаются в objects. '
                  '«footer:2:default» задаёт обычный нижний колонтитул секции 2, пустой content отключает этот вариант. '
                  'Выбор header/footer и default/first/even. «page-number:footer:2:default» форматирует поле PAGE, '
                  '«paragraph-border:3» — границу абзаца по CSS из content. pptx: «slide:2» — удалить слайд, content «to:5» — '
                  'переставить. «add-slide:Имя» или «add-slide:#2» добавляет слайд из HTML на макете по имени или номеру с 1.',
            'en': 'Return an edited copy of a docx, xlsx or pptx. at says what to edit: '
                  '"text:<old text>" — replace it with content (also in pptx); xlsx: "Sheet1!B2" or "B2" — put content '
                  'into the cell (formulas require formulas=true), "add-sheet:Name" — append a sheet from a markup fragment, "Sheet1!append" — add a row (values separated by ;), '
                  '"Sheet1!row:5" deletes and shifts up, "Sheet1!clear-row:5" clears values in place. Omit content for both. docx: "paragraph:3" — insert the content paragraph before the third '
                  '(empty content deletes it). Insert formatted Markdown or HTML in Word with "append", '
                  '"after-heading:Title" or "after-paragraph:3". Attach images in objects. '
                  '"footer:2:default" sets the ordinary footer of section 2; empty content blanks that variant. '
                  'Choose header/footer and default/first/even. "page-number:footer:2:default" formats PAGE, '
                  '"paragraph-border:3" styles the paragraph border. Give CSS in content for those formatting edits. '
                  'pptx: "slide:2" deletes a slide and content "to:5" moves it. '
                  'Use "add-slide:Name" or "add-slide:#2" to append an HTML slide body using a layout name or 1-based number.'},
            (ToolArgument('file_path', 'chunks', argument_text('документ docx, xlsx или pptx',
                                                               'a docx, xlsx or pptx document')),
             ToolArgument('at', 'text', argument_text('что править (см. описание)', 'what to edit (see the description)')),
             ToolArgument('content', 'text', argument_text('новый текст или значение', 'the new text or value'),
                          optional=True, default=''), EDIT_FORMULAS,
             ToolArgument('objects', 'chunks', argument_text('картинки для фрагмента Word, листа Excel или слайда PowerPoint',
                                                             'pictures for a Word fragment, Excel sheet or PowerPoint slide'),
                          optional=True))), edit_document),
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
