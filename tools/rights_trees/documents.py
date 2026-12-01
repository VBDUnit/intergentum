# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Деревья прав тулов модуля документов: секция `tools:` для блока `tool-grants` навыков `documents-*` (пишет их
генератор навыков `tools/rights_trees/skills.py`; ролей модуль не держит) — настоящие ограничения каждого аргумента (решение владельца 02.11: «безобидных аргументов не бывает»; навык `roles`
§4а, `tool-rights`). Оснастка разработки, не код системы.

Запуск из корня репозитория: `python tools/rights_trees/documents.py` — напечатать блок `tools:`.

Закрытые перечни берутся из кода модуля (`modules.documents.tools.*`, `engine`) и его библиотеки кодов — одна правда:
право перечисляет ровно то, что принимает тело. Деревья печатаются строгим YAML ядра; каждое дерево сверяется обратным
разбором (`kernel.lib.strict_yaml`), чтобы печать не исказила значение.

Потолки модуля (физика задачи; тела этих пределов не держат — их держит право):
| что | потолок | довод |
|---|---|---|
| документ-вложение | 128 МиБ | разбор ограничен 239 с, живая память библиотеки рисования — 512 МиБ |
| pdf на склейку | 64 МиБ × 16 | 16 входов по 64 МиБ — до 1 ГиБ в памяти воркера |
| картинка в документ (`objects`) | 32 МиБ × 16 | суммарный размер проверяется по `[create].max_attachment_bytes`; изображения передаются чанками |
| снимок для QR | 32 МиБ | фото смартфона — единицы МиБ; кадр декодируется целиком |
| текст документа (`content`, текстовый источник) | 250 000 символов / 1 000 000 байт | до 4 байт UTF-8 на символ |
| правка (`edit_document.content`) | 19 920 символов | адресный фрагмент документа; формулу проверяет тело в режиме `formulas` |
| ряды Office (`series`) | 65 536 символов | диаграмма, которую правят руками, — сотни точек |
| данные графика | 262 144 символа | десятки тысяч точек; вход генератора ≤ 1 МиБ |
| формула TeX | 4 096 символов | большая матрица укладывается |
| вопрос сжатию (`context`), надпись фигуры | 1 992 символа | вопрос, а не материал |
| заголовок, подпись оси, поиск, стиль, страницы | 205 символов | одна строка |
| имя столбца | 128 символов | имя, а не данные |
| номер страницы | 1..99 999 | больше страниц у документа не бывает на практике; вне документа — отказ тела текстом |
| dpi страницы / нескольких / формулы | 36..600 / 36..300 / 36..600 | ниже 36 текст не читается; A4 при 600 — ≈35 Мпикс (печать), до 20 кадров — 300 |
| фрагмент поиска / совпадений | 0..1000 / 1..100 | абзац контекста; 100 × 2000 символов ≈ потолок ответа |
| картинок из документа | 1..100 | ответ сворачивается после 10 картинок |
| колонки / ширина превью | 0..10 / 32..320 | шире 10 — нечитаемо; 200 превью по 320 px ≈ 29 Мпикс листа |
| частей разбивки pdf / элементов страниц | 40 / 40 | частей — умолчание `[pdf].split_max_parts` (тело держит его и без `pages`); повторами `1-z,1-z,…` документ не размножить больше 40 раз |
| QR: версия, пиксели снимка | 1..40, 10 000..16 000 000 | стандарт QR; 16 Мпикс — кадр смартфона |
| QR: окно логотипа | 0.01..0.39 | больше библиотека не примет ни на одном уровне коррекции (замер) |
| штрихкод | 80 символов ASCII | длиннее сканер с этикетки не прочтёт; code128 знает только ASCII |
| доверительный интервал | 1..100 % | 0 — вырожденный; доля 0.95 вместо 95 — ошибка модели |

Режимы, которые код модуля умеет, а стоковая роль не включает (решение владельца 03.11):
- `read_document.hidden=extract` (вытащить скрытый текст документа) — в перечне права его нет; для него заводится
  отдельная роль осознанно.
