# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы чтения (арх §7, группа `file_reading`): `read_file`, `read_file_part`, `read_file_lines`, `get_markdown_toc`,
`read_markdown_section`, `read_multiple_files`, `diff_files`, `calculate_file_hash`, `get_file_encoding`.

Все попадают в путь нечётко (вид `READ`, отчёт о попадании первой строкой ответа); текст — по канону кодировок
(`textfile.read_text`); номера строк — подписью слева, не частью содержимого. Все — РЕСТАРТ после загрузки снимка."""
import codecs
import difflib

from modules.files import fuzzy, markdown, state, texts, textio
from modules.files.public import binary
from modules.files.schema import HASH_ALGORITHMS
from modules.files.tools import paths as pathing
from modules.files.tools import textfile
from modules.files.tools.common import (FORMAT_TEXT, FORMAT_YAML, GROUP_READING, RESTART, TIMEOUT_HEAVY, Refusal,
                                        argument, as_bool,
                                        as_choice, as_format, as_int, context_argument, data_answer,
                                        joined, refuse, tool, world_text)

COMPRESS = 'Из содержимого {{path}} оставь только то, что нужно для: {{context}}'
COMPRESS_SECTION = 'Из раздела «{{section}}» файла {{path}} оставь только то, что нужно для: {{context}}'
COMPRESS_MANY = 'Из содержимого файлов {{paths}} оставь только то, что нужно для: {{context}}'
#: Способ доставки файла; format определяет оформление только текстовой ветки.
READ_MODES = ('auto', 'text', 'attachment')
MODE_AUTO, MODE_TEXT, MODE_ATTACHMENT = READ_MODES
BATCH_FILE_LIMIT = 10_000
BATCH_ANSWER_LIMIT = 16_384
#: Строк контекста `diff_files` по умолчанию (арх §7: деф. 3, без настройки).
DIFF_CONTEXT_LINES = 3


def _numbers(value):
    return as_bool('line_numbers', value if value is not None else state.SETTINGS.tools.read_line_numbers)


def _header(located, decoded, found, with_stamp):
    lines = []
    if decoded.damaged:
        lines.append(texts.text('damaged', codec=decoded.codec))
    if with_stamp:
        lines.append(texts.text('stamp', codec=decoded.codec, newline=decoded.newline,
                                bom=texts.text('yes' if decoded.bom else 'no'), stamp=textfile.stamp(found, located.path)))
    return joined(*lines)


async def _read_one(path_text, max_len, numbers, encoding, with_stamp=False):
    located = await pathing.locate_async(path_text, pathing.READ)
    decoded, found = await textfile.read_text(located.path, encoding)
    return _text_answer(located, decoded, found, max_len, numbers, with_stamp)


def _text_answer(located, decoded, found, max_len, numbers, with_stamp):
    text = decoded.text
    if not text:
        return joined(_header(located, decoded, found, with_stamp), texts.text('empty_file'))
    shown = text[:max_len]
    lines = textfile.split_lines(shown)
    body = textfile.numbered(lines, 1, numbers)
    tail = None
    if len(shown) < len(text):
        tail = texts.text('truncated', shown=len(shown), total=len(text), next_line=len(lines))
    return joined(_header(located, decoded, found, with_stamp), body, tail)


async def read_file(path, max_len=None, line_numbers=None, context=None, stamp=None, encoding=None, format=None, mode=None):
    mode = as_choice('mode', mode if mode is not None else MODE_AUTO, READ_MODES)
    form = as_format(format)
    encoding = textfile.check_encoding(encoding)
    limit = as_int('max_len', max_len if max_len is not None else state.SETTINGS.tools.read_max_len, low=1)
    if mode != MODE_TEXT:
        return await _read_auto(path, limit, _numbers(line_numbers), encoding,
                                as_bool('stamp', stamp) if stamp is not None else False, form, mode)
    if form == FORMAT_YAML:
        return await _read_data(path, limit, encoding)
    with_stamp = as_bool('stamp', stamp) if stamp is not None else False
    return await _read_one(path, limit, _numbers(line_numbers), encoding, with_stamp)


async def _read_auto(path, limit, numbers, encoding, with_stamp, form, mode):
    """Один исходный чанк: большой файл — ссылкой ядра, маленький текст — ограниченным чтением его тела.

    Права и пути уже прошли штатные двери; text/attachment не являются вызовами других тулов.
    """
    located = await pathing.locate_async(path, pathing.READ)
    found = await textfile.info(located.path)
    if found is None:
        raise FileNotFoundError(2, 'No such file or directory', located.path)
    if found.is_dir:
        raise refuse('not_a_file', path=located.path)
    chunk = await binary.read_chunk(located.path, found)
    cap = min(state.SETTINGS.tools.read_auto_text_max_size, state.SETTINGS.tools.text_max_size)
    if mode == MODE_ATTACHMENT or chunk.size > cap:
        return chunk
    # Распознанный контейнер/медиаданные не становятся текстом из-за ASCII-шапки (PDF, например).
    # Синтаксис text/* и стандартные текстовые application/* — семантика MIME, не список расширений файлов.
    hint = (chunk.type_hint or '').split(';', 1)[0].casefold()
    textual = hint.startswith('text/') or hint.endswith(('+json', '+xml')) or hint in (
        'application/json', 'application/xml', 'application/javascript', 'application/yaml', 'application/toml')
    if hint and not textual:
        return chunk
    data = bytes(await chunk.read_async(0, chunk.size))
    if encoding is None and textio.looks_binary(data[:state.SETTINGS.binary.probe_size]):
        return chunk
    decoded = textio.decode(data, encoding, detect=state.SETTINGS.encoding.auto_detect_read)
    if decoded.damaged:
        return chunk
    if form == FORMAT_YAML:
        return _data_answer(located, decoded, found, limit)
    return _text_answer(located, decoded, found, limit, numbers, with_stamp)


async def _read_data(path_text, limit, encoding):
    """Ответ данными (письмо сессии gui 30.10, редактор текстовых файлов): текст без номеров строк и всё, чтобы
    сохранить файл так же, — кодировка, переводы строк, BOM — и штамп для `expect`, снятые на том же чтении.
    Бинарный файл — отказ с `not_text`: окно покажет его двоичным."""
    located = await pathing.locate_async(path_text, pathing.READ)
    decoded, found = await textfile.read_text(located.path, encoding)
    return _data_answer(located, decoded, found, limit)


def _data_answer(located, decoded, found, limit):
    values = dict(text=decoded.text[:limit], encoding=decoded.codec, newline=decoded.newline, bom=bool(decoded.bom),
                  stamp=textfile.stamp(found, located.path), size=found.size,
                  modified=textfile.moment(found.modified), truncated=len(decoded.text) > limit)
    if decoded.damaged:
        values['damaged'] = True
    return data_answer(located, **values)


async def read_file_part(path, from_percent, len_percent, context=None, encoding=None):
    """Примерный кусок по процентам длины в байтах: быстро, без чтения файла целиком."""
    start_percent = as_int('from_percent', from_percent, low=0, high=100)
    length_percent = as_int('len_percent', len_percent, low=1, high=100)
    located = await pathing.locate_async(path, pathing.READ)
    found = await textfile.info(located.path)
    if found.is_dir:
        raise refuse('not_a_file', path=located.path)
    size = found.size
    start = size * start_percent // 100
    length = max(1, size * length_percent // 100)
    head = await textfile.read_window(located.path, 0, state.SETTINGS.encoding.sample_size)
    encoding = textfile.check_encoding(encoding)
    if encoding is None and textio.looks_binary(head[:state.SETTINGS.binary.probe_size]):
        raise refuse('binary_file', path=located.path)
    codec = textio.decode(head, encoding).codec
    window = await textfile.read_window(located.path, start, length)
    if codecs.lookup(codec).name == 'utf-8':
        skip = 0
        while skip < len(window) and skip < 3 and window[skip] & 0xC0 == 0x80:
            skip += 1            # продолжение многобайтового символа с начала окна — не символ
        window = window[skip:]
    part = window.decode(codec, errors='replace')
    end = min(size, start + length)
    return joined(texts.text('part', from_percent=start_percent,
                                          to_percent=min(100, start_percent + length_percent),
                                          start=start, end=end, size=size), part)


async def read_file_lines(path, from_line=None, to_line=None, offset=None, limit=None, line_numbers=None,
                          context=None, encoding=None, start_line=None, end_line=None):
    """Строки с такой-то по такую-то (`from_line`/`to_line`, с единицы; отрицательный `from_line` — от конца) или
    `offset`/`limit` (с нуля, как у Claude и Gemini). Номера в ответе — всегда с единицы."""
    first_text = from_line if from_line is not None else start_line
    last_text = to_line if to_line is not None else end_line
    if (first_text is not None or last_text is not None) and (offset is not None or limit is not None):
        raise refuse('lines_pair')
    if (last_text is not None and first_text is None and offset is None):
        first_text = '1'
    located = await pathing.locate_async(path, pathing.READ)
    decoded, found = await textfile.read_text(located.path, encoding)
    lines = textfile.split_lines(decoded.text)
    total = len(lines)
    if offset is not None or limit is not None:
        first = as_int('offset', offset if offset is not None else 0, low=0) + 1
        count = as_int('limit', limit, low=1) if limit is not None else None
        last = total if count is None else first + count - 1
    else:
        first = as_int('from_line', first_text if first_text is not None else 1)
        if first == 0:
            raise refuse('bad_int', name='from_line', bounds=texts.text('bounds_ge', low=1), value=first_text)
        if first < 0:
            first = max(1, total + first + 1)
        last = as_int('to_line', last_text, low=first) if last_text is not None else total
    if first > total:
        return joined(texts.text('lines_none', total=total, first=first))
    last = min(last, total)
    budget = state.SETTINGS.tools.read_max_len
    chosen = []
    used = 0
    for line in lines[first - 1:last]:
        if chosen and used + len(line) > budget:
            break
        chosen.append(line)
        used += len(line)
    shown_last = first + len(chosen) - 1
    tail = None
    if shown_last < last:
        tail = texts.text('truncated_lines', shown=used, total=sum(len(line) for line in lines[first - 1:last]),
                          next_line=shown_last + 1)
    return joined(_header(located, decoded, found, False), texts.text('lines_range', first=first, last=shown_last,
                                                                     total=total),
                 textfile.numbered(chosen, first, _numbers(line_numbers)), tail)


async def get_markdown_toc(path, max_level=None, context=None, encoding=None):
    level = as_int('max_level', max_level if max_level is not None else state.SETTINGS.tools.get_markdown_toc_level,
                   low=1, high=6)
    located = await pathing.locate_async(path, pathing.READ)
    decoded, _found = await textfile.read_text(located.path, encoding)
    found_headings = [heading for heading in markdown.headings(textfile.split_lines(decoded.text))
                      if heading.level <= level]
    if not found_headings:
        return joined(texts.text('no_headings', path=located.path))
    width = len(str(found_headings[-1].line + 1))
    rows = [f'{heading.line + 1:>{width}}  ' + '  ' * (heading.level - 1) + '#' * heading.level + ' ' + heading.text
            for heading in found_headings]
    return joined('\n'.join(rows))


def find_section(located, lines, section):
    """Раздел для тулов markdown → (заголовок, первая строка с нуля, конец с нуля не включая, отчёт о попадании)."""
    settings = state.SETTINGS.fuzzy
    all_headings = markdown.headings(lines)
    picked = markdown.find_section(all_headings, section, len(lines), settings.threshold, settings.margin,
                                   settings.suggest_count)
    if picked.kind == 'none':
        names = ', '.join(f'«{heading.text}»' for heading in picked.similar)
        if names:
            raise refuse('no_section_similar', section=section, path=located.path, names=names)
        raise refuse('no_section', section=section, path=located.path)
    if picked.kind == 'ambiguous':
        raise refuse('ambiguous_section', section=section,
                     names=', '.join(texts.text('heading_at', heading=heading.text, line=heading.line + 1)
                                     for heading in picked.similar))
    heading = picked.choice
    end = markdown.section_end(all_headings, heading, len(lines))
    if picked.kind == 'exact':
        note = texts.text('section_taken', heading=heading.text, first=heading.line + 1, last=end)
    else:
        note = texts.text('section_fuzzy', section=section, heading=heading.text,
                          percent=fuzzy.percent(picked.similarity), first=heading.line + 1, last=end)
    return heading, heading.line, end, note


async def read_markdown_section(path, section, line_numbers=None, context=None, encoding=None):
    located = await pathing.locate_async(path, pathing.READ)
    decoded, _found = await textfile.read_text(located.path, encoding)
    lines = textfile.split_lines(decoded.text)
    _heading, first, end, note = find_section(located, lines, section)
    return joined(note, textfile.numbered(lines[first:end], first + 1, _numbers(line_numbers)))


async def read_multiple_files(paths, max_len_each=None, context=None, encoding=None):
    """Несколько файлов одним ответом: блок на файл с шапкой пути; сбой одного (нет, папка, бинарный) — его блок
    текстом отказа, остальные читаются."""
    paths = pathing.batch_paths(paths)
    limit = as_int('max_len_each', max_len_each if max_len_each is not None else _batch_default(),
                   low=1, high=BATCH_FILE_LIMIT)
    numbers = state.SETTINGS.tools.read_line_numbers
    blocks = []
    remaining = BATCH_ANSWER_LIMIT
    for index, path_text in enumerate(paths, 1):
        header = texts.text('multiple_header', path=path_text)
        cut = texts.text('multiple_cut', index=index)
        # Резерв для предупреждения и пустой строки перед ним.
        room = remaining - len(cut) - 2
        if room <= len(header) + 1:
            blocks.append(cut)
            break
        try:
            body = await _read_one(path_text, limit, numbers, encoding)
        except Refusal as refusal:
            body = refusal.text
        except OSError as error:
            body = world_text(error)
        block = joined(header, body)
        if len(block) > room:
            blocks.extend((block[:room], cut))
            break
        blocks.append(block)
        remaining -= len(block) + 2
    return '\n\n'.join(blocks)


def _batch_default():
    return min(state.SETTINGS.tools.read_max_len, BATCH_FILE_LIMIT)


async def diff_files(path, other_path=None, text=None, context_lines=None, context=None, encoding=None):
    """Unified diff двух файлов или файла и данного текста."""
    if (other_path is None) == (text is None):
        raise refuse('diff_one_of')
    lines_around = as_int('context_lines', context_lines if context_lines is not None else DIFF_CONTEXT_LINES,
                         low=0)
    located = await pathing.locate_async(path, pathing.READ)
    left, _found = await textfile.read_text(located.path, encoding)
    if other_path is not None:
        other = await pathing.locate_async(other_path, pathing.READ)
        right, _found = await textfile.read_text(other.path, encoding)
        right_text, right_name = right.text, other.path
    else:
        right_text, right_name = text, 'text'
    diff = list(difflib.unified_diff(left.text.splitlines(), right_text.splitlines(), located.path, right_name,
                                     n=lines_around, lineterm=''))
    return '\n'.join(diff) if diff else texts.text('diff_same')


async def calculate_file_hash(path, algorithm=None):
    chosen = as_choice('algorithm', algorithm if algorithm is not None else state.SETTINGS.binary.hash_default,
                       HASH_ALGORITHMS)
    located = await pathing.locate_async(path, pathing.READ)
    found = await textfile.info(located.path)
    if found.is_dir:
        raise refuse('not_a_file', path=located.path)
    digest = await binary.file_hash(located.path, found, chosen)
    return joined(texts.text('hash', algorithm=chosen, path=located.path, digest=digest))


async def get_file_encoding(path):
    located = await pathing.locate_async(path, pathing.READ)
    found = await textfile.info(located.path)
    if found.is_dir:
        raise refuse('not_a_file', path=located.path)
    decoded = await binary.encoding(located.path, found)
    if decoded == binary.BINARY:
        return joined(texts.text('encoding_binary', path=located.path))
    bom = texts.text('encoding_bom') if decoded.bom else ''
    return joined(texts.text('encoding_answer', path=located.path, codec=decoded.codec,
                                           confidence=int(decoded.confidence * 100), bom=bom))


PATH_RU = 'путь (относительный — от рабочей папки)'
PATH_EN = 'path (a relative one is taken from the working folder)'
NUMBERS_NOTE = {
    'ru': ' Номер строки стоит слева подписью «   12→» — это не часть содержимого: в old_text и правки её не копируй.',
    'en': ' The line number is a «   12→» label on the left — not part of the content: do not copy it into old_text '
          'or edits.',
}


def _encoding():
    return argument('encoding', 'кодировка файла (не указана — определяется сама)',
                    'file encoding (detected when not given)', optional=True)


def _line_numbers():
    return argument('line_numbers', 'показать номера строк: true или false.' + NUMBERS_NOTE['ru'],
                    'show line numbers: true or false.' + NUMBERS_NOTE['en'],
                    optional=True, default=state.SETTINGS.tools.read_line_numbers)


def descriptors():
    settings = state.SETTINGS
    path = argument('path', PATH_RU, PATH_EN)
    return (
        tool(read_file, GROUP_READING, 'Прочитать один доступный файл по пути.', 'Read one accessible file by path.',
             (path, argument('max_len', 'лимит знаков текста', 'character limit for text', optional=True,
                             default=settings.tools.read_max_len),
              argument('mode', 'auto — небольшой текст сразу, прочие файлы вложением; text — принудительно текст; '
                       'attachment — загрузить исходный файл как бинарное вложение для передачи его полного ID '
                       'другим тулам.', 'auto returns small text directly and other files as '
                       'attachments; text forces text; attachment loads the original file as a binary attachment; '
                       'pass its returned full ID to attachment arguments.', optional=True,
                       default=MODE_AUTO),
              _line_numbers(), context_argument(),
              argument('stamp', 'true — шапкой ответа кодировка, переводы строк, BOM и штамп для expect',
                       'true — the answer starts with the encoding, line breaks, BOM and the stamp for expect',
                       optional=True, default=False),
              _encoding(), argument('format', 'оформление текстового результата: text или yaml',
                                    'text answer form: text or yaml', optional=True, default=FORMAT_TEXT)),
             reading=True, contract=RESTART),
        tool(read_file_part, GROUP_READING, 'Прочитать примерный кусок файла по процентам длины: быстро, но '
             'неточно — для больших файлов.', 'Read an approximate piece of a file by percent of its length: fast '
             'but inexact — for big files.',
             (path, argument('from_percent', 'начало, % длины (0–100)', 'start, % of the length (0–100)'),
              argument('len_percent', 'длина, % длины (1–100)', 'length, % of the length (1–100)'),
              context_argument(), _encoding()), reading=True, contract=RESTART, compress=COMPRESS),
        tool(read_file_lines, GROUP_READING, 'Прочитать диапазон строк файла.', 'Read a range of lines in a file.',
             (path, argument('from_line', 'первая строка с единицы, отрицательное — от конца',
                             'first line from one, negative counts from the end', optional=True),
              argument('to_line', 'последняя строка включительно', 'last line, inclusive', optional=True),
              argument('offset', 'первая строка с нуля. Используй с limit',
                       'first line from zero. Use with limit', optional=True),
              argument('limit', 'сколько строк', 'how many lines', optional=True),
              _line_numbers(), context_argument(), _encoding(),
              argument('start_line', 'то же, что from_line', 'same as from_line', optional=True),
              argument('end_line', 'то же, что to_line', 'same as to_line', optional=True)),
             reading=True, contract=RESTART, compress=COMPRESS),
        tool(get_markdown_toc, GROUP_READING, 'Содержание markdown-файла: заголовки с номерами строк до уровня.',
             'Table of contents of a markdown file: headings with line numbers down to a level.',
             (path, argument('max_level', 'глубина 1–6', 'depth 1–6', optional=True,
                             default=settings.tools.get_markdown_toc_level),
              context_argument(), _encoding()), reading=True, contract=RESTART, compress=COMPRESS),
        tool(read_markdown_section, GROUP_READING, 'Прочитать раздел markdown со всеми подразделами; заголовок '
             'можно без # и номера, путь — через « > », похожий заголовок найдётся и будет назван.',
             'Read a markdown section with all its subsections; the heading may go without # and numbering, a path '
             'goes through « > », a similar heading is found and named.',
             (path, argument('section', 'заголовок раздела', 'section heading'), _line_numbers(),
              context_argument(), _encoding()), reading=True, contract=RESTART, compress=COMPRESS_SECTION),
        tool(read_multiple_files, GROUP_READING, 'Прочитать до восьми текстовых файлов. У каждого файла свой заголовок '
             'с путём или сообщение об ошибке чтения. Общий предел ответа — 16384 знака.',
             'Read up to eight text files. Each file has a path header or a reading error. The whole answer is '
             'limited to 16384 characters.',
             (argument('paths', 'пути через «;» или по одному на строку', 'paths separated by «;» or one per line'),
              argument('max_len_each', 'лимит знаков на файл (1–10000)', 'character limit per file (1–10000)',
                       optional=True, default=_batch_default()),
              context_argument(), _encoding()), reading=True, contract=RESTART, compress=COMPRESS_MANY),
        tool(diff_files, GROUP_READING, 'Различия двух файлов или файла и данного текста — unified diff: проверить '
             'правку, сравнить версии, подготовить патч для apply_patch. Ровно одно из other_path и text.',
             'Differences between two files or a file and a given text — unified diff: check an edit, compare '
             'versions, prepare a patch for apply_patch. Exactly one of other_path and text.',
             (path, argument('other_path', 'второй файл', 'second file', optional=True),
              argument('text', 'текст для сравнения', 'text to compare with', optional=True),
              argument('context_lines', 'строк контекста', 'context lines', optional=True, default=DIFF_CONTEXT_LINES),
              context_argument(), _encoding()), reading=True, contract=RESTART, compress=COMPRESS),
        tool(calculate_file_hash, GROUP_READING, 'Хеш файла любого размера.', 'Hash of a file of any size.',
             (path, argument('algorithm', 'алгоритм: ' + '|'.join(HASH_ALGORITHMS),
                             'algorithm: ' + '|'.join(HASH_ALGORITHMS), optional=True,
                             default=settings.binary.hash_default)),
             reading=True, contract=RESTART, timeout=TIMEOUT_HEAVY),
        tool(get_file_encoding, GROUP_READING, 'Кодировка текстового файла по образцу; бинарный файл — ответ binary.',
             'The encoding of a text file by a sample; a binary file answers binary.', (path,),
             reading=True, contract=RESTART),
    )
