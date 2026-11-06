# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы записи без правки по тексту (арх §7, группа `file_writing`): `write_file`, `create_file`, `append_to_file`,
`edit_markdown_section`, `append_markdown_section`, `create_directory`, `move_file`, `copy_file`, `delete_file`.

Пишущие по существующему путь не подставляют (вид `EXISTING`), новые пути — только с существующей родительской
папкой (вид `NEW`). Запись — в кодировке файла с его BOM и переводами строк (канон кодировок), новые файлы — по
`[encoding]`. Проверка штампа `expect` и запись — под замком файла модуля: окна «проверил, потом записал» нет.
Ответ — отчёт: что изменилось и фрагмент вокруг правки с номерами строк.

Восстановление после снимка (арх §16): дописывания и перенос — ОБРЫВ; остальное — РЕСТАРТ, у `copy_file` без
перезаписи и у `delete_file` — со сверкой (`RESTARTED`): цель уже совпадает с источником / пути уже нет — успех."""
import dataclasses

from kernel.acts import names as act_names
from kernel.entities.chunks import TextChunk
from modules.files import fuzzy, markdown, state, texts
from modules.files.public import binary
from modules.files.tools import paths as pathing
from modules.files.tools import textfile
from modules.files.tools.common import (ABORT, FORMAT_YAML, GROUP_WRITING, RESTART, RESTARTED, TIMEOUT_HEAVY, argument,
                                        as_bool, as_format, data_answer, format_argument, joined, locked, refuse, tool)
from modules.files.tools.reading import find_section


def _line_count(text):
    return len(textfile.split_lines(text))


# --- целиком ---

async def write_file(path, text=None, content=None, expect=None, encoding=None, format=None):
    form = as_format(format)
    text = await _new_text(text, content)
    located = await pathing.locate_async(path, pathing.NEW_WITH_PARENTS, 'path')
    target = located.path
    async with locked(target):
        await textfile.make_parent(located)
        found = await textfile.info(target)
        textfile.check_expect(target, found, expect)
        if found is not None and found.is_dir:
            raise refuse('not_a_file', path=target)
        decoded = None
        if found is not None and (encoding is not None or state.SETTINGS.encoding.auto_detect_overwrite):
            decoded = await textfile.file_format(target, encoding, found)
        data, codec = textfile.encoded(text, decoded, encoding)
        await textfile.write_bytes(target, data)
        if form == FORMAT_YAML:
            written = await textfile.info(target)
            return data_answer(located, stamp=textfile.stamp(written, target), size=written.size,
                               modified=textfile.moment(written.modified))
    return joined(textfile.parent_note(located), texts.text('written', path=target, lines=_line_count(text), size=len(data),
                                                   codec=codec))


async def _new_text(text, content):
    """Новое содержимое `write_file`: ровно одно из `text` (строкой) и `content` (один чанк — большой текст из окна
    едет чанком через мешок загрузок, а не копией в аргументах; канон gui «Редактор текстовых файлов»). Текстовый чанк
    — его текст, бинарный — байты UTF-8, не больше `[tools].text_max_size`."""
    if (text is None) == (not content):
        raise refuse('text_or_content')
    if text is not None:
        return text
    if len(content) != 1:
        raise refuse('one_chunk', count=len(content))
    chunk = content[0]
    if isinstance(chunk, TextChunk):
        return chunk.text
    limit = state.SETTINGS.tools.text_max_size
    if chunk.size > limit:
        raise refuse('content_too_large', name=chunk.visible_name, size=chunk.size, limit=limit)
    try:
        return bytes(await chunk.read_all_async()).decode('utf-8')
    except UnicodeDecodeError:
        raise refuse('content_not_utf8', name=chunk.visible_name) from None


async def create_file(path, text, encoding=None):
    located = await pathing.locate_async(path, pathing.NEW, 'path')
    target = located.path
    data, codec = textfile.encoded(text, None, encoding)
    try:
        await textfile.write_bytes(target, data, False)
    except FileExistsError:
        raise refuse('exists', path=target) from None
    return texts.text('written', path=target, lines=_line_count(text), size=len(data), codec=codec)


# --- дописывание строки ---

async def append_to_file(path, line, expect=None, encoding=None):
    """Строка в конец файла: последняя строка без перевода — сначала перевод в стиле файла. Файл в потолке текста —
    отчёт фрагментом с номерами; больше — числами (дописать можно и в огромный журнал)."""
    located = await pathing.locate_async(path, pathing.EXISTING, 'path')
    target = located.path
    async with locked(target):
        found = await textfile.info(target)
        if found.is_dir:
            raise refuse('not_a_file', path=target)
        textfile.check_expect(target, found, expect)
        decoded = await textfile.file_format(target, encoding, found)
        newline = textfile.newline_of(decoded)
        tail = await textfile.read_window(target, max(0, found.size - 4), 4) if found.size else b''
        lead = '' if not tail or tail.endswith(b'\n') or tail.endswith(b'\r') else newline
        piece = lead + str(line).rstrip('\r\n') + newline
        data, _codec = textfile.encoded(piece, dataclasses.replace(decoded, bom=b'' if found.size else decoded.bom))
        await textfile.append_bytes(target, data)
        total = found.size + len(data)
        if total > state.SETTINGS.tools.text_max_size:
            return texts.text('appended_big', path=target, size=len(data), total=total)
        whole, _found = await textfile.read_text(target, encoding, for_modify=True)
    lines = textfile.split_lines(whole.text)
    return joined(texts.text('appended', path=target, line=len(lines)), textfile.snippet(lines, len(lines) - 1,
                                                                                         len(lines) - 1))


# --- разделы markdown ---

async def _edit_section(path, section, text, expect, encoding, *, append):
    located = await pathing.locate_async(path, pathing.EXISTING, 'path')
    target = located.path
    async with locked(target):
        found = await textfile.info(target)
        textfile.check_expect(target, found, expect)
        decoded, found = await textfile.read_text(target, encoding, for_modify=True)
        lines = textfile.split_lines(decoded.text)
        heading, first, end, note = find_section(located, lines, section)
        newline = textfile.newline_of(decoded)
        body = textfile.agent_lines(text, newline)
        start = first + heading.height
        opening = markdown.headings(body[:2])
        opens_with_heading = bool(opening) and opening[0].line == 0
        if append:
            if not opens_with_heading:
                inner = markdown.children(markdown.headings(lines), heading, len(lines))
                end = inner[0].line if inner else end   # текст без заголовка — в своё тело раздела, до подразделов
            while end > start and not lines[end - 1].strip():
                end -= 1                         # хвостовые пустые строки раздела — после дописанного
            if end > 0 and not lines[end - 1].endswith(('\n', '\r')):
                lines[end - 1] += newline
            start = end
        elif opens_with_heading and fuzzy.normalize_heading(opening[0].text) == \
                fuzzy.normalize_heading(heading.text):
            body = body[opening[0].height:]      # агент повторил заголовок раздела — второй не нужен
        if append and opens_with_heading and start > 0 and lines[start - 1].strip():
            body.insert(0, newline)              # новый подраздел отделён от текста перед ним пустой строкой
        if end < len(lines) and lines[end].strip() and body and body[-1].strip():
            body.append(newline)                 # пустая строка перед следующим заголовком
        changed = lines[:start] + body + lines[end:]
        data, _codec = textfile.encoded(''.join(changed), decoded)
        await textfile.write_bytes(target, data)
    last = start + max(len(body), 1) - 1
    report = texts.text('section_appended' if append else 'section_replaced', heading=heading.text, first=start + 1,
                        last=last + 1)
    return joined(note, report, textfile.snippet(changed, start, last))


async def edit_markdown_section(path, section, text, expect=None, encoding=None):
    return await _edit_section(path, section, text, expect, encoding, append=False)


async def append_markdown_section(path, section, text, expect=None, encoding=None):
    return await _edit_section(path, section, text, expect, encoding, append=True)


# --- папки, перенос, копирование, удаление ---

async def create_directory(path):
    """Папка со всеми недостающими родителями (как `mkdir -p`); уже есть — не ошибка. Ничего не возвращает."""
    target = await pathing.canonical_async(path)
    found = await textfile.info(target)
    if found is not None:
        if not found.is_dir:
            raise refuse('not_a_dir', path=target)
        return None
    await textfile.run(act_names.FS_DIR_CREATE_ACT_NAME, target, True)
    return None


async def _pair(source, destination):
    """Источник (существующий, без подстановки) и цель (новая, родитель есть); папку внутрь себя — отказ."""
    origin = (await pathing.locate_async(source, pathing.EXISTING, 'source')).path
    target = (await pathing.locate_async(destination, pathing.NEW, 'destination')).path
    if pathing.inside(target, origin):
        if pathing.inside(origin, target):
            raise refuse('same_path', path=origin)
        raise refuse('into_itself', source=origin, target=target)
    return origin, target


async def move_file(source, destination):
    """Перенос или переименование; цель занята (любым именем, и висячей ссылкой) — отказ. Ничего не возвращает."""
    origin, target = await _pair(source, destination)
    await pathing.guard_tree_async(origin)
    async with locked(origin, target):
        if await textfile.link_info(target) is not None:
            raise refuse('busy', path=target)
        await textfile.run(act_names.FS_FILE_RENAME_ACT_NAME, origin, target)
    return None


class _Copied:
    def __init__(self):
        self.files = 0
        self.dirs = 0
        self.size = 0


async def _same_bytes(left, right, left_info, right_info):
    if right_info is None or right_info.is_dir or left_info.size != right_info.size:
        return False
    algorithm = state.SETTINGS.binary.hash_default
    if algorithm == 'crc32':
        algorithm = 'sha256'                     # сверка тела — криптохешем: crc32 — ловец случайных повреждений
    hashes = [await textfile.run(act_names.FS_BINARY_HASH_ACT_NAME, path, algorithm) for path in (left, right)]
    return hashes[0] == hashes[1]


async def _copy_file(origin, target, size, copied):
    async def read(offset, length):
        return await textfile.read_window(origin, offset, length)
    copied.files += 1
    copied.size += await binary.write_stream(target, read, size)


async def _copy_tree(origin, target, copied):
    """Папка обходом в глубину стеком (без рекурсии): папки создаются по пути, файлы копируются окнами."""
    stack = [(origin, target)]
    while stack:
        source_dir, target_dir = stack.pop()
        if await textfile.info(target_dir) is None:
            await textfile.run(act_names.FS_DIR_CREATE_ACT_NAME, target_dir, True)
        copied.dirs += 1
        for entry in await textfile.entries(source_dir):
            source_path = source_dir.rstrip('/') + '/' + entry.name
            target_path = target_dir.rstrip('/') + '/' + entry.name
            if entry.is_dir:
                stack.append((source_path, target_path))
            else:
                await _copy_file(source_path, target_path, entry.size or 0, copied)


async def copy_file(source, destination, overwrite=None):
    """Файл или папка со всем содержимым. Цель занята: без `overwrite` — отказ (после загрузки снимка — успех, если
    цель уже совпадает с источником побайтно); с `overwrite` — перезапись поверх."""
    replace = as_bool('overwrite', overwrite) if overwrite is not None else False
    origin, target = await _pair(source, destination)
    async with locked(origin, target):
        source_info = await textfile.info(origin)
        target_info = await textfile.info(target)
        busy = await textfile.link_info(target) is not None
        copied = _Copied()
        if busy and not replace:
            if RESTARTED.get() and not source_info.is_dir and await _same_bytes(origin, target, source_info,
                                                                                 target_info):
                copied.files, copied.size = 1, source_info.size
                return texts.text('copied', files=copied.files, dirs=0, size=copied.size, path=target)
            raise refuse('busy', path=target)
        if busy:
            await pathing.guard_tree_async(target)
            if target_info is not None and target_info.is_dir != source_info.is_dir:
                raise refuse('not_a_dir' if source_info.is_dir else 'not_a_file', path=target)
        if source_info.is_dir:
            await _copy_tree(origin, target, copied)
        else:
            await _copy_file(origin, target, source_info.size, copied)
    return texts.text('copied', files=copied.files, dirs=copied.dirs, size=copied.size, path=target)


async def delete_file(path, recursive=None):
    """Файл или папка: папка — пустая, либо с `recursive=true`. После загрузки снимка «пути уже нет» — удалён."""
    deep = as_bool('recursive', recursive) if recursive is not None else False
    target = await pathing.canonical_async(path)
    if RESTARTED.get() and await textfile.link_info(target) is None:
        return texts.text('deleted_file', path=target)
    target = (await pathing.locate_async(path, pathing.EXISTING, 'path')).path
    await pathing.guard_tree_async(target)
    async with locked(target):
        found = await textfile.info(target)
        if found is None or not found.is_dir:
            await textfile.run(act_names.FS_FILE_DELETE_ACT_NAME, target)
            return texts.text('deleted_file', path=target)
        if not deep and await textfile.entries(target):
            raise refuse('dir_not_empty', path=target)
        await textfile.run(act_names.FS_DIR_DELETE_ACT_NAME, target, deep)
    return texts.text('deleted_dir', path=target)


PATH_RU = 'путь (относительный — от рабочей папки)'
PATH_EN = 'path (a relative one is taken from the working folder)'


def _expect():
    return argument('expect', 'штамп файла из read_file (stamp=true) или get_file_info: не совпал — файл не тронут',
                    'the file stamp from read_file (stamp=true) or get_file_info: a mismatch leaves the file untouched',
                    optional=True)


def _encoding():
    return argument('encoding', 'кодировка (не указана — как у файла; у нового — по настройкам)',
                    'encoding (when not given — as the file has; a new file — by the settings)', optional=True)


def _section():
    return argument('section', 'заголовок раздела (можно без # и номера; путь через « > »)',
                    'section heading (may go without # and numbering; a path through « > »)')


def descriptors():
    path = argument('path', PATH_RU, PATH_EN)
    return (
        tool(write_file, GROUP_WRITING, 'Перезаписать текстовый файл целиком (нет — создать, с недостающими '
             'папками пути). Существующий пишется в своей кодировке, с его BOM и переводами строк. Для правки куска '
             '— edit_file.',
             'Overwrite a whole text file (create it when missing, together with missing folders of the path). An '
             'existing file keeps its encoding, BOM and line breaks. To change a piece — edit_file.',
             (path, argument('text', 'новое содержимое (или content)', 'new content (or content)', optional=True),
              argument('content', 'или новое содержимое одним чанком: текстовым либо байтами UTF-8',
                       'or the new content as one chunk: a text chunk or UTF-8 bytes', optional=True, kind='chunks'),
              _expect(), _encoding(), format_argument()),
             reading=False, contract=RESTART),
        tool(create_file, GROUP_WRITING, 'Создать новый текстовый файл; уже существует — отказ.',
             'Create a new text file; refused when it exists.',
             (path, argument('text', 'содержимое', 'content'), _encoding()), reading=False, contract=RESTART),
        tool(append_to_file, GROUP_WRITING, 'Дописать строку в конец файла (журналы, списки).',
             'Append a line to the end of a file (logs, lists).',
             (path, argument('line', 'что дописать', 'what to append'), _expect(), _encoding()),
             reading=False, contract=ABORT),
        tool(edit_markdown_section, GROUP_WRITING, 'Заменить содержимое раздела markdown вместе с подразделами; '
             'заголовок остаётся, text — новое тело раздела. Похожий заголовок найдётся и будет назван.',
             'Replace the content of a markdown section with its subsections; the heading stays, text is the new '
             'body of the section. A similar heading is found and named.',
             (path, _section(), argument('text', 'новое тело раздела', 'new body of the section'), _expect(),
              _encoding()), reading=False, contract=RESTART),
        tool(append_markdown_section, GROUP_WRITING, 'Дописать в раздел markdown: текст без заголовка ложится в конец '
             'тела раздела до подразделов, текст с заголовком (новый подраздел) — в конец раздела.',
             'Append to a markdown section: text without a heading goes to the end of the section body before its '
             'subsections, text with a heading (a new subsection) — to the end of the section.',
             (path, _section(), argument('text', 'что дописать', 'what to append'), _expect(), _encoding()),
             reading=False, contract=ABORT),
        tool(create_directory, GROUP_WRITING, 'Создать папку со всеми недостающими родителями (как mkdir -p); уже '
             'есть — не ошибка.', 'Create a folder with all missing parents (like mkdir -p); an existing one is not '
             'an error.', (path,), reading=False, contract=RESTART),
        tool(move_file, GROUP_WRITING, 'Переместить или переименовать файл или папку; цель занята — отказ.',
             'Move or rename a file or a folder; refused when the target is taken.',
             (argument('source', 'что переместить', 'what to move'),
              argument('destination', 'новый путь', 'new path')), reading=False, contract=ABORT),
        tool(copy_file, GROUP_WRITING, 'Скопировать файл или папку со всем содержимым; отчёт — сколько скопировано.',
             'Copy a file or a folder with all its contents; the report says how much was copied.',
             (argument('source', 'что копировать', 'what to copy'), argument('destination', 'куда', 'where to'),
              argument('overwrite', 'цель занята: false — отказ, true — перезаписать',
                       'the target is taken: false — refuse, true — overwrite', optional=True, default=False)),
             reading=False, contract=RESTART, timeout=TIMEOUT_HEAVY),
        tool(delete_file, GROUP_WRITING, 'Удалить файл или папку; папку с содержимым — только с recursive=true.',
             'Delete a file or a folder; a folder with contents — only with recursive=true.',
             (path, argument('recursive', 'удалить папку с содержимым', 'delete a folder with its contents',
                             optional=True, default=False)), reading=False, contract=RESTART),
    )