- Формулы Excel (`formulas`) — обычный флаг: опасное режет тело белым списком функций (`modules/documents/formulas.py`),
  не чёрный список в праве.
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

KIB, MIB = 1024, 1024 * 1024
DOC_BYTES = 128 * MIB
MERGE_PDF_BYTES = 64 * MIB
MERGE_INPUTS = 16
OBJECTS = 16
QR_IMAGE_BYTES = 32 * MIB
SOURCE_CHARS = 250000
EDIT_CHARS = 19920
SERIES_CHARS = 65536
PLOT_CHARS = 262144
FORMULA_CHARS = 4096
NOTE_CHARS = 1992
LINE_CHARS = 205
COLUMN_CHARS = 128
PAGE_MAX = 99999
PAGE_ITEMS = 40
BARCODE_CHARS = 80
#: Письмо родителю и итог — потолки конвенции ролей (те же, что у ролей модуля roles).
MESSAGE_CHARS = 19920
ANSWER_CHARS = 92050

#: Пробельные символы, которые режет `str.strip()` тела (все `isspace()` юникода).
SPACES = ''.join(chr(code) for code in range(0x3001) if chr(code).isspace())
#: Управляющие символы (имя листа Excel их не знает).
CONTROL = ''.join(chr(code) for code in range(32)) + '\x7f'
#: Сигнатуры растровых картинок (`chunk.has_magic`: байты шестнадцатеричной строкой).
MAGIC = {'png': '89 50 4e 47 0d 0a 1a 0a', 'jpeg': 'ff d8 ff', 'gif': '47 49 46 38', 'bmp': '42 4d',
         'tiff_le': '49 49 2a 00', 'tiff_be': '4d 4d 00 2a', 'riff': '52 49 46 46'}
#: Режимы скрытого текста, которых в стоковой роли нет: `extract` вытаскивает текст, написанный не для человека
#: (решение владельца 03.11 — режим остаётся в коде для отдельной роли).
HIDDEN_DENIED = ('extract',)
#: Свойства CSS, которые автофигура читает (оформление; размер и место фигуры тул задаёт сам — их нет).
SHAPE_STYLE = ('background', 'background-color', 'border', 'border-radius', 'box-shadow', 'opacity', 'color',
               'font-size', 'font-weight', 'font-style', 'text-align')


def module_lists():
    """Закрытые перечни из кода модуля — тот же импорт, что у процесса системы (в стенде — его копия модуля)."""
    import importlib
    create = importlib.import_module('modules.documents.tools.create')
    draw = importlib.import_module('modules.documents.tools.draw')
    read = importlib.import_module('modules.documents.tools.read')
    render = importlib.import_module('modules.documents.tools.render')
    engine = importlib.import_module('modules.documents.engine')
    schema = importlib.import_module('modules.documents.schema')
    source_text = importlib.import_module('modules.documents.source_text')
    codes = importlib.import_module('modules.documents.lib.microbarcode')
    return {
        'read_formats': read.READ_FORMATS,
        'hidden': tuple(mode for mode in read.HIDDEN_MODES if mode not in HIDDEN_DENIED),
        'table_formats': read.TABLE_FORMATS, 'split_parts': schema.PdfSettings().split_max_parts,
        'targets': create.TARGETS, 'convert_targets': create.CONVERT_TARGETS, 'gost': create.GOST,
        'gost_targets': create.GOST_TARGETS,
        'chart_types': create.CHART_TYPES, 'chart_formats': create.CHART_FORMATS, 'legends': create.LEGENDS,
        'shape_formats': create.SHAPE_FORMATS, 'source_bytes': source_text.MAX_SOURCE_BYTES,
        'picture_bytes': schema.IMAGE_ATTACHMENT_BYTES,
        'single_outputs': render.SINGLE_OUTPUTS, 'outputs': render.OUTPUTS,
        'glyphs': render.GLYPHS, 'backgrounds': tuple(engine.NAMED_COLORS),
        'plot_2d': engine.PLOT_2D, 'plot_3d': engine.PLOT_3D, 'plot_stat': engine.PLOT_STAT, 'themes': engine.THEMES,
        'shapes': engine.SHAPES, 'plot_formats': draw.FORMAT, 'projections_2d': draw.PROJECTIONS_2D,
        'projections_3d': draw.PROJECTIONS_3D, 'ecc': draw.ECC_LEVELS, 'barcodes': draw.BARCODES,
        'module_shapes': codes.SHAPES, 'eye_shapes': codes.EYE_SHAPES, 'gradients': tuple(sorted(codes.GRADIENTS)),
        'colour_names': tuple(codes._NAMED_COLORS),
    }


