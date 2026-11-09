# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Текстовые файлы для тулов (арх §7): чтение актами в байты → текст по канону кодировок (`textio`), номера строк
подписью слева (`   12→текст`), штамп `mtime:size` для записи «только если файл ещё такой».

Файл — только асинхронными двойниками актов `fs.*` (затенены модулем: лентовые точки и диски ложатся так же, как
реальные файлы). Целиком в память поднимается не больше `[tools].text_max_size`."""
import hashlib

from kernel.acts import names as act_names
from modules.files import feed, router, state, texts, textio
from modules.files.tools.common import Refusal, refuse

#: Подпись номера строки (арх §7: `   12→текст`): номер выровнен вправо в ширину самого длинного номера, не уже 4.
NUMBER_ARROW = '→'
NUMBER_WIDTH = 4


def _act(name):
    return state.CTX.kernel_get_act_atomic(act_names.async_twin(name))


async def run(name, *args):
    """Асинхронный двойник акта `fs.*` по имени синхронного → значение (ответ мира — исключением `OSError`)."""
    return (await _act(name).run_async(*args)).value


async def info(path):
    """`FileInfo` либо `None` (нет такого)."""
    try:
        return (await _act(act_names.FS_FILE_INFO_ACT_NAME).run_async(path)).value
    except (FileNotFoundError, NotADirectoryError):
        return None


async def entries(path):
    """Записи папки `DirEntry` асинхронным двойником акта (большие папки не держат цикл событий)."""
    return (await _act(act_names.FS_DIR_LIST_ACT_NAME).run_async(path)).value


async def read_bytes(path):
    """Файл целиком (не больше `[tools].text_max_size`); папка — отказ «это папка»."""
    found = await info(path)
    if found is None:
        raise FileNotFoundError(2, 'No such file or directory', path)
    if found.is_dir:
        raise refuse('not_a_file', path=path)
    limit = state.SETTINGS.tools.text_max_size
    if found.size > limit:
        raise refuse('too_large', path=path, size=found.size, limit=limit)
    return (await _act(act_names.FS_FILE_READ_ACT_NAME).run_async(path)).value, found


async def read_window(path, offset, length):
    return (await _act(act_names.FS_BINARY_READ_ACT_NAME).run_async(path, offset, length)).value


async def write_bytes(path, data, overwrite=True):
    return (await _act(act_names.FS_FILE_WRITE_ACT_NAME).run_async(path, data, overwrite)).value


async def append_bytes(path, data):
    return (await _act(act_names.FS_FILE_APPEND_ACT_NAME).run_async(path, data)).value


async def link_info(path):
    """Имя без разыменования ссылок: `LinkInfo` либо `None` — имени нет (занятость цели, висячие ссылки тоже)."""
    return (await _act(act_names.FS_FILE_LINK_INFO_ACT_NAME).run_async(path)).value


def check_encoding(encoding):
    """Аргумент `encoding` от агента → то же значение или отказ «такой кодировки нет»."""
    if encoding is None or not str(encoding).strip():
        return None
    try:
        textio.resolve_codec(str(encoding).strip())
    except textio.EncodingError:
        raise refuse('bad_encoding', value=encoding) from None
    return str(encoding).strip()


async def read_text(path, encoding=None, *, for_modify=False):
    """Текстовый файл → (`Decoded`, `FileInfo`); бинарный без явной кодировки — отказ с советом бинарных тулов."""
    data, found = await read_bytes(path)
    encoding = check_encoding(encoding)
    if encoding is None and textio.looks_binary(data[:state.SETTINGS.binary.probe_size]):
        raise Refusal(texts.text('binary_file', path=path), {'not_text': True})
    settings = state.SETTINGS.encoding
    detect = settings.auto_detect_modify if for_modify else settings.auto_detect_read
    return textio.decode(data, encoding, detect=detect), found


async def file_format(path, encoding, found):
    """Вид существующего файла для перезаписи «в его кодировке» (арх §7, канон кодировок): `Decoded` по образцу
    `[encoding].sample_size` — кодек, BOM, стиль переводов строк; кодировка агента — без детекта."""
    sample = await read_window(path, 0, min(found.size, state.SETTINGS.encoding.sample_size))
    return textio.decode(sample, check_encoding(encoding))


def encoded(text, decoded=None, encoding=None):
    """Текст агента → (байты, кодек): как у файла (`decoded`) либо как у нового файла; знак не в кодировке — отказ."""
    encoding = check_encoding(encoding)
    if decoded is None:
        codec, _bom = textio.resolve_codec(encoding or state.SETTINGS.encoding.write_new)
    else:
        codec = decoded.codec
    missing = textio.unencodable(text, codec)
    if missing is not None:
        raise refuse('unencodable', line=missing[0], char=missing[1], codec=codec)
    data = textio.encode_like(text, decoded) if decoded is not None else textio.encode_new(text, encoding)
    return data, codec


def check_expect(path, found, expect):
    """Запись «только если файл ещё такой» (арх §7 `expect`): штамп не совпал — отказ `changed` с текущим штампом.
    Зовётся под замком файла — между сверкой и записью окна нет."""
    if expect is None:
        return
    wanted = str(expect).strip()
    if found is None:
        raise refuse('not_found', path=path)
    current = stamp(found, path)
    if wanted != current:
        raise Refusal(texts.text('changed', path=path, expect=wanted, stamp=current, size=found.size),
                      {'changed': True, 'stamp': current, 'size': found.size, 'modified': moment(found.modified)})


def moment(value):
    """Время из сведений о файле для ответа данными и текстом: ISO до секунд; неизвестно — `?`."""
    return value.isoformat(timespec='seconds') if value is not None else '?'


def stamp(found, path):
    """Штамп файла (арх §7 `expect`): время изменения в микросекундах и размер; у файла лентовой точки — ещё отпечаток
    чанка. Там «файл» — неизменяемый чанк сообщения, время у него — время сообщения, и перезапись той же длины его не
    меняет; каждая запись кладёт новый чанк, поэтому другой чанк — другой файл."""
    base = f'{int(found.modified.timestamp() * 1_000_000)}:{found.size}'
    version = _feed_version(path)
    return f'{base}:{version}' if version is not None else base


def _feed_version(path):
    """Отпечаток чанка файла лентовой точки или `None` — путь не в точке (или файла нет)."""
    _rendered, clean = router.normalize(path)
    place = feed.place_of(clean, path) if clean is not None else None
    if place is None or place.name is None:
        return None
    try:
        found = feed.find(place, feed.activity_of(place))
    except FileNotFoundError:
        return None
    if found is None:
        return None
    return hashlib.sha256(found.chunk.id.value.encode('utf-8')).hexdigest()[:12]


def newline_of(decoded):
    """Перевод строки в стиле файла; смешанный или нет ни одного — `\n`."""
    return textio.NEWLINE_TEXT.get(decoded.newline, textio.NEWLINE_TEXT[textio.LF])


def agent_lines(text, newline):
    """Текст агента строками для вставки: переводы строк в стиле файла, последняя строка — с переводом."""
    lines = split_lines(textio.convert_newlines(str(text), textio.LF))
    return [line.rstrip('\n') + newline for line in lines]


def split_lines(text):
    """Строки с их переводами строк (как в файле)."""
    return text.splitlines(keepends=True)


def snippet(lines, first, last):
    """Фрагмент вокруг правки (арх §7 «Отчёт пишущих тулов»): строки `first`..`last` (с нуля, включительно) и
    `[tools].edit_snippet_lines` строк вокруг, с номерами."""
    around = state.SETTINGS.tools.edit_snippet_lines
    start = max(0, first - around)
    stop = min(len(lines), last + 1 + around)
    return numbered(lines[start:stop], start + 1)


def numbered(lines, first_number, numbers=True):
    """Строки (без переводов строк) с подписью номера слева; `first_number` — номер первой с единицы."""
    clean = [line.rstrip('\r\n') for line in lines]
    if not numbers:
        return '\n'.join(clean)
    width = max(NUMBER_WIDTH, len(str(first_number + len(clean) - 1)))
    return '\n'.join(f'{first_number + index:>{width}}{NUMBER_ARROW}{line}' for index, line in enumerate(clean))


async def make_parent(located):
    """Недостающие папки нового пути (`NEW_WITH_PARENTS`) — одним актом со всеми промежуточными."""
    if located.make_parent is not None:
        await run(act_names.FS_DIR_CREATE_ACT_NAME, located.make_parent, True)


def parent_note(located):
    """Строка квитанции о созданной папке, иначе `None`."""
    if located.make_parent is None:
        return None
    if located.first_missing in (None, located.make_parent):
        return texts.text('parent_created', path=located.make_parent)
    return texts.text('parents_created', first=located.first_missing, last=located.make_parent)

