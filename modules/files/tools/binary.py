# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Бинарные тулы (арх §7, группа `binary`): `read_binary_file` (файл → бинарный чанк), `write_binary_file`,
`create_binary_file`, `append_binary_file`, `edit_binary_file` (чанк → файл), `search_binary_file` (позиции
сигнатуры с маской), `check_binary_filled`.

Тело файла и чанка ходит окнами (`textfile.write_stream`): гигабайты не поднимаются в память. Пишущие по канону —
без ответа (void); отказы — текстом. Тип содержимого модуль файлов не распознаёт (типы — дело контент-модулей,
`modules` §10): подсказка типа у прочитанного чанка пуста, имя и расширение — из имени файла."""
from kernel.acts import names as act_names
from kernel.entities.chunks import BinaryChunk
from modules.files import state, texts
from modules.files.public import binary
from modules.files.tools import paths as pathing
from modules.files.tools import textfile
from modules.files.tools.common import (ABORT, GROUP_BINARY, RESTART, TIMEOUT_HEAVY, argument, as_choice, as_int,
                                        context_argument, joined, locked, refuse, tool)

DIRECTIONS = binary.DIRECTIONS
HEX_DIGITS = frozenset('0123456789abcdefABCDEF')


def _one_chunk(content):
    """Аргумент `content` вида `chunks` → единственный бинарный чанк либо отказ."""
    chunks = tuple(content or ())
    if len(chunks) != 1 or not isinstance(chunks[0], BinaryChunk):
        raise refuse('one_binary_chunk', count=len(chunks))
    return chunks[0]


def _hex(text):
    clean = ''.join(str(text).split())
    if not clean or len(clean) % 2 or any(char not in HEX_DIGITS for char in clean):
        raise refuse('bad_hex', value=text)
    return bytes.fromhex(clean)


def _mask(text, length):
    """Номера байт сигнатуры через «;», которые не сравниваются → маска (0 — безразличный байт)."""
    if text is None or not str(text).strip():
        return None
    mask = bytearray(b'\x01' * length)
    for piece in str(text).split(';'):
        if piece.strip():
            mask[as_int('mask', piece, low=0, high=length - 1)] = 0
    return bytes(mask)


async def _file(path, mode):
    located = await pathing.locate_async(path, mode, 'path')
    found = await textfile.info(located.path)
    if found.is_dir:
        raise refuse('not_a_file', path=located.path)
    return located, found


async def read_binary_file(path, context=None):
    located, found = await _file(path, pathing.READ)
    chunk = await binary.read_chunk(located.path, found)
    return (located.note, chunk) if located.note else chunk


async def write_binary_file(path, content, expect=None):
    """Тело чанка в файл целиком (папки пути, которых нет, — создаются); ответ — квитанция текстом: путь и байты."""
    chunk = _one_chunk(content)
    located = await pathing.locate_async(path, pathing.NEW_WITH_PARENTS, 'path')
    target = located.path
    async with locked(target):
        await textfile.make_parent(located)
        found = await textfile.info(target)
        textfile.check_expect(target, found, expect)
        if found is not None and found.is_dir:
            raise refuse('not_a_file', path=target)
        await binary.write_chunk(chunk, target)
    return joined(textfile.parent_note(located), texts.text('written_binary', path=target, size=chunk.size))


async def create_binary_file(path, content):
    chunk = _one_chunk(content)
    target = (await pathing.locate_async(path, pathing.NEW, 'path')).path
    async with locked(target):
        if await textfile.link_info(target) is not None:
            raise refuse('exists', path=target)
        try:
            await binary.write_chunk(chunk, target, overwrite=False)
        except FileExistsError:
            raise refuse('exists', path=target) from None
    return None


async def append_binary_file(path, content, expect=None):
    chunk = _one_chunk(content)
    target = (await pathing.locate_async(path, pathing.EXISTING, 'path')).path
    async with locked(target):
        found = await textfile.info(target)
        if found.is_dir:
            raise refuse('not_a_file', path=target)
        textfile.check_expect(target, found, expect)
        await binary.write_chunk(chunk, target, append=True)
    return None


async def edit_binary_file(path, offset, content, length=None, expect=None):
    """Заменить `length` байт с `offset` телом чанка (длины равны — на месте, иначе файл собирается заново)."""
    chunk = _one_chunk(content)
    start = as_int('offset', offset, low=0)
    span = as_int('length', length, low=0) if length is not None else chunk.size
    target = (await pathing.locate_async(path, pathing.EXISTING, 'path')).path
    async with locked(target):
        found = await textfile.info(target)
        if found.is_dir:
            raise refuse('not_a_file', path=target)
        textfile.check_expect(target, found, expect)
        if start + span > found.size:
            raise refuse('beyond_end', path=target, offset=start, length=span, size=found.size)
        total = found.size - span + chunk.size
        if span != chunk.size and total > state.SETTINGS.binary.max_size:
            raise refuse('binary_resize_too_large', path=target, size=total, limit=state.SETTINGS.binary.max_size)
        await binary.edit_chunk(chunk, target, found, start, span)
    return None


async def search_binary_file(path, signature, max_hits=None, direction=None, start_offset=None, mask=None,
                             context=None):
    wanted = _hex(signature)
    hits_limit = as_int('max_hits', max_hits if max_hits is not None else state.SETTINGS.binary.search_max_hits,
                        low=1)
    way = as_choice('direction', direction if direction is not None else 'forward', DIRECTIONS)
    offset = as_int('start_offset', start_offset, low=0) if start_offset is not None else 0
    ignore = _mask(mask, len(wanted))
    located, found = await _file(path, pathing.READ)
    positions = await binary.search(located.path, found, wanted, hits_limit, way, offset, ignore)
    if not positions:
        return joined(located.note, texts.text('binary_none', path=located.path))
    shown = ', '.join(f'{position} (0x{position:x})' for position in positions)
    return joined(located.note, texts.text('binary_hits', path=located.path, count=len(positions), positions=shown))


async def check_binary_filled(path, byte_value=None):
    value = as_int('byte_value', byte_value if byte_value is not None else 0, low=0, high=255)
    located, found = await _file(path, pathing.READ)
    filled = await textfile.run(act_names.FS_BINARY_CHECK_FILLED_ACT_NAME, located.path, value)
    return joined(located.note, texts.text('filled_yes' if filled else 'filled_no', path=located.path, value=value,
                                           size=found.size))


PATH_RU = 'путь (относительный — от рабочей папки)'
PATH_EN = 'path (a relative one is taken from the working folder)'


def _content(ru, en):
    return argument('content', ru + ' — один бинарный чанк (вложение)', en + ' — one binary chunk (an attachment)',
                    kind='chunks')


def _expect():
    return argument('expect', 'штамп файла из get_file_info: не совпал — файл не тронут',
                    'the file stamp from get_file_info: a mismatch leaves the file untouched', optional=True)


def descriptors():
    path = argument('path', PATH_RU, PATH_EN)
    return (
        tool(read_binary_file, GROUP_BINARY, 'Прочитать файл любого типа во вложение (бинарный чанк) — картинку, '
             'архив, документ; слишком большой — работай с ним путём.', 'Read a file of any type into an attachment '
             '(a binary chunk) — an image, an archive, a document; a too big one — work with it by path.',
             (path, context_argument()), reading=True, contract=RESTART),
        tool(write_binary_file, GROUP_BINARY, 'Записать вложение в файл: создать (с недостающими папками пути) или '
             'перезаписать. Ответ — путь и число записанных байт.',
             'Write an attachment to a file: create it (together with missing folders of the path) or overwrite. '
             'The answer is the path and the number of bytes written.',
             (path, _content('что писать', 'what to write'), _expect()), reading=False, contract=RESTART),
        tool(create_binary_file, GROUP_BINARY, 'Записать вложение в новый файл; уже существует — отказ.',
             'Write an attachment to a new file; refused when it exists.',
             (path, _content('что писать', 'what to write')), reading=False, contract=RESTART),
        tool(append_binary_file, GROUP_BINARY, 'Дописать вложение в конец файла.', 'Append an attachment to the end '
             'of a file.', (path, _content('что дописать', 'what to append'), _expect()), reading=False,
             contract=ABORT),
        tool(edit_binary_file, GROUP_BINARY, 'Заменить length байт с offset телом вложения (length по умолчанию — '
             'длина вложения).', 'Replace length bytes at offset with the body of an attachment (length defaults '
             'to the attachment length).',
             (path, argument('offset', 'с какого байта (с нуля)', 'from which byte (from zero)'),
              _content('чем заменить', 'what to put'),
              argument('length', 'сколько байт заменить', 'how many bytes to replace', optional=True), _expect()),
             reading=False, contract=RESTART),
        tool(search_binary_file, GROUP_BINARY, 'Найти последовательность байт в файле: позиции вхождений; '
             'направление, отступ, маска безразличных байт.', 'Find a byte sequence in a file: positions of the '
             'occurrences; direction, offset, a mask of ignored bytes.',
             (path, argument('signature', 'байты в hex, два знака на байт (например 89504e47)',
                             'bytes in hex, two characters per byte (e.g. 89504e47)'),
              argument('max_hits', 'не больше вхождений', 'at most occurrences', optional=True,
                       default=state.SETTINGS.binary.search_max_hits),
              argument('direction', 'forward или backward', 'forward or backward', optional=True, default='forward'),
              argument('start_offset', 'отступ: от начала при forward, от конца при backward',
                       'offset: from the start for forward, from the end for backward', optional=True, default=0),
              argument('mask', 'номера байт сигнатуры через «;» (с нуля), которые не сравниваются',
                       'indexes of signature bytes, «;»-separated (from zero), not compared', optional=True),
              context_argument()), reading=True, contract=RESTART, timeout=TIMEOUT_HEAVY),
        tool(check_binary_filled, GROUP_BINARY, 'Проверить, что все байты файла равны byte_value (например, пустой '
             'образ из нулей).', 'Check that every byte of a file equals byte_value (e.g. an empty image of zeros).',
             (path, argument('byte_value', 'значение 0–255', 'value 0–255', optional=True, default=0)),
             reading=True, contract=RESTART),
    )