# --- узлы ---

def node(name, **params):
    return {'assert': name, **params}


def all_of(*inners):
    return node('bool.all', inners=list(inners))


def any_of(*inners):
    return node('bool.at_least_n', n=1, inners=list(inners))


def not_(inner):
    return node('bool.not', inner=inner)


def length(low, high):
    return node('str.length_in_range', min=low, max=high)


EMPTY = length(0, 0)


def optional(tree):
    """Пусто (умолчание «не задано» в теле) или `tree`."""
    return any_of(EMPTY, tree)


def values(items, case_sensitive=False):
    return node('str.value_in', values=list(items), case_sensitive=case_sensitive)


def parts_at_most(separators, count):
    return not_(node('str.split_at_least_n', separators=list(separators), n=count + 1,
                     inner=node('any.is_provided')))


def parts_at_least(separators, count):
    return node('str.split_at_least_n', separators=list(separators), n=count, inner=node('any.is_provided'))


FLAG = values(('true', 'false'))


def integer(low, high):
    """Целое без знака: длина, только цифры (отсекает `inf`, `1e3`, `+5`, `_`, юникодные цифры), затем смысл."""
    return all_of(length(1, len(str(high)) + 1), node('str.chars_only_from', chars='0123456789'),
                  node('str.as_number', inner=node('num.in_range', min=low, max=high)))


def decimal(low, high, size):
    """Десятичная дробь без знака и экспоненты, конечная (NaN проходит сравнения — `num.is_finite_in_range`)."""
    return all_of(length(1, size), node('str.chars_only_from', chars='0123456789.'), parts_at_most(['.'], 2),
                  node('str.as_number', inner=node('num.is_finite_in_range', min=low, max=high)))


def text(low, high):
    return length(low, high)


def nonblank(low, high):
    """Текст, у которого после обрезки пробелов тела (`strip`) что-то остаётся."""
    return all_of(length(low, high), node('str.norm.trimmed', chars=SPACES, inner=length(1, high)))


def one_line(high):
    return all_of(length(0, high), node('str.contains_none_of_chars', chars='\r\n\x0b\x0c\x85  '))


def hex_colour(*sizes):
    """`#` и шестнадцатеричные цифры; `sizes` — допустимые числа цифр."""
    return all_of(node('str.starts_with', prefix='#'), node('str.chars_only_from', chars='#0123456789abcdefABCDEF'),
                  parts_at_most(['#'], 2), any_of(*(length(size + 1, size + 1) for size in sizes)))


def yaml_data(high):
    """Данные строгим YAML (разбор и форма — дело тела: отказ текстом). Строгий профиль ядра не знает якорей и ссылок,
    поэтому длина текста — и есть объём структуры."""
    return all_of(length(1, high), not_(node('str.chars_only_from', chars=SPACES)))


def attachments(low, high, inner):
    return node('chunk.each_asserts', min=low, max=high, inner=inner)


def binary(high):
    return node('chunk.is_binary_with_size_in_range', min=1, max=high)


def document(high=DOC_BYTES):
    """Ровно один документ (pdf, docx, pptx, xlsx — по сигнатуре байтов), бинарный, до `high` байт."""
    return attachments(1, 1, all_of(binary(high), node('document.is_content')))


def pdf(high=DOC_BYTES, count=1):
    return attachments(1, count, all_of(binary(high), node('document.is_pdf')))


# --- страницы ---

