# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Работа с библиотеками модуля — только в процессах-воркерах пула (эффекторы модуля `pool_only`, арх §9: «разбор и
сборка форматов исполняются в пуле, упавший разбор не роняет процесс»).

Здесь нет ядра: вход — байты и простые значения, выход — байты и простые значения; чанки собирают сеансы эффекторов.
Библиотеки — свои копии из `lib/` (импорт лениво, в воркере): семейство microdoc (`microread` — чтение и скрытое,
`microooxml` — создание и правка office, `microdocx` — docx по ГОСТ, `micropdf` — pdf по ГОСТ, `microviz` — рисование
всех четырёх форматов), `microplotlib` (графики и формулы), `microbarcode` (коды), `microqrdetect` (чтение QR),
`microimg` (растр svg, коллаж, декод фото). Дверь хоста — дверь библиотек по умолчанию: соседок они находят в той же
папке `lib/`, мир воркера — их среда. **Кроме шрифтов ОС** (решение владельца 03.11): к ним — только дверь шрифтов
(`lib/fontgate`: чтение, файл шрифта, одна папка системных шрифтов ОС; в воркере — прямо в ОС тем же фильтром);
`[render].system_fonts` — выключатель «шрифты ОС этой дверью или только встроенные» (`setup`).

Между библиотеками — только байты (README семейства §3). Одна сборка поставщиков (`REGISTRY` microviz, слитый с
microread) даёт документу сразу содержимое, вид и правку."""
import csv
import io
from html import escape
from contextlib import closing
from dataclasses import dataclass, replace

HIDDEN_KEY = 'documents.hidden_found'
SOURCE_KEY = 'documents.source'
SOURCE_UNIT_KEY = 'documents.source_unit'
REFUSAL_KEY = 'documents.refusal'
FORMATS_OFFICE = ('docx', 'pptx', 'xlsx')
PIXELS_PER_INCH = 72


class Refusal(Exception):
    """Ожидаемый отказ (вход не тот, возможности нет): текст для агента — по ключу банка текстов модуля и
    значениям; сеанс эффектора отдаёт его структурой, тул — словами."""

    def __init__(self, key, **values):
        super().__init__(key)
        self.key = key
        self.values = values


# --- библиотеки и сборка ---

_REGISTRY = []
_FONTS = []
#: Дверь шрифтов процесса для microviz / micropdf (`fontgate.MicrodocFontHost`; одна на процесс — смена хоста у
#: библиотек сбрасывает их индекс шрифтов).
_FONT_HOST = []


def libs():
    from modules.documents.lib import microdocx, microooxml, micropdf, microread, microviz
    return microread, microooxml, microdocx, micropdf, microviz


def registry():
    """Сборка поставщиков: вид и правка microviz + содержимое и расшифровка microread (одна на процесс)."""
    if not _REGISTRY:
        microread, _ooxml, _docx, _pdf, microviz = libs()
        microviz.REGISTRY.merge(microread.REGISTRY)       # сливает на месте: существующие поставщики не вытесняются
        _REGISTRY.append(microviz.REGISTRY)
    return _REGISTRY[0]


def setup(system_fonts):
    """Источники шрифтов процесса для рисования: шрифты ОС дверью шрифтов (и их метрические двойники) или только
    встроенные. Включённый выключатель открывает ровно дверь шрифтов: у microviz и micropdf системные папки ОС,
    окружение и реестр Windows выключены (`system=False`), папка — одна, папка шрифтов ОС, хост шрифтов — дверь
    (`fontgate.MicrodocFontHost`); у своей копии microimg файловые методы двери либы заменяет дверь шрифтов."""
    from modules.documents.lib import fontgate, microimg
    wanted = bool(system_fonts)
    if _FONTS and _FONTS[0] == wanted:
        return
    _read, _ooxml, _docx, micropdf, microviz = libs()
    if not _FONT_HOST:
        gate = fontgate.os_gate()
        _FONT_HOST.append(fontgate.MicrodocFontHost(gate))
        door = microimg.get_host()
        if not getattr(door, 'font_gate', False):
            microimg.set_host(fontgate.MicroimgDoor(gate, door))
    host = _FONT_HOST[0]
    dirs = host.dirs() if wanted else ()
    microviz.font_sources(system=False, dirs=dirs, host=host)
    micropdf.font_sources(system=False, dirs=dirs, host=host)
    microimg.set_system_fonts(wanted)
    _FONTS[:] = [wanted]


def open_viz(data, password=None):
    """Документ с содержимым, видом и правкой (зашифрованный office — сначала расшифровка чтением)."""
    microread, _ooxml, _docx, _pdf, microviz = libs()
    if password:
        plain = microread.open(data, password=password)
        if plain.format != 'pdf':
            data, password = plain.bytes, None
    return microviz.open(data, password=password, registry=registry())


def error_kind(error):
    """Род ошибки библиотеки: `malformed`, `unsupported`, `limit` или `None` (не ошибка библиотеки)."""
    names = [klass.__name__ for klass in type(error).__mro__]
    if 'LimitExceededError' in names or 'Burnout' in names or 'VegetativeError' in names:
        return 'limit'
    if 'MalformedError' in names or 'InputError' in names or 'CodeError' in names or 'ImageError' in names:
        return 'malformed'
    if 'UnsupportedError' in names:
        return 'unsupported'
    return None


# --- страницы ---

def page_indexes(spec, count):
    """Страницы «1-3,5» (с единицы) → номера с нуля по порядку; пусто — все. Вне документа — отказ."""
    spec = (spec or '').strip()
    if not spec or spec.casefold() == 'all':
        return list(range(count))
    if count <= 0:
        raise Refusal('pages_out', spec=spec, count=count)
    picked = []
    for part in spec.replace(' ', '').split(','):
        if not part:
            continue
        try:
            if '-' in part:
                low, _, high = part.partition('-')
                first = int(low) if low else 1
                last = int(high) if high else count
            else:
                first = last = int(part)
        except ValueError as error:
            raise Refusal('bad_argument', error=f'pages: {part}') from error
        if first < 1 or last > count or first > last:
            raise Refusal('pages_out', spec=spec, count=count)
        picked.extend(index for index in range(first - 1, last) if index not in picked)
    return picked


# --- чтение ---

@dataclass(frozen=True)
class _TextSection:
    unit: object
    text: str
    hidden_found: bool = False
    format: str = 'markdown'


def _read_limits(hidden, marks, show_uncertain, pptx_show_uncertain=None):
    microread = libs()[0]
    return microread.Limits(hidden=microread.HiddenConfig().all(microread.Mode(hidden)), hidden_marks=marks,
                            block_mode='page', finding_notices=True, pdf_media=False, pdf_show_uncertain=show_uncertain,
                            pptx_show_uncertain=show_uncertain if pptx_show_uncertain is None else pptx_show_uncertain)


def _source_groups(doc, pages, accepted):
    microread = libs()[0]
    count = doc.source_unit_count() if pages else None
    picked = None if count is None else [index + 1 for index in page_indexes(pages, count)]
    doc.limits = replace(doc.limits, source_numbers=picked, source_boundaries=True)
    units = {}
    with closing(doc.iter_blocks()) as blocks:
        for block in blocks:
            if isinstance(block, microread.SourceUnit):
                current = []
                units[block.number] = (block, current)
            elif isinstance(block, accepted):
                current.append(block)
    return units.values() if picked is None else (units[number] for number in picked)


def _source_texts(doc, pages, *, native_html=False):
    microread = libs()[0]
    sections = []
    accepted = (microread.TextBlock, microread.FindingNotice)
    if native_html:
        doc.limits = replace(doc.limits, source_html=True)
        accepted += (microread.HtmlBlock,)
    for unit, blocks in _source_groups(doc, pages, accepted):
        texts = []
        masked = False
        for block in blocks:
            if isinstance(block, microread.FindingNotice):
                masked |= block.category is microread.Category.MASKED
            elif isinstance(block, microread.HtmlBlock):
                texts.append(block.html)
            elif native_html:
                texts.append(f'<p>{escape(block.markdown)}</p>')
            else:
                texts.append(block.markdown)
        sections.append(_TextSection(unit, '\n\n'.join(texts), masked, 'html' if native_html else 'markdown'))
    return sections


def _docx_units(doc, pages):
    microread, _, _, _, microviz = libs()
    view = open_viz(doc.bytes)
    count = microviz.docx_page_source_count(view)
    for index in page_indexes(pages, count):
        yield microread.SourceUnit(index + 1, 'page'), microviz.docx_page_source(view, index)


def _docx_texts(doc, pages, hidden, indexed, fmt):
    from modules.documents import docx_text
    microread = libs()[0]
    sections = []
    mode = microread.Mode(hidden)
    mark = microread.findings_html if doc.limits.hidden_marks == 'html' else microread.findings_markdown
    for unit, blocks in _docx_units(doc, pages):
        body = (docx_text.page_html(blocks, heading_offset=int(indexed)) if fmt == 'html' else
                docx_text.page_text(blocks, markdown=True, heading_offset=int(indexed)))
        pieces = [body]
        masked = False
        if mode is not microread.Mode.IGNORE:
            for kind, content in docx_text.page_findings(blocks):
                finding = microread.Finding(kind, content, _section_label(unit))
                masked |= finding.category is microread.Category.MASKED
                pieces.append(mark(finding, mode, doc.organism))
        sections.append(_TextSection(unit, '\n\n'.join(piece for piece in pieces if piece), masked, fmt))
    return sections


def _flat_docx_text(doc):
    microread = libs()[0]
    texts = []
    masked = False
    with closing(doc.iter_blocks()) as blocks:
        for block in blocks:
            if isinstance(block, microread.TextBlock):
                texts.append(block.markdown)
            elif isinstance(block, microread.FindingNotice) and block.category is microread.Category.MASKED:
                masked = True
    return _TextSection(None, '\n\n'.join(texts), masked)


def _section_label(unit):
    name = ' '.join(unit.name.split())
    label = f'{unit.kind.capitalize()} {unit.number}'
    return f'{label} — {name}' if name else label


def _open_content(data, fmt, hidden, show_uncertain, password, pptx_show_uncertain=None):
    microread = libs()[0]
    marks = 'html' if fmt == 'html' else 'markdown'
    try:
        return microread.open(data, password=password, limits=_read_limits(hidden, marks, show_uncertain, pptx_show_uncertain))
    except Exception as error:
        if password is None and error_kind(error) == 'unsupported' and _looks_encrypted(data):
            raise Refusal('encrypted') from error
        raise


def _text_sections(doc, pages, hidden, indexed, *, fmt, addressed=False):
    if doc.format == 'docx':
        if fmt == 'html' or pages or indexed or addressed:
            return _docx_texts(doc, pages, hidden, indexed, fmt)
        return [_flat_docx_text(doc)]
    return _source_texts(doc, pages, native_html=doc.format in ('xlsx', 'pptx') and fmt == 'html')


def _section_text(section, indexed, native_html):
    if native_html:
        heading = f'<h1>{escape(_section_label(section.unit))}</h1>' if indexed else ''
        content = heading + section.text
        unit = section.unit
        label = f' data-name="{escape(unit.name, quote=True)}"' if unit.name else ''
        return f'<section data-{unit.kind}="{unit.number}"{label}>{content}</section>' if content else ''
    if indexed and section.unit is not None:
        return f'# {_text(_section_label(section.unit))}\n\n{section.text}'
    return section.text


def _serialize_text(doc, fmt, sections, indexed):
    native_html = fmt == 'html' and all(section.format == 'html' for section in sections)
    text = '\n\n'.join(_section_text(section, indexed, native_html) for section in sections)
    if fmt == 'html' and not native_html:
        return registry().need('markup', 'markdown').to_html(text, None, doc.organism)
    return text


def read(data, *, fmt='markdown', pages='', hidden='ignore', indexed=False, show_uncertain=True, password=None):
    """Текст документа и число выбранных исходных единиц."""
    doc = _open_content(data, fmt, hidden, show_uncertain, password)
    sections = _text_sections(doc, pages, hidden, indexed, fmt=fmt)
    pieces = [section for section in sections if indexed or section.text]
    return {'text': _serialize_text(doc, fmt, pieces, indexed), 'format': doc.format, 'blocks': len(pieces),
            'hidden_found': any(section.hidden_found for section in sections)}


def read_sections(data, *, fmt='markdown', pages='', hidden='ignore', indexed=False, show_uncertain=True):
    """Текст и адрес каждой исходной единицы, включая пустые страницы, слайды и листы."""
    doc = _open_content(data, fmt, hidden, show_uncertain, None)
    for section in _text_sections(doc, pages, hidden, indexed, fmt=fmt, addressed=True):
        unit = section.unit
        yield {'text': _serialize_text(doc, fmt, [section], indexed), 'source': _section_label(unit),
               'source_unit': {'kind': unit.kind, 'number': unit.number, 'name': unit.name},
               'hidden_found': section.hidden_found}


def _table_rows(lines):
    rows = []
    for line in lines:
        cells = line.strip().strip('|').split('|')
        cells = [cell.strip().replace('**', '') for cell in cells]
        if all(set(cell) <= set('-: ') for cell in cells):
            continue        # строка-разделитель markdown
        rows.append(cells)
    return rows


def markdown_tables(text):
    """Таблицы markdown в тексте → списки строк ячеек (по порядку)."""
    tables, current = [], []
    for line in text.splitlines():
        if line.lstrip().startswith('|'):
            current.append(line)
        elif current:
            tables.append(_table_rows(current))
            current = []
    if current:
        tables.append(_table_rows(current))
    return [table for table in tables if table]


def tables(data, *, pages='', table_format='markdown', show_uncertain=True, password=None):
    """Таблицы и исходная единица каждой таблицы."""
    doc = _open_content(data, 'markdown', 'ignore', show_uncertain, password)
    literal = doc.format in ('xlsx', 'pptx')
    if literal:
        microread = libs()[0]
        doc.limits = replace(doc.limits, source_tables=True)
        sections = ((f'{_section_label(unit)} · {table.address}', table.rows)
                    for unit, found in _source_groups(doc, pages, microread.SourceTable) for table in found)
    elif doc.format == 'docx':
        from modules.documents import docx_text
        sections = ((_section_label(unit), rows) for unit, blocks in _docx_units(doc, pages)
                    for rows in docx_text.page_tables(blocks, markdown=table_format == 'markdown'))
    else:
        sections = ((_section_label(section.unit), rows) for section in _source_texts(doc, pages)
                    for rows in markdown_tables(section.text))
    made, locations = [], []
    for location, rows in sections:
        locations.append(location)
        made.append(_format_table(rows, table_format, literal=literal))
    return {'tables': made, 'locations': locations, 'format': doc.format}


def _format_table(rows, table_format, *, literal=False):
    if table_format == 'csv':
        buffer = io.StringIO()
        csv.writer(buffer, lineterminator='\r\n' if literal else '\n').writerows(rows)
        return buffer.getvalue()
    if literal:
        md_escape = libs()[0].md_escape
        def cell_text(value):
            text = value.replace('\r\n', '\n').replace('\r', '\n')
            return md_escape(escape(text, quote=False)).replace('\n', '<br>')

        rows = [[cell_text(value) for value in row] for row in rows]
    lines = ['| ' + ' | '.join(rows[0]) + ' |', '|' + ' --- |' * len(rows[0])]
    lines += ['| ' + ' | '.join(row) + ' |' for row in rows[1:]]
    return '\n'.join(lines)


def images(data, *, limit, pages='', password=None):
    """Картинки в исходном виде, до `limit`. Диапазон задаётся страницами PDF с единицы."""
    if limit < 1:
        return []
    microread = libs()[0]
    doc = _open_content(data, 'markdown', 'ignore', True, password)
    if pages and doc.format != 'pdf':
        raise Refusal('image_pages_pdf')
    numbers = [index + 1 for index in page_indexes(pages, doc.source_unit_count())] if pages else None
    doc.limits = replace(doc.limits, source_numbers=numbers, pdf_media=True)
    found = []
    with closing(doc.iter_blocks()) as blocks:
        for block in blocks:
            if isinstance(block, microread.ImageBlock):
                found.append((bytes(block.data), block.format_hint))
                if len(found) == limit:
                    break
    return found


def info(data, password=None, *, brief=False):
    """Сведения о документе: формат, страниц (листов, слайдов), зашифрован ли, есть ли картинки, есть ли таблицы."""
    microread = libs()[0]
    try:
        doc = microread.open(data, password=password)
    except Exception as error:
        if error_kind(error) == 'unsupported' and password is None and _looks_encrypted(data):
            return {'format': _sniff(data), 'pages': None, 'encrypted': True, 'has_media': None, 'has_tables': None}
        raise
    encrypted = bool(doc.encrypted or _pdf_encrypted(data))
    if brief:
        if encrypted and password is None:
            try:
                count = doc.source_unit_count()
            except Exception as error:
                if error_kind(error) != 'unsupported':
                    raise
                count = None
        else:
            count = doc.source_unit_count() if doc.format != 'docx' else page_count(doc.bytes)
        return {'format': doc.format, 'pages': count, 'encrypted': encrypted, 'has_media': doc.info.has_media,
                'has_tables': None}
    view = open_viz(doc.bytes if doc.format != 'pdf' else data, password=password if doc.format == 'pdf' else None)
    if doc.format in ('xlsx', 'pptx'):
        table_doc = _open_content(data, 'markdown', 'ignore', True, password)
        table_doc.limits = replace(table_doc.limits, source_tables=True)
        with closing(table_doc.iter_blocks()) as blocks:
            has_tables = any(isinstance(block, microread.SourceTable) for block in blocks)
    else:
        has_tables = bool(markdown_tables(doc.markdown()))
    return {'format': doc.format, 'pages': len(view.pages), 'encrypted': encrypted,
            'has_media': bool(doc.images), 'has_tables': has_tables}


def _looks_encrypted(data):
    return data[:8] == b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1' or (data[:5] == b'%PDF-' and _pdf_encrypted(data))


def _pdf_encrypted(data):
    return data[:5] == b'%PDF-' and b'/Encrypt' in data[-65536:]


def _sniff(data):
    return 'pdf' if data[:5] == b'%PDF-' else 'office'


# --- поиск ---

def search(text, query, *, whole_word=False, match_case=False, fold_yo=True, snippet=160, limit=50):
    """Совпадения подстроки в тексте: `[(позиция, фрагмент)]`; `е` и `ё` — одна буква, если `fold_yo`."""
    def norm(value):
        if fold_yo:
            value = value.replace('ё', 'е').replace('Ё', 'Е')
        return value if match_case else value.casefold()
    hay, needle = norm(text), norm(query)
    if len(hay) != len(text):
        hay = ''.join(norm(char) if len(norm(char)) == 1 else char for char in text)
    found, start = [], 0
    while needle and len(found) < limit:
        at = hay.find(needle, start)
        if at < 0:
            break
        start = at + 1
        if whole_word:
            before = hay[at - 1] if at > 0 else ' '
            after = hay[at + len(needle)] if at + len(needle) < len(hay) else ' '
            if before.isalnum() or before == '_' or after.isalnum() or after == '_':
                continue
        half = max(0, (snippet - len(query)) // 2)
        found.append((at, text[max(0, at - half):at + len(query) + half].replace('\n', ' ')))
    return found


def search_document(data, query, *, pages='', snippet=160, limit=50, show_uncertain=True, pptx_show_uncertain=None):
    doc = _open_content(data, 'markdown', 'ignore', show_uncertain, None, pptx_show_uncertain)
    if doc.format == 'docx':
        from modules.documents import docx_text
        units = ((unit, docx_text.page_text(blocks, markdown=False)) for unit, blocks in _docx_units(doc, pages))
    else:
        units = ((section.unit, section.text) for section in _source_texts(doc, pages))
    matches = []
    for unit, text in units:
        remaining = limit - len(matches)
        if remaining <= 0:
            break
        label = _section_label(unit)
        matches.extend((label, fragment) for _, fragment in search(text, query, snippet=snippet, limit=remaining))
    return matches


# --- создание ---

def made(content, *, to, markup='markdown', profile=None, images=None, objects=None):
    """Разметка → документ с байтами и предупреждениями. Писатель определяется выходным форматом."""
    _read, microooxml, _docx, micropdf, _viz = libs()
    if to in ('pptx', 'xlsx') and markup != 'html':
        raise Refusal('markdown_office', format=to)
    source = {'html': content} if markup == 'html' else {'markdown': content}
    library = micropdf if to == 'pdf' else microooxml
    return library.create(to, profile=profile, images=images, objects=objects, require_complete=True, **source)


def create(content, **options):
    """То же, только байты."""
    return made(content, **options).bytes


def chart_object(spec):
    """Диаграмма Office из описания `{type, series: [[имя, значения | [[категория, значение]]]], title, legend,
    stacked}`."""
    microooxml = libs()[1]
    chart = microooxml.Chart(spec.get('type') or 'bar', title=spec.get('title') or None)
    for name, values in spec['series']:
        points = [tuple(pair) for pair in values] if values and isinstance(values[0], (list, tuple)) \
            else [(str(i + 1), v) for i, v in enumerate(values)]
        chart.add_series(str(name), points)
    if spec.get('legend'):
        chart.set_legend(spec['legend'])
    if spec.get('stacked'):
        chart.set_stacked(True)
    return chart


def office_with_chart(spec, to):
    chart = chart_object(spec)
    caption = spec.get('caption') or ''
    if to == 'pptx':
        html = f'<presentation><slide>{_h1(caption)}<chart ref="c"/></slide></presentation>'
    elif to == 'xlsx':
        html = f'<workbook><sheet name="Chart">{_p(caption)}<chart ref="c"/></sheet></workbook>'
    else:
        html = f'{_p(caption)}<chart ref="c"/>'
    return made(html, to=to, markup='html', objects={'c': chart})


def office_with_shape(spec, to):
    style = spec.get('style') or ''
    attrs = f'geom="{_attr(spec["shape"])}" style="left:2cm;top:2cm;width:6cm;height:3cm;{_attr(style)}"'
    shape = f'<shape {attrs}>{_text(spec.get("text") or "")}</shape>'
    html = f'<presentation><slide>{shape}</slide></presentation>' if to == 'pptx' else shape
    return made(html, to=to, markup='html')


def _attr(value):
    return str(value).replace('&', '&amp;').replace('"', '&quot;').replace('<', '&lt;')


def _text(value):
    return str(value).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def _h1(value):
    return f'<h1>{_text(value)}</h1>' if value else ''


def _p(value):
    return f'<p>{_text(value)}</p>' if value else ''


# --- правка ---

def edit(data, steps, password=None, *, images=None):
    """Правка пакета по шагам с предупреждениями о записи."""
    doc = open_viz(data, password=password)
    if 'edit' not in doc.capabilities:
        raise Refusal('edit_format', format=doc.format)
    commands, done = doc.edit, []
    for step in steps:
        op = step['op']
        if op == 'replace_text':
            count = commands.replace_text(step['old'], step['new'], count=int(step.get('count', 0)))
            if not count:
                raise Refusal('edit_not_found', text=step['old'])
            done.append(count)
        elif op == 'set_cell':
            commands.set_cell(step['sheet'] or _first_sheet(data, password), step['cell'], step['value'])
            done.append(step['cell'])
        elif op == 'append_slide':
            done.append(commands.append_slide(step['layout'], step['content'], images=images))
        elif op == 'append_sheet':
            from modules.documents import formulas
            done.append(commands.append_sheet(step['name'], step['content'], images=images,
                                               formula_check=lambda f: formulas.cell_value(f, step['formulas'])))
        elif op == 'append_row':
            commands.append_row(step['sheet'] or _first_sheet(data, password), list(step['values']))
            done.append(len(step['values']))
        elif op == 'delete_row':
            commands.delete_row(step['sheet'] or _first_sheet(data, password), int(step['row']))
            done.append(step['row'])
        elif op == 'insert_paragraph':
            commands.insert_paragraph(int(step['index']), step['text'], style=step.get('style'))
            done.append(step['index'])
        elif op == 'delete_paragraph':
            commands.delete_paragraph(int(step['index']))
            done.append(step['index'])
        elif op == 'move_paragraph':
            commands.move_paragraph(int(step['from']), int(step['to']))
            done.append(step['to'])
        elif op == 'insert_markup':
            done.append(commands.insert_markup(**{step['markup']: step['content']}, images=images,
                                                after_heading=step.get('heading'), after_paragraph=step.get('paragraph')))
        elif op == 'set_header_footer':
            commands.set_header_footer(step['section'], step['kind'], step['variant'],
                                       **{step['markup']: step['content']}, images=images)
            done.append(step['section'])
        elif op == 'format_page_number':
            commands.format_page_number(step['section'], step['kind'], step['variant'], step['content'])
            done.append(step['section'])
        elif op == 'format_paragraph_border':
            commands.format_paragraph_border(step['paragraph'], step['content'])
            done.append(step['paragraph'])
        elif op == 'delete_slide':
            commands.delete_slide(int(step['index']))
            done.append(step['index'])
        elif op == 'move_slide':
            commands.move_slide(int(step['from']), int(step['to']))
            done.append(step['to'])
        else:
            raise Refusal('edit_op', op=op)
    return doc.save(), doc.format, done, doc.warnings


def _first_sheet(data, password=None):
    """Первый лист книги с данными — для адреса ячейки без имени листа («B2»): заголовок листа в чтении microread
    («### <лист> · A1:B9»). Не нашли — отказ: адрес с листом («Лист1!B2»)."""
    microread = libs()[0]
    for line in microread.open(data, password=password).markdown().splitlines():
        if line.startswith('### ') and ' · ' in line:
            return line[4:].rsplit(' · ', 1)[0].strip()
    raise Refusal('edit_sheet')


# --- рисование страниц ---

def view_info(data):
    """Число отображаемых страниц и связь с источником для слайдов и листов."""
    try:
        view = open_viz(data)
        count = len(view.pages)
    except Exception as error:
        if error_kind(error) == 'unsupported' and _looks_encrypted(data):
            return {'format': _sniff(data), 'pages': None, 'source_units': []}
        raise
    sources = []
    if view.format in ('pptx', 'xlsx'):
        sources = [{'number': number, 'name': name} for number, name in libs()[4].office_view_sources(view)]
    return {'format': view.format, 'pages': count, 'source_units': sources}


def page_count(data, password=None):
    try:
        return len(open_viz(data, password=password).pages)
    except Exception as error:
        if password is None and error_kind(error) == 'unsupported' and _looks_encrypted(data):
            return None
        raise


def source_count(data, password=None):
    """Число единиц для чтения. Для DOCX число страниц задаёт раскладка."""
    try:
        count = libs()[0].open(data, password=password).source_unit_count()
    except Exception as error:
        if password is None and error_kind(error) == 'unsupported' and _looks_encrypted(data):
            return None
        raise
    return page_count(data, password) if count is None else count


def sheet_number(data, name):
    return libs()[0].open(data).sheet_number(name)


def layout_facts(data, number):
    """Факты одной страницы вида и её адрес в исходном документе."""
    document = open_viz(data)
    index, = page_indexes(str(number), len(document.pages))
    viz = libs()[4]
    facts = viz.page_layout_facts(document, index)
    source, name = number, ''
    if document.format in ('pptx', 'xlsx'):
        source, name = viz.office_view_sources(document)[index]
    return dict(facts, format=document.format, source=source, name=name)


def render(data, *, pages='', dpi=150, out='png', glyphs='text', background=None, limit=0, password=None):
    """Страницы → `[(байты, подсказка, номер с единицы)]` и число страниц. Растр — png или bmp, вектор — svg
    (буквы текстом или кривыми). Фон — подложка под прозрачную страницу pdf."""
    doc = open_viz(data, password=password)
    count = len(doc.pages)
    picked = page_indexes(pages, count)
    if limit and len(picked) > limit:
        raise Refusal('too_many_pages', count=len(picked), limit=limit)
    made = []
    for index in picked:
        page = doc.pages[index]
        if out == 'svg':
            made.append((page.svg(glyphs=glyphs).encode('utf-8'), 'image/svg+xml', index + 1))
            continue
        raster = page.render(dpi=dpi)
        if out == 'bmp' and background is None:
            made.append((raster.bmp(), 'image/bmp', index + 1))
            continue
        frame = _frame(raster, background)
        made.append((_encode(frame, out), 'image/bmp' if out == 'bmp' else 'image/png', index + 1))
    return made, count


NAMED_COLORS = {'white': (255, 255, 255, 255), 'black': (0, 0, 0, 255), 'transparent': (0, 0, 0, 0)}


def color(text):
    """Цвет фона → `(r, g, b, a)`: `white`, `black`, `transparent` или `#rrggbb[aa]`."""
    value = str(text).strip().casefold()
    if value in NAMED_COLORS:
        return NAMED_COLORS[value]
    digits = value[1:] if value.startswith('#') else ''
    if len(digits) in (6, 8) and all(char in '0123456789abcdef' for char in digits):
        parts = tuple(int(digits[i:i + 2], 16) for i in range(0, len(digits), 2))
        return parts if len(parts) == 4 else parts + (255,)
    raise Refusal('bad_color', value=text)


def _frame(raster, background=None):
    """Растр страницы → кадр microimg; с фоном — страница поверх заливки (у pdf своего фона нет)."""
    from modules.documents.lib import microimg
    frame = microimg.make_frame(raster.width, raster.height, 'bgra8', bytes(raster.bgra))
    if background is None:
        return frame
    canvas = microimg.Canvas(raster.width, raster.height, 'bgra8')
    graphics = canvas.graphics()
    graphics.fill(color(background))
    graphics.alpha_blit(microimg.Canvas.from_frame(frame), 0, 0)
    return canvas.to_frame()


def _encode(frame, out):
    from modules.documents.lib import microimg
    if out == 'bmp':
        return microimg.encode_bmp(frame)
    return microimg.encode_png(frame)


def overview(data, *, pages='', thumb_width=160, columns=0, limit=0, password=None):
    """Обзорный лист: мелкие страницы, сшитые коллажем с подписями номеров (сшивает своя копия microimg)."""
    from modules.documents.lib import microimg
    doc = open_viz(data, password=password)
    count = len(doc.pages)
    picked = page_indexes(pages, count)
    if limit and len(picked) > limit:
        raise Refusal('too_many_pages', count=len(picked), limit=limit)
    frames, captions = [], []
    for index in picked:
        page = doc.pages[index]
        width_pt = page.size[0] or 1
        raster = page.render(dpi=max(8, thumb_width * PIXELS_PER_INCH / width_pt))
        frames.append(_frame(raster, 'white'))
        captions.append(str(index + 1))
    cols = columns or min(len(frames), 6) or 1
    rows = -(-len(frames) // cols)
    names = {id(frame): caption for frame, caption in zip(frames, captions)}
    sheet = microimg.collage(frames, cols=cols, rows=rows, gap=6, background=(255, 255, 255, 255),
                             caption=lambda image: names.get(id(image), ''), caption_pos='bottom-left')
    return microimg.encode_png(sheet), len(picked), count


# --- графики, формулы, коды ---

def svg_to_png(svg, width=0):
    """svg → png своей копией microimg (растр того, что нарисовали графики, формулы и коды)."""
    from modules.documents.lib import microimg
    canvas = microimg.render_svg(svg, fit_max=max(2048, width or 0))
    frame = canvas.to_frame()
    if width and frame.meta.width and frame.meta.width != width:
        height = max(1, round(frame.meta.height * width / frame.meta.width))
        frame = microimg.resize(frame, width, height, method='area' if width < frame.meta.width else 'bilinear')
    return microimg.encode_png(frame)


def formula(tex, *, size=24):
    """TeX → svg и замечания разбора (формула с огрехом рисуется, как это делает TeX, замечания — отдельно)."""
    from modules.documents.lib import microplotlib
    notes = []
    svg = microplotlib.math_to_svg(tex, size=size, notes=notes)
    return svg, notes


PLOT_2D = ('plot', 'scatter', 'bar', 'barh', 'hist', 'pie', 'box', 'violin', 'step', 'errorbar', 'fill_between',
           'stackplot', 'imshow', 'heatmap', 'contour', 'contourf', 'hexbin', 'quiver')
PLOT_3D = ('surface', 'wireframe', 'scatter3d', 'bar3d', 'plot3d')
PLOT_STAT = ('line', 'bar', 'hist', 'kde', 'scatter')
#: Темы графиков `microplotlib` (`Session(theme=…)`: имена точные, нижним регистром).
THEMES = ('clean', 'default', 'ggplot', 'fivethirtyeight')
#: Имена автофигур Office (ECMA-376 `prstGeom`), у которых есть геометрия в `microviz` (`shape_names()`): только их
#: тул пишет в атрибут `prst` разметки — имя вне перечня было бы вставкой в XML документа. Перечень — данные, а не
#: импорт: библиотеки работают в воркерах, процесс системы их не грузит; совпадение с `shape_names()` держит тест.
SHAPES = (
          'accentBorderCallout1', 'accentBorderCallout2', 'accentBorderCallout3', 'accentCallout1', 'accentCallout2',
          'accentCallout3', 'actionButtonBackPrevious', 'actionButtonBeginning', 'actionButtonBlank',
          'actionButtonDocument', 'actionButtonEnd', 'actionButtonForwardNext', 'actionButtonHelp',
          'actionButtonHome', 'actionButtonInformation', 'actionButtonMovie', 'actionButtonReturn',
          'actionButtonSound', 'arc', 'bentArrow', 'bentConnector2', 'bentConnector3', 'bentConnector4',
          'bentConnector5', 'bentUpArrow', 'bevel', 'blockArc', 'borderCallout1', 'borderCallout2', 'borderCallout3',
          'bracePair', 'bracketPair', 'callout1', 'callout2', 'callout3', 'can', 'chartPlus', 'chartStar', 'chartX',
          'chevron', 'chord', 'circularArrow', 'cloud', 'cloudCallout', 'corner', 'cornerTabs', 'cube',
          'curvedConnector2', 'curvedConnector3', 'curvedConnector4', 'curvedConnector5', 'curvedDownArrow',
          'curvedLeftArrow', 'curvedRightArrow', 'curvedUpArrow', 'decagon', 'diagStripe', 'diamond', 'dodecagon',
          'donut', 'doubleWave', 'downArrow', 'downArrowCallout', 'ellipse', 'ellipseRibbon', 'ellipseRibbon2',
          'flowChartAlternateProcess', 'flowChartCollate', 'flowChartConnector', 'flowChartDecision',
          'flowChartDelay', 'flowChartDisplay', 'flowChartDocument', 'flowChartExtract', 'flowChartInputOutput',
          'flowChartInternalStorage', 'flowChartMagneticDisk', 'flowChartMagneticDrum', 'flowChartMagneticTape',
          'flowChartManualInput', 'flowChartManualOperation', 'flowChartMerge', 'flowChartMultidocument',
          'flowChartOfflineStorage', 'flowChartOffpageConnector', 'flowChartOnlineStorage', 'flowChartOr',
          'flowChartPredefinedProcess', 'flowChartPreparation', 'flowChartProcess', 'flowChartPunchedCard',
          'flowChartPunchedTape', 'flowChartSort', 'flowChartSummingJunction', 'flowChartTerminator', 'foldedCorner',
          'frame', 'funnel', 'gear6', 'gear9', 'halfFrame', 'heart', 'heptagon', 'hexagon', 'homePlate',
          'horizontalScroll', 'irregularSeal1', 'irregularSeal2', 'leftArrow', 'leftArrowCallout', 'leftBrace',
          'leftBracket', 'leftCircularArrow', 'leftRightArrow', 'leftRightArrowCallout', 'leftRightCircularArrow',
          'leftRightRibbon', 'leftRightUpArrow', 'leftUpArrow', 'lightningBolt', 'line', 'lineInv', 'mathDivide',
          'mathEqual', 'mathMinus', 'mathMultiply', 'mathNotEqual', 'mathPlus', 'moon', 'noSmoking',
          'nonIsoscelesTrapezoid', 'notchedRightArrow', 'octagon', 'parallelogram', 'pentagon', 'pie', 'pieWedge',
          'plaque', 'plaqueTabs', 'plus', 'quadArrow', 'quadArrowCallout', 'rect', 'ribbon', 'ribbon2', 'rightArrow',
          'rightArrowCallout', 'rightBrace', 'rightBracket', 'round1Rect', 'round2DiagRect', 'round2SameRect',
          'roundRect', 'rtTriangle', 'smileyFace', 'snip1Rect', 'snip2DiagRect', 'snip2SameRect', 'snipRoundRect',
          'squareTabs', 'star10', 'star12', 'star16', 'star24', 'star32', 'star4', 'star5', 'star6', 'star7', 'star8',
          'straightConnector1', 'stripedRightArrow', 'sun', 'swooshArrow', 'teardrop', 'trapezoid', 'triangle',
          'upArrowCallout', 'upDownArrow', 'upDownArrowCallout', 'uturnArrow', 'verticalScroll', 'wave',
          'wedgeEllipseCallout', 'wedgeRectCallout', 'wedgeRoundRectCallout')


def _series(data):
    """Данные графика: `{x, y, …}` — один ряд; `{series: [{name, x, y, …}]}` — несколько; `[числа]` — один ряд y."""
    if isinstance(data, list):
        return [{'y': data}]
    if 'series' in data:
        return list(data['series'])
    return [data]


def plot(spec):
    """График (2D, 3D, статистика) → svg и предупреждения фигуры."""
    from modules.documents.lib import microplotlib
    kind, chart = spec['kind'], spec['type']
    with microplotlib.Session(theme=spec.get('theme') or 'clean') as plt:
        if kind == 'stat':
            _stat(plt, chart, spec)
        else:
            projection = {'polar': 'polar', 'spherical': '3d', 'cartesian': '3d'}.get(spec.get('projection') or '')
            if kind == '3d':
                projection = '3d'
            figure = plt.figure()
            axes = figure.add_subplot(111, projection=projection) if projection else plt.gca()
            if spec.get('projection') == 'log':
                axes.set_yscale('log')
            for series in _series(spec['data']):
                _draw(axes, kind, chart, series, spherical=spec.get('projection') == 'spherical')
            _labels(axes, spec)
        svg = plt.savefig('chart.svg')
        warnings = list(plt.gcf().warnings)
    return svg, warnings


def _labels(axes, spec):
    if spec.get('title'):
        axes.set_title(spec['title'])
    if spec.get('xlabel'):
        axes.set_xlabel(spec['xlabel'])
    if spec.get('ylabel'):
        axes.set_ylabel(spec['ylabel'])
    if spec.get('legend'):
        axes.legend()


def _draw(axes, kind, chart, s, spherical=False):
    label = {'label': s['name']} if s.get('name') else {}
    x, y = s.get('x'), s.get('y')
    if x is None and y is not None and chart not in ('hist', 'pie', 'box', 'violin', 'imshow', 'heatmap'):
        x = list(range(len(y)))
    if kind == '3d':
        z = s.get('z')
        if chart in ('surface', 'wireframe') and spherical:
            axes.plot_surface_spherical(s['r'], s['theta'], s['phi'], wireframe=chart == 'wireframe')
        elif chart == 'surface':
            axes.plot_surface(z)
        elif chart == 'wireframe':
            axes.plot_wireframe(z)
        elif chart == 'scatter3d':
            axes.scatter3D(x, y, z, **label)
        elif chart == 'bar3d':
            axes.bar3d(x, y, [0] * len(z), dz=z)
        else:
            axes.plot3D(x, y, z, **label)
        return
    if chart in ('plot', 'step', 'scatter'):
        getattr(axes, chart)(x, y, **label)
    elif chart in ('bar', 'barh'):
        getattr(axes, chart)([str(item) for item in x], y, **label)
    elif chart == 'hist':
        axes.hist(y if y is not None else s['values'], **label)
    elif chart == 'pie':
        axes.pie(y if y is not None else s['values'], labels=s.get('labels') or x)
    elif chart == 'box':
        axes.boxplot(s.get('values') or [y])
    elif chart == 'violin':
        axes.violinplot(s.get('values') or [y])
    elif chart == 'errorbar':
        axes.errorbar(x, y, yerr=s.get('yerr'), **label)
    elif chart == 'fill_between':
        axes.fill_between(x, s.get('y1', y), s.get('y2', 0), **label)
    elif chart == 'stackplot':
        axes.stackplot(x, *s['ys'])
    elif chart in ('imshow', 'heatmap'):
        getattr(axes, chart)(s['z'] if 'z' in s else y)
    elif chart in ('contour', 'contourf'):
        getattr(axes, chart)(x, y, s['z'])
    elif chart == 'hexbin':
        axes.hexbin(x, y)
    elif chart == 'quiver':
        axes.quiver(x, y, s['u'], s['v'])


def _stat(plt, chart, spec):
    columns = {name: values for name, values in spec['data']['columns']}
    function = {'line': 'lineplot', 'bar': 'barplot', 'hist': 'histplot', 'kde': 'kdeplot',
                'scatter': 'scatterplot'}[chart]
    extra = {}
    if spec.get('ci') not in (None, ''):
        extra['errorbar'] = ('ci', float(spec['ci']))
    arguments = {key: spec[key] for key in ('x', 'y', 'hue') if spec.get(key)}
    getattr(plt.sns, function)(data=columns, **arguments, **extra)
    _labels(plt.gca(), spec)


def code(spec):
    """QR или штрихкод → svg."""
    from modules.documents.lib import microbarcode
    symbology = (spec.get('symbology') or 'qr').casefold()
    try:
        if symbology in ('qr', 'qrcode'):
            options = {'ecc': spec.get('ecc') or 'M'}
            for key in ('version', 'shape', 'eye_shape', 'gradient', 'frame'):
                if spec.get(key) not in (None, ''):
                    options[key] = spec[key]
            if spec.get('logo') not in (None, ''):
                options['logo'] = float(spec['logo'])
            return microbarcode.qr(spec['data'], **options)
        builder = {'code128': microbarcode.code128, 'code-128': microbarcode.code128, 'ean13': microbarcode.ean13,
                   'ean-13': microbarcode.ean13, 'ean': microbarcode.ean13, 'ean8': microbarcode.ean8,
                   'ean-8': microbarcode.ean8, 'upca': microbarcode.upca, 'upc-a': microbarcode.upca,
                   'upc': microbarcode.upca}.get(symbology)
        if builder is None:
            raise Refusal('symbology', value=symbology)
        return builder(spec['data'])
    except microbarcode.VegetativeError as error:
        # Коды рисуются в процессе системы (эффектор `in_process_only`): исключение библиотеки «слишком тяжело»
        # (`Exhausted`, `Overload`) дошло бы до тула как есть, мимо разбора ошибок пула, — здесь оно становится
        # отказом модуля, который тул отдаёт текстом.
        raise Refusal('too_heavy') from error


def merge_pdf(parts):
    """Склейка pdf по порядку: `parts` — `[(байты, страницы «2-4,7» | '' — все)]` → байты pdf."""
    micropdf = libs()[3]
    return micropdf.merge_pdf([(data, pages or None) for data, pages in parts])


def split_pdf(data, ranges):
    """Разбивка pdf: `ranges` — `['1-3', '4-z']`; пусто — по странице на файл → `[байты pdf]`."""
    micropdf = libs()[3]
    return micropdf.split_pdf(data, list(ranges) if ranges else None)


def office_to_pdf(data):
    """docx, pptx, xlsx → PDF со встроенными шрифтами и предупреждения раскладки."""
    microviz = libs()[4]
    document = microviz.open(data)
    view = microviz.REGISTRY.need('view', document.format)
    rendered = view.pdf(document, glyphs='text')
    return rendered, document.warnings


def read_qr(data, *, region=None, max_pixels=1_000_000, max_version=20, every=False):
    """QR на фотографии: `[{text, version, ecc, box}]` — пусто, если кода нет; `box` — `(x, y, w, h)` в пикселях
    исходного кадра. `region` — доли `x,y,w,h`; кадр больше `max_pixels` уменьшается интегрированием (наивный ресайз
    даёт муар на решётке модулей). `every` — все коды кадра (в несколько раз дольше, чем первый найденный)."""
    from modules.documents.lib import microimg, microqrdetect
    frame = microimg.decode(data, auto_orient=True).frames[0]
    width, height = frame.meta.width, frame.meta.height
    left = top = 0
    if region:
        fx, fy, fw, fh = region
        left, top = int(fx * width), int(fy * height)
        crop_w, crop_h = max(1, int(fw * width)), max(1, int(fh * height))
        frame = microimg.crop(frame, (left, top, crop_w, crop_h))
        width, height = crop_w, crop_h
    scale = 1.0
    if width * height > max_pixels > 0:
        scale = (max_pixels / (width * height)) ** 0.5
        width, height = max(1, int(width * scale)), max(1, int(height * scale))
        frame = microimg.resize(frame, width, height, method='area')
    if frame.meta.pixel_format != 'bgra8':
        frame = microimg.convert(frame, 'bgra8')
    pixels = bytes(frame.data)
    if every:
        found = microqrdetect.read_all(pixels, width, height, 'bgra8', max_version=max_version)
    else:
        one = microqrdetect.read(pixels, width, height, 'bgra8', max_version=max_version)
        found = [one] if one else []
    return [{'text': item.text, 'version': item.version, 'ecc': item.ecc,
             'box': _original_box(item.box, scale, left, top)} for item in found]


def _original_box(box, scale, left, top):
    """Прямоугольник кода в пикселях уменьшенного и вырезанного кадра → в пикселях исходного."""
    if box is None:
        return None
    x, y, w, h = box
    return (left + round(x / scale), top + round(y / scale), round(w / scale), round(h / scale))