def pages_a():
    """Синтаксис тела `engine.page_indexes`: пусто или `all` — все; части через `,`: `N`, `a-b`, `-b`, `a-`."""
    numbers = all_of(
        length(1, LINE_CHARS), node('str.chars_only_from', chars='0123456789,- '),
        node('str.contains_any_of_chars', chars='0123456789'),
        node('str.split_each', separators=[','], inner=parts_at_most(['-'], 2)),
        node('str.numbers_as_list', kind='int',
             inner=node('list.each', inner=node('num.abs_greater_or_equal', value=1))))
    return any_of(EMPTY, values(('all',)), numbers)


def pages_b(parts):
    """Синтаксис `micropdf.page_ranges` частями через `;` (по части на файл): `N`, `z`, `rN`, `a-b` в любую сторону."""
    number = node('str.norm.trimmed', inner=any_of(
        EMPTY, values(('z',)), node('str.chars_only_from', chars='0123456789'),
        all_of(length(2, 7), node('str.starts_with', prefix='r', case_sensitive=False),
               node('str.chars_only_from', chars='rR0123456789'), parts_at_most(['r', 'R'], 2))))
    item = all_of(parts_at_most(['-'], 2),
                  node('str.norm.trimmed', inner=node('bool.none', inners=[node('str.starts_with', prefix='-'),
                                                                           node('str.ends_with', suffix='-')])))
    return optional(all_of(
        length(1, LINE_CHARS), node('str.chars_only_from', chars='0123456789,;- zrZR'),
        node('str.contains_any_of_chars', chars='0123456789zZ'), parts_at_most([';'], parts),
        parts_at_most([',', ';'], PAGE_ITEMS), node('str.split_each', separators=[',', ';'], inner=item),
        node('str.split_each', separators=[',', ';', '-'], inner=number),
        node('str.numbers_as_list', kind='int',
             inner=node('list.each', inner=node('num.abs_greater_or_equal', value=1)))))


# --- адрес правки ---

def edit_at():
    """Адрес из `modules/documents/tools/create.py::_steps`."""
    def numbered(names, high):
        return all_of(node('str.prefix_until_in', marker=':', values=list(names), case_sensitive=False),
                      parts_at_most([':'], 2),
                      node('str.split_nth_asserts', separators=[':'], n=2, inner=integer(1, high)))

    def field(index, constraint):
        return node('str.split_nth_asserts', separators=[':'], n=index, inner=constraint)

    kinds = values(('header', 'footer'))
    variants = values(('default', 'first', 'even'))
    word = any_of(
        all_of(node('str.starts_with', prefix='after-heading:', case_sensitive=False),
               node('str.norm.trimmed', inner=length(15, NOTE_CHARS))),
        numbered(('after-paragraph', 'paragraph-border'), PAGE_MAX),
        all_of(parts_at_most([':'], 3), field(1, kinds),
               field(2, integer(1, PAGE_MAX)), field(3, variants)),
        all_of(parts_at_most([':'], 4), field(1, values(('page-number',))), field(2, kinds),
               field(3, integer(1, PAGE_MAX)), field(4, variants)))
    letters = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
    cell = all_of(length(2, 10), node('str.chars_only_from', chars=letters + letters.lower() + '0123456789'),
                  node('str.alternation_as_list', inner=all_of(
                      node('list.size_in_range', min=2, max=2),
                      node('list.nth_asserts', n=1, inner=all_of(
                          length(1, 3), node('str.chars_only_from', chars=letters, case_sensitive=False))),
                      node('list.nth_asserts', n=2, inner=all_of(node('num.is_integer'),
                                                                 node('num.in_range', min=1, max=1048576))))))
    sheet = all_of(length(1, 31), node('str.contains_none_of_chars', chars=':\\/?*[]' + CONTROL))
    xlsx = all_of(
        length(2, 48), parts_at_most(['!'], 2),
        any_of(node('str.contains_none_of_chars', chars='!'),
               node('str.split_nth_asserts', separators=['!'], n=1, inner=sheet)),
        node('str.split_nth_asserts', separators=['!'], n=1, from_end=True,
             inner=any_of(values(('append',)), numbered(('row',), 1048576), cell)))
    replace = all_of(node('str.starts_with', prefix='text:', case_sensitive=False), length(6, NOTE_CHARS))
    return all_of(length(2, NOTE_CHARS),
                  any_of(all_of(node('str.starts_with', prefix='add-sheet:', case_sensitive=False),
                                length(11, 41)),
                         all_of(node('str.starts_with', prefix='add-slide:', case_sensitive=False),
                                length(11, NOTE_CHARS)), replace, numbered(('paragraph', 'slide'), PAGE_MAX), word, xlsx))


def shape_style():
    declaration = node('str.norm.trimmed', inner=any_of(
        EMPTY, node('str.prefix_until_in', marker=':', values=list(SHAPE_STYLE), case_sensitive=False)))
    return all_of(length(0, LINE_CHARS),
                  node('str.chars_only_from',
                       chars='abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 #.,%()-:;'),
                  node('str.split_each', separators=[';'], inner=declaration))


def region():
    """`x,y,w,h` долями кадра 0..1, ширина и высота больше нуля."""
    return optional(all_of(
        length(7, 64), node('str.chars_only_from', chars='0123456789.,'), parts_at_least([','], 4),
        parts_at_most([','], 4),
        node('str.split_each', separators=[','], inner=all_of(
            length(1, 12), parts_at_most(['.'], 2),
            node('str.as_number', inner=node('num.is_finite_in_range', min=0, max=1)))),
        node('str.numbers_as_list', inner=all_of(
            node('list.nth_asserts', n=3, inner=node('num.greater_than', value=0)),
            node('list.nth_asserts', n=4, inner=node('num.greater_than', value=0))))))


def qr_data():
    """Ёмкость QR версии 40 по режиму кодирования: байты 2 953, буквы-цифры 4 296, цифры 7 089."""
    return any_of(length(1, 2953),
                  all_of(length(1, 4296), node('str.chars_only_from', chars='0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ $%*+-./:')),
                  all_of(length(1, 7089), node('str.chars_only_from', chars='0123456789')))


def pictures(high):
    """Картинки для вставки: растр по сигнатуре или svg (его рисуют графики модуля для документов) по подсказке."""
    return attachments(1, OBJECTS, all_of(binary(high), node(
        'chunk.has_magic_or_hint', kind='binary', min_len=2,
        magic_variants=[MAGIC[key] for key in ('png', 'jpeg', 'gif', 'bmp')], hint_values=['image/svg+xml'])))


def photo():
    return attachments(1, 1, all_of(binary(QR_IMAGE_BYTES), node(
        'chunk.has_magic', kind='binary', min_len=2,
        magic_variants=[MAGIC[key] for key in ('png', 'jpeg', 'gif', 'bmp', 'tiff_le', 'tiff_be', 'riff')])))


def convert_source(lists):
    return attachments(1, 1, any_of(
        all_of(binary(DOC_BYTES), node('document.is_content')),
        node('chunk.is_text_with_length_in_range', min=1, max=SOURCE_CHARS),
        all_of(binary(lists['source_bytes']), node('document.is_text_source'))))


# --- конвенция ролей: узнать родителя, спросить его, вернуть итог (навык roles §5) ---

def convention():
    return [
        ('get_alive_parent_id', {'agents': FLAG, 'tools': FLAG}),
        ('send_message', {
            'target_activity_id': node('activity.is_ancestor_of_caller'),
            'text': text(1, MESSAGE_CHARS),
            'chunks': attachments(1, 16, node('chunk.size_in_range', min=0, max=2 ** 31 - 1)),
            'variants': all_of(length(1, 9 * (LINE_CHARS + 1)),
                               node('str.split_each', separators=['\n'], inner=length(0, LINE_CHARS)),
                               parts_at_most(['\n'], 9))}),
        ('finish_task', {'answer': text(1, ANSWER_CHARS), 'attachments': attachments(1, 16, binary(DOC_BYTES))}),
    ]


def rights(lists, *, text_exports=False):
    """Тул → аргумент → дерево, в порядке регистрации тулов модуля."""
    pages = pages_a()
    doc = document()
    if text_exports:
        convert = {'file_path': doc, 'to': values(('markdown', 'html')), 'formulas': values(('false',)),
                   'standard': EMPTY}
    else:
        convert = {'file_path': convert_source(lists), 'to': values(lists['convert_targets']), 'formulas': FLAG,
                   'standard': values(('', *lists['gost']))}
    render = {'file_path': doc, 'dpi': integer(36, 600), 'format': values(lists['outputs']),
              'glyphs': values(lists['glyphs']),
              'background': optional(any_of(values(lists['backgrounds']), hex_colour(6, 8)))}
    plot_format = values(lists['plot_formats'])
    title = text(0, LINE_CHARS)
    sheet = all_of(length(0, 31), node('str.contains_none_of_chars', chars=CONTROL))
    table = [
        ('read_document', {'file_path': doc, 'format': values(lists['read_formats']), 'pages': pages,
                           'sheet': sheet, 'context': text(0, NOTE_CHARS), 'hidden': values(lists['hidden'])}),
        ('extract_tables', {'file_path': doc, 'pages': pages, 'sheet': sheet,
                            'format': values(lists['table_formats'])}),
        ('get_metadata', {'file_path': doc}),
        ('search_document', {'file_path': doc, 'query': nonblank(1, LINE_CHARS), 'pages': pages, 'sheet': sheet,
                             'snippet': integer(0, 1000), 'limit': integer(1, 100)}),
        ('extract_images', {'file_path': doc, 'limit': integer(1, 100), 'pages': pages}),
        ('create_document', {'content': nonblank(1, SOURCE_CHARS), 'format': values(lists['targets']),
                             'objects': pictures(lists['picture_bytes']), 'formulas': FLAG}),
        ('create_document_gost', {'content': nonblank(1, SOURCE_CHARS), 'standard': values(lists['gost']),
                                  'format': values(lists['gost_targets'])}),
        ('convert_document', convert),
        ('edit_document', {'file_path': attachments(1, 1, all_of(binary(DOC_BYTES), node('document.is_content'),
                                                                 not_(node('document.is_pdf')))),
                           'at': edit_at(), 'content': text(0, EDIT_CHARS), 'formulas': FLAG,
                           'objects': pictures(lists['picture_bytes'])}),
        ('add_office_chart', {'type': values(lists['chart_types']), 'series': yaml_data(SERIES_CHARS),
                              'format': values(lists['chart_formats']), 'title': title,
                              'legend': optional(values(lists['legends'])), 'stacked': FLAG}),
        ('add_office_shape', {'shape': values(lists['shapes'], case_sensitive=True),
                              'format': values(lists['shape_formats']), 'text': text(0, NOTE_CHARS),
                              'style': shape_style()}),
        ('render_page', {'file_path': doc, 'page': integer(1, PAGE_MAX), **{k: v for k, v in render.items()
                                                                             if k != 'file_path'},
                         'format': values(lists['single_outputs'])}),
        ('render_pages', {'file_path': doc, 'pages': pages, **{k: v for k, v in render.items() if k != 'file_path'},
                          'dpi': integer(36, 300)}),
        ('render_pages_overview', {'file_path': doc, 'pages': pages, 'columns': integer(0, 10),
                                   'thumb_width': integer(32, 320)}),
        ('plot_chart', {'data': yaml_data(PLOT_CHARS), 'type': values(lists['plot_2d']),
                        'projection': values(lists['projections_2d']), 'format': plot_format,
                        'theme': values(lists['themes']), 'title': title, 'xlabel': title, 'ylabel': title}),
        ('plot_3d', {'data': yaml_data(PLOT_CHARS), 'type': values(lists['plot_3d']),
                     'projection': values(lists['projections_3d']), 'format': plot_format, 'title': title}),
        ('plot_stat', {'data': yaml_data(PLOT_CHARS), 'kind': values(lists['plot_stat']),
                       'x': one_line(COLUMN_CHARS), 'y': one_line(COLUMN_CHARS), 'hue': one_line(COLUMN_CHARS),
                       'ci': optional(decimal(1, 100, 6)), 'format': plot_format, 'title': title}),
        ('render_formula', {'formula': nonblank(1, FORMULA_CHARS), 'format': plot_format, 'dpi': integer(36, 600)}),
        ('generate_qr', {'data': qr_data(), 'error_correction': values(lists['ecc']),
                         'version': optional(integer(1, 40)),
                         'module_shape': values(lists['module_shapes'], case_sensitive=True),
                         'eye_shape': optional(values(lists['eye_shapes'], case_sensitive=True)),
                         'gradient': optional(values(lists['gradients'])),
                         'logo': optional(decimal(0.01, 0.39, 6)),
                         'frame': optional(any_of(values(lists['colour_names']), hex_colour(3, 6)))}),
        ('generate_barcode', {'data': all_of(length(1, BARCODE_CHARS), node(
            'str.chars_only_from', chars=''.join(chr(code) for code in range(32, 127)))),
                              'type': values(lists['barcodes'])}),
        ('read_qr', {'image': photo(), 'region': region(), 'max_pixels': integer(10000, 16000000),
                     'max_version': integer(1, 40), 'all': FLAG}),
        ('merge_pdf', {'inputs': pdf(MERGE_PDF_BYTES, MERGE_INPUTS), 'pages': pages_b(MERGE_INPUTS)}),
        ('split_pdf', {'file_path': pdf(), 'pages': pages_b(lists['split_parts'])}),
        ('find_documents', {'query': nonblank(1, LINE_CHARS),
                            'dir': all_of(nonblank(1, 4096), node('path.inside', dir='{{global.working_dir}}')),
                            'extensions': all_of(length(0, 256), node(
                                'str.chars_only_from',
                                chars='abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.,_+- ')),
                            'whole_word': FLAG, 'match_case': FLAG, 'fold_yo': FLAG, 'regex': FLAG,
                            'context': text(0, NOTE_CHARS)}),
    ]
    return table + convention()


# --- печать строгим YAML ---

_PLAIN = re.compile(r'[A-Za-z_][A-Za-z0-9_.+/-]*\Z')
_RESERVED = {'true', 'false', 'null', 'yes', 'no', 'on', 'off', '~'}


def scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (int, float)):
        return repr(value)
    if _PLAIN.match(value) and value.casefold() not in _RESERVED:
        return value
    out = []
    for char in value:
        if char in '"\\':
            out.append('\\' + char)
        elif char == ' ' or char.isprintable() and not char.isspace():
            out.append(char)
        elif ord(char) < 0x100:
            out.append(f'\\x{ord(char):02x}')
        else:
            out.append(f'\\u{ord(char):04x}')
    return '"' + ''.join(out) + '"'


def emit(value, indent=0):
    """Дерево → строки блочного YAML: словари блоком, списки словарей — `- `, списки скаляров — `[a, b]`."""
    pad = ' ' * indent
    lines = []
    for key, item in value.items():
        if isinstance(item, dict):
            lines.append(f'{pad}{key}:')
            lines += emit(item, indent + 2)
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            lines.append(f'{pad}{key}:')
            for element in item:
                inner = emit(element, indent + 4)
                lines.append(f'{pad}  - {inner[0].lstrip()}')
                lines += inner[1:]
        elif isinstance(item, list):
            lines.append(f'{pad}{key}: [{", ".join(scalar(element) for element in item)}]')
        else:
            lines.append(f'{pad}{key}: {scalar(item)}')
    return lines


def tree_text(tree):
    from kernel.lib.strict_yaml import loads
    made = '\n'.join(emit(tree)) + '\n'
    if loads(made)[0] != tree:
        raise ValueError(f'печать дерева исказила значение:\n{made}')
    return made


def block(lists=None, *, text_exports=False):
    """Блок `tools:` (лестницу и итог генератор навыков отбрасывает)."""
    lines = ['tools:']
    for tool, arguments in rights(lists or module_lists(), text_exports=text_exports):
        lines += [f'  - tool: {tool}', '    arguments:']
        for name, tree in arguments.items():
            lines += [f'      {name}:', '        constraint: |']
            lines += ['          ' + line for line in tree_text(tree).splitlines()]
    return '\n'.join(lines) + '\n'


def main(argv=None):
    sys.path.insert(0, ROOT)
    sys.stdout.write(block())
    return 0


if __name__ == '__main__':
    sys.exit(main())
