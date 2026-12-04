# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Бинарные публичные функции модуля работы с файлами (арх §8, «Бинарные»): для кода медиамодулей — файл в бинарный
чанк и обратно, правка диапазона, поиск сигнатуры, хеш, кодировка, заполненность. У каждой с вводом-выводом —
синхронная (долгая) и асинхронная форма; асинхронные — ядро и для тулов модуля (`tools/binary.py`, тела зовут их же).

Путь сравнивается строго (нечёткое попадание — только в тулах, арх §7): относительный — от рабочей папки, канонизация
`canonize_path`; файлы — затенёнными актами, лентовые точки и виртуальные диски ложатся так же, как реальные файлы. Ошибки —
исключениями (`OSError` мира, `ValueError` аргумента), тексты — по-английски.

Синхронная запись чанка читает его тело синхронной попыткой: тело не в памяти (холодный чанк) — `BlockingIOError`, для
такого есть асинхронная форма."""
import errno
import unicodedata
import zlib

from kernel.acts import names as act_names
from kernel.entities.chunks import BinaryChunk
from modules.files import feed, router, state, textio
from modules.files.public import api
from sync.threads import run_blocking

DIRECTIONS = ('forward', 'backward')


def canonical(path):
    """Путь кода модуля → канонический абсолютный (рендер `{{global.*}}`, база — рабочая папка)."""
    rendered, _clean = router.normalize(path)
    return api.canonize_path(api.working_dir(), rendered)


def _sync(name, *args):
    return state.CTX.kernel_get_act_atomic(name).run(*args).value


async def _async(name, *args):
    return (await state.CTX.kernel_get_act_atomic(act_names.async_twin(name)).run_async(*args)).value


async def _stream(name, *args):
    return (await state.CTX.kernel_get_act_atomic(name).run_async(*args)).value


def _check_size(path, size):
    limit = state.SETTINGS.binary.max_size
    if size > limit:
        raise OSError(errno.EFBIG, f'the file would be {size} bytes, above the {limit}-byte ceiling of rebuilding a '
                                   f'file in memory on an edit that changes its length', path)


def _named(path):
    _root, parts = api.split_path(path)
    return feed.chunk_identifier(parts[-1], path)


def _answer(detection):
    """`ContentTypeDetection` → `(подсказка | None, ((подсказка, расширения, анализатор), …), неоднозначно)`."""
    candidates = tuple((c.content_type, c.extensions, c.analyzer) for c in detection.candidates)
    return detection.content_type, candidates, detection.ambiguous


def _chunk_of(path, data, type_hint):
    identifier, extension = _named(path)
    return state.CTX.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=type_hint, extension=extension,
                                                                  identifier=identifier)


def _not_dir(path, found):
    if found.is_dir:
        raise IsADirectoryError(errno.EISDIR, 'Is a directory', path)


def _whole_body(chunk):
    data = chunk.try_read(0, chunk.size)
    if data is None:
        raise BlockingIOError(errno.EAGAIN, 'the chunk body is not in memory: use the _async form')
    return bytes(data)


# --- чтение в чанк ---

def read_binary_file_pf(path):
    """Синхронная форма: ленточная точка — копией чанка; виртуальный том — байтами (том и так в ОЗУ); настоящий файл —
    байтами в пределах `[binary].max_size` (двери «чанк из файла» без `async` нет: больше синхронно не поднять, не
    протащив файл в ОЗУ целиком — такой читает форма `_async`)."""
    target = canonical(path)
    found = _sync(act_names.FS_FILE_INFO_ACT_NAME, target)
    _not_dir(target, found)
    where = router.target_of(target)
    if where.place is not None:
        hit = _feed_chunk(where, target)
        if hit is not None:
            chunk, extension, identifier = hit
            detection = state.CTX.kernel_detect_content_type_or_ambiguity_non_atomic(chunk, extension)
            return state.CTX.kernel_copy_chunk_atomic(chunk, type_hint=detection.content_type, extension=extension,
                                                      identifier=identifier)
    return _typed_non_atomic(_untyped_chunk_non_atomic(target, found, where))


def _untyped_chunk_non_atomic(target, found, where):
    """Синхронно: файл → бинарный чанк без подсказки типа (байтами в пределах `[binary].max_size`)."""
    if where.volume is None and found.size > state.SETTINGS.binary.max_size:
        raise OSError(errno.EFBIG, f'the file is {found.size} bytes, above the {state.SETTINGS.binary.max_size}-byte '
                                   f'ceiling of the synchronous form: use read_binary_file_pf_async / '
                                   f'detect_binary_content_type_pf_async', target)
    data = _sync(act_names.FS_BINARY_READ_ACT_NAME, target, 0, found.size)
    return _chunk_of(target, data, None)


def _typed_non_atomic(chunk):
    """Тип — по самому чанку (анализаторы видят его шапку — сколько её держит ядро, `block_header_size`; 043 §7а),
    подсказка — копией на том же блоке (байты не копируются)."""
    detection = state.CTX.kernel_detect_content_type_or_ambiguity_non_atomic(chunk, chunk.extension)
    return _retyped(chunk, detection.content_type)


def _retyped(chunk, content_type):
    if content_type is None:
        return chunk
    return state.CTX.kernel_copy_chunk_atomic(chunk, type_hint=content_type)     # видимое имя — то же (ядро)


async def read_binary_file_pf_async(path):
    target = canonical(path)
    return await read_chunk(target, await _async(act_names.FS_FILE_INFO_ACT_NAME, target))


def _feed_chunk(where, path):
    """Бинарный чанк ленточной точки под путём → `(чанк, расширение, id)` либо `None` (текстовый — читается
    байтами)."""
    found = feed.require(where.place)
    identifier, extension = _named(path)
    return found.chunk, extension, identifier


async def read_chunk(target, found):
    """Ядро: канонический путь и его сведения → бинарный чанк с подсказкой типа по ручке менеджера (арх §7: не
    распознан или неоднозначен — без подсказки). Потолка размера нет: ленточная точка — уже чанк (копия на том же блоке,
    байты не копируются); виртуальный том и так в ОЗУ (байтами затенённых актов); настоящий файл — дверью ядра «чанк из
    файла» (тело поднимает менеджер блоков, температуру решает он; больше порога вечной холодности — ссылка на файл без
    копии). Гейты реального пути модуля — до двери: она читает мимо затенённых актов."""
    _not_dir(target, found)
    where = router.target_of(target)
    if where.place is not None:
        hit = _feed_chunk(where, target)
        if hit is not None:
            chunk, extension, identifier = hit
            detection = await state.CTX.kernel_detect_content_type_or_ambiguity_async(chunk, extension)
            return state.CTX.kernel_copy_chunk_atomic(chunk, type_hint=detection.content_type, extension=extension,
                                                      identifier=identifier)
    chunk = await _untyped_chunk(target, found, where)
    detection = await state.CTX.kernel_detect_content_type_or_ambiguity_async(chunk, chunk.extension)
    return _retyped(chunk, detection.content_type)


async def _untyped_chunk(target, found, where):
    """Файл → бинарный чанк без подсказки: виртуальный том — байтами (том и так в ОЗУ); настоящий файл — дверью ядра
    «чанк из файла» (большой — ссылкой без копии). Тип распознаётся уже по нему — анализаторы видят шапку чанка,
    сколько её держит ядро (`block_header_size`), а не свою пробу модуля (письмо GUI 03.11: docx → zip)."""
    if where.virtual:
        data = await _async(act_names.FS_BINARY_READ_ACT_NAME, target, 0, found.size)
        return _chunk_of(target, data, None)
    router.gate_real(where, False)
    identifier, extension = _named(target)
    return await state.CTX.kernel_create_binary_chunk_from_file_async(where.path, extension=extension,
                                                                     identifier=identifier)


# --- тип контента ---

def detect_binary_content_type_pf(path):
    """Синхронно: тип по шапке чанка файла (файл — байтами в пределах `[binary].max_size`, больше — форма `_async`)."""
    target = canonical(path)
    found = _sync(act_names.FS_FILE_INFO_ACT_NAME, target)
    _not_dir(target, found)
    where = router.target_of(target)
    if where.place is not None:
        hit = _feed_chunk(where, target)
        if hit is not None:
            return _answer(state.CTX.kernel_detect_content_type_or_ambiguity_non_atomic(hit[0], hit[1]))
    chunk = _untyped_chunk_non_atomic(target, found, where)
    return _answer(state.CTX.kernel_detect_content_type_or_ambiguity_non_atomic(chunk, chunk.extension))


async def detect_binary_content_type_pf_async(path):
    target = canonical(path)
    return _answer(await content_type(target, await _async(act_names.FS_FILE_INFO_ACT_NAME, target)))


async def content_type(target, found):
    """Ядро: файл → `ContentTypeDetection` ручкой менеджера по шапке чанка файла (публичная функция и утверждение)."""
    _not_dir(target, found)
    where = router.target_of(target)
    if where.place is not None:
        hit = _feed_chunk(where, target)
        if hit is not None:
            return await state.CTX.kernel_detect_content_type_or_ambiguity_async(hit[0], hit[1])
    chunk = await _untyped_chunk(target, found, where)
    return await state.CTX.kernel_detect_content_type_or_ambiguity_async(chunk, chunk.extension)


# --- запись чанка ---

#: Временный файл атомарной записи — рядом с целью (тот же носитель: переименование не пересекает устройства).
PARTIAL_SUFFIX = '.partial'


def _on_feed(target):
    """Цель — файл лентовой точки: тело чанка там заменяется целиком и так, временный файл стал бы лишним вложением."""
    return router.target_of(target).place is not None


def write_binary_file_pf(chunk, path, overwrite=False):
    """Чанк → файл атомарно (`_write_whole_sync`); тело чанка — синхронной попыткой."""
    _write_whole_sync(_whole_body(chunk), canonical(path), bool(overwrite))
    return None


async def write_binary_file_pf_async(chunk, path, overwrite=False, *, base=None):
    """Чанк → файл окнами. С base — новая запись по относительному пути без перенаправлений."""
    if base is None:
        await write_whole(chunk, canonical(path), bool(overwrite))
    else:
        if overwrite:
            raise ValueError('scoped writes must not replace existing files')
        await _write_scoped(chunk, base, path)
    return None


def _scoped_path(base, path):
    """Сверить закреплённую базу и относительную цель с каноническим адресом файлового модуля."""
    root, parts = api.split_path(unicodedata.normalize('NFC', base))
    subroot, subparts = api.split_path(unicodedata.normalize('NFC', path))
    if not root or subroot or any(part in ('', '.', '..') for part in subparts) or '{{' in base + path:
        raise ValueError('scoped file operations need an absolute base and a literal relative path')
    expected = api.join_path(root, [part for part in parts if part] + subparts)
    if api.canonize_path(base, path) != expected:
        raise PermissionError(errno.EACCES, 'the scoped path was redirected', expected)
    return expected


async def companion_file_plan(source, suffix, names, max_size):
    """Запрошенные файлы в соседней папке с суффиксом: имя → (точный путь, размер). Чтение требует своих прав."""
    return await run_blocking(_companion_file_plan, source, suffix, names, max_size, sanity=state.alive)


def _companion_file_plan(source, suffix, names, max_size):
    root, parts = api.split_path(source)
    if not root or not parts or not suffix.startswith('_') or not suffix[1:].isalnum():
        return {}
    parent = api.join_path(root, parts[:-1])
    folder = parts[-1].rsplit('.', 1)[0] + suffix
    result = {}
    for name in names:
        if not name.startswith(folder + '/'):
            continue
        try:
            target = _scoped_path(parent, name)
            found = _sync(act_names.FS_FILE_INFO_ACT_NAME, target)
        except (OSError, ValueError):
            continue
        if found.is_file and 0 < found.size <= max_size:
            result[name] = (target, found.size)
    return result


async def _write_scoped(chunk, base, path):
    target = _scoped_path(base, path)
    pending = path + PARTIAL_SUFFIX
    partial = _scoped_path(base, pending)
    if _on_feed(target):
        raise ValueError('scoped destination must be a directory on a file volume')
    await _async(act_names.FS_BINARY_WRITE_ACT_NAME, target, b'', False)
    owns_partial = False
    try:
        _scoped_path(base, path)
        _scoped_path(base, pending)
        if router.target_of(partial).volume is not None:
            # Потоковых талонов на томе нет, а ссылок том не поддерживает.
            await _async(act_names.FS_BINARY_WRITE_ACT_NAME, partial, b'', False)
            owns_partial = True
            written = await write_chunk(chunk, partial)
        else:
            talon = await _stream(act_names.FS_BINARY_STREAM_WRITE_BEGIN_ACT_NAME, partial, False)
            owns_partial = True
            try:
                written = await _write_to_talon(talon, chunk.read_async, chunk.size)
            finally:
                await _stream(act_names.FS_BINARY_STREAM_WRITE_FINISH_ACT_NAME, talon)
        if written != chunk.size:
            raise OSError(errno.EIO, 'incomplete attachment body', target)
        await _async(act_names.FS_FILE_RENAME_ACT_NAME, _scoped_path(base, pending), _scoped_path(base, path))
    except BaseException:
        try:
            if owns_partial:
                await _discard(_scoped_path(base, pending))
        finally:
            await _discard(_scoped_path(base, path))
        raise


def _write_whole_sync(body, target, overwrite):
    """Синхронный двойник `write_whole`."""
    if _on_feed(target):
        _sync(act_names.FS_BINARY_WRITE_ACT_NAME, target, body, overwrite)
        return
    partial = target + PARTIAL_SUFFIX
    if not overwrite:
        _sync(act_names.FS_BINARY_WRITE_ACT_NAME, target, b'', False)
    try:
        _sync(act_names.FS_BINARY_WRITE_ACT_NAME, partial, body, True)
        _sync(act_names.FS_FILE_RENAME_ACT_NAME, partial, target)
    except BaseException:
        _discard_sync(partial)
        if not overwrite:
            _discard_sync(target)
        raise


async def write_whole(chunk, target, overwrite):
    """Тело чанка в файл атомарно (ТЗ `TZ_files_one_door.md` §3.5; перенесено из модуля архивов): окнами во
    временный файл рядом (`<имя>.partial`) и переименованием на место — прерванная запись не оставит половину файла
    под настоящим именем. `overwrite=False` — имя сначала занимается исключительным созданием пустого файла: файл есть
    — `FileExistsError`, и между проверкой и записью чужой файл не появится; не дописали — занятое имя убирается.
    Недостающие папки пути создаёт акт записи (настройка `[write].create_parents`). Лентовая точка — запись как есть."""
    if _on_feed(target):
        await write_chunk(chunk, target, overwrite=overwrite)
        return
    partial = target + PARTIAL_SUFFIX
    if not overwrite:
        await _async(act_names.FS_BINARY_WRITE_ACT_NAME, target, b'', False)
    try:
        await write_chunk(chunk, partial)
        await _async(act_names.FS_FILE_RENAME_ACT_NAME, partial, target)
    except BaseException:
        await _discard(partial)
        if not overwrite:
            await _discard(target)
        raise


def _discard_sync(path):
    """Убрать свой недописанный файл; его уже нет — нечего убирать."""
    try:
        _sync(act_names.FS_FILE_DELETE_ACT_NAME, path)
    except FileNotFoundError:
        pass


async def _discard(path):
    try:
        await _async(act_names.FS_FILE_DELETE_ACT_NAME, path)
    except FileNotFoundError:
        pass


# --- папка ---

def create_directory_pf(path):
    """Папка со всеми недостающими родителями (как `mkdir -p`); есть — не ошибка; файл на месте — ошибка ОС."""
    _sync(act_names.FS_DIR_CREATE_ACT_NAME, canonical(path), True)
    return None


async def create_directory_pf_async(path, *, base=None):
    if base is None:
        await _async(act_names.FS_DIR_CREATE_ACT_NAME, canonical(path), True)
    else:
        directory = _scoped_path(base, path)
        try:
            await _async(act_names.FS_DIR_CREATE_ACT_NAME, directory, False)
        except FileExistsError:
            if not (await _async(act_names.FS_FILE_INFO_ACT_NAME, _scoped_path(base, path))).is_dir:
                raise
    return None


async def _write_to_talon(talon, read, size):
    window = state.SETTINGS.feed_io.window_bytes
    offset = 0
    while offset < size:
        piece = bytes(await read(offset, min(window, size - offset)))
        if not piece:
            break
        count = await _stream(act_names.FS_BINARY_STREAM_WRITE_NEXT_ACT_NAME, talon, piece)
        offset += count
        if count != len(piece):
            break
    return offset


async def write_stream(target, read, size, *, overwrite=True, append=False):
    """Ядро записи: тело из `read(offset, length)` в файл окнами `[feed_io].window_bytes`. Первое окно — перезаписью
    (без `overwrite` — исключающим созданием: файл есть — `FileExistsError`) либо дописыванием при `append`, дальше —
    дописыванием: гигабайты не поднимаются в память. → записано байт."""
    window = state.SETTINGS.feed_io.window_bytes
    if _on_feed(target) and not append:
        talon = await _stream(act_names.FS_BINARY_STREAM_WRITE_BEGIN_ACT_NAME, target, overwrite)
        written = await _write_to_talon(talon, read, size)
        await _stream(act_names.FS_BINARY_STREAM_WRITE_FINISH_ACT_NAME, talon)
        return written
    offset = 0
    while True:
        piece = bytes(await read(offset, min(window, size - offset))) if offset < size else b''
        if offset == 0 and not append:
            await _async(act_names.FS_BINARY_WRITE_ACT_NAME, target, piece, overwrite)
        elif piece:
            await _async(act_names.FS_BINARY_APPEND_ACT_NAME, target, piece)
        offset += len(piece)
        if not piece or offset >= size:
            return offset


async def write_chunk(chunk, target, *, overwrite=True, append=False):
    """Тело чанка в файл (`write_stream`)."""
    return await write_stream(target, chunk.read_async, chunk.size, overwrite=overwrite, append=append)


def append_binary_file_pf(chunk, path):
    target = canonical(path)
    _sync(act_names.FS_BINARY_APPEND_ACT_NAME, target, _whole_body(chunk))
    return None


async def append_binary_file_pf_async(chunk, path):
    await write_chunk(chunk, canonical(path), append=True)
    return None


# --- правка диапазона ---

def _span(found, offset, length, chunk_size, path):
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError(f'offset must be an integer >= 0, got {offset!r}')
    span = chunk_size if length is None else length
    if isinstance(span, bool) or not isinstance(span, int) or span < 0:
        raise ValueError(f'length must be an integer >= 0, got {length!r}')
    if offset + span > found.size:
        raise ValueError(f'bytes {offset}+{span} are past the end of {path} ({found.size} bytes)')
    return span


def edit_binary_file_pf(chunk, path, offset, length=None):
    target = canonical(path)
    found = _sync(act_names.FS_FILE_INFO_ACT_NAME, target)
    _not_dir(target, found)
    span = _span(found, offset, length, chunk.size, target)
    body = _whole_body(chunk)
    if span == chunk.size:
        _sync(act_names.FS_BINARY_PATCH_ACT_NAME, target, offset, body)
        return None
    _check_size(target, found.size - span + chunk.size)
    head = _sync(act_names.FS_BINARY_READ_ACT_NAME, target, 0, offset)
    tail = _sync(act_names.FS_BINARY_READ_ACT_NAME, target, offset + span, found.size - offset - span)
    _sync(act_names.FS_BINARY_WRITE_ACT_NAME, target, bytes(head) + body + bytes(tail), True)
    return None


async def edit_binary_file_pf_async(chunk, path, offset, length=None):
    target = canonical(path)
    await edit_chunk(chunk, target, await _async(act_names.FS_FILE_INFO_ACT_NAME, target), offset, length)
    return None


async def edit_chunk(chunk, target, found, offset, length):
    """Ядро: длины равны — запись окнами на месте; иначе файл собирается заново в памяти (голова + чанк + хвост) в
    пределах `[binary].max_size` — потолка пересборки при правке."""
    _not_dir(target, found)
    span = _span(found, offset, length, chunk.size, target)
    if span == chunk.size:
        window = state.SETTINGS.feed_io.window_bytes
        for position in range(0, chunk.size, window):
            piece = bytes(await chunk.read_async(position, min(window, chunk.size - position)))
            await _async(act_names.FS_BINARY_PATCH_ACT_NAME, target, offset + position, piece)
        return
    _check_size(target, found.size - span + chunk.size)
    head = await _async(act_names.FS_BINARY_READ_ACT_NAME, target, 0, offset)
    tail = await _async(act_names.FS_BINARY_READ_ACT_NAME, target, offset + span, found.size - offset - span)
    body = bytes(await chunk.read_async(0, chunk.size))
    await _async(act_names.FS_FILE_WRITE_ACT_NAME, target, bytes(head) + body + bytes(tail), True)


# --- поиск, хеш, кодировка, заполненность ---

def _scan_args(found, signature, max_hits, direction, start_offset, mask):
    if not isinstance(signature, (bytes, bytearray)) or not signature:
        raise ValueError('signature must be non-empty bytes')
    if direction not in DIRECTIONS:
        raise ValueError(f'direction must be one of {DIRECTIONS}, got {direction!r}')
    forward = direction == 'forward'
    start = start_offset if forward else found.size - len(signature) - start_offset
    return bytes(signature), max_hits, forward, start, None if mask is None else bytes(mask)


def search_binary_file_pf(path, signature, max_hits=1, direction='forward', start_offset=0, mask=None):
    target = canonical(path)
    found = _sync(act_names.FS_FILE_INFO_ACT_NAME, target)
    _not_dir(target, found)
    args = _scan_args(found, signature, max_hits, direction, start_offset, mask)
    if args[3] < 0 or args[3] > found.size:
        return []
    return list(_sync(act_names.FS_BINARY_SCAN_SIGNATURE_ACT_NAME, target, *args))


async def search_binary_file_pf_async(path, signature, max_hits=1, direction='forward', start_offset=0, mask=None):
    target = canonical(path)
    return await search(target, await _async(act_names.FS_FILE_INFO_ACT_NAME, target), signature, max_hits,
                        direction, start_offset, mask)


async def search(target, found, signature, max_hits, direction, start_offset, mask):
    """Ядро: позиции сигнатуры (маска — байт 0 не сравнивается); старт за пределами файла — пусто."""
    _not_dir(target, found)
    args = _scan_args(found, signature, max_hits, direction, start_offset, mask)
    if args[3] < 0 or args[3] > found.size:
        return []
    return list(await _async(act_names.FS_BINARY_SCAN_SIGNATURE_ACT_NAME, target, *args))


def _algorithm(algorithm):
    from modules.files.schema import HASH_ALGORITHMS
    chosen = str(algorithm).strip().casefold()
    if chosen not in HASH_ALGORITHMS:
        raise ValueError(f'algorithm must be one of {HASH_ALGORITHMS}, got {algorithm!r}')
    return chosen


def calculate_file_hash_pf(path, algorithm='sha256'):
    target = canonical(path)
    chosen = _algorithm(algorithm)
    found = _sync(act_names.FS_FILE_INFO_ACT_NAME, target)
    _not_dir(target, found)
    if chosen != 'crc32':
        return _sync(act_names.FS_BINARY_HASH_ACT_NAME, target, chosen)
    value = 0
    window = state.SETTINGS.feed_io.window_bytes
    for offset in range(0, found.size, window):
        value = zlib.crc32(_sync(act_names.FS_BINARY_READ_ACT_NAME, target, offset, window), value)
    return f'{value:08x}'


async def calculate_file_hash_pf_async(path, algorithm='sha256'):
    target = canonical(path)
    return await file_hash(target, await _async(act_names.FS_FILE_INFO_ACT_NAME, target), algorithm)


async def file_hash(target, found, algorithm):
    """Ядро: хеш любого размера (crc32 — окнами здесь, остальные — актом `fs.binary.hash` кусками внутри)."""
    chosen = _algorithm(algorithm)
    _not_dir(target, found)
    if chosen != 'crc32':
        return await _async(act_names.FS_BINARY_HASH_ACT_NAME, target, chosen)
    value = 0
    window = state.SETTINGS.feed_io.window_bytes
    for offset in range(0, found.size, window):
        value = zlib.crc32(await _async(act_names.FS_BINARY_READ_ACT_NAME, target, offset, window), value)
    return f'{value:08x}'


BINARY = 'binary'


def _encoding_of(sample):
    if textio.looks_binary(bytes(sample)[:state.SETTINGS.binary.probe_size]):
        return BINARY, None
    return textio.decode(bytes(sample)), True


def get_file_encoding_pf(path):
    target = canonical(path)
    found = _sync(act_names.FS_FILE_INFO_ACT_NAME, target)
    _not_dir(target, found)
    decoded, _text = _encoding_of(_sync(act_names.FS_BINARY_READ_ACT_NAME, target, 0,
                                        state.SETTINGS.encoding.sample_size))
    return decoded if decoded == BINARY else decoded.codec


async def get_file_encoding_pf_async(path):
    target = canonical(path)
    decoded = await encoding(target, await _async(act_names.FS_FILE_INFO_ACT_NAME, target))
    return decoded if decoded == BINARY else decoded.codec


async def encoding(target, found):
    """Ядро: `Decoded` образца либо `'binary'`."""
    _not_dir(target, found)
    decoded, _text = _encoding_of(await _async(act_names.FS_BINARY_READ_ACT_NAME, target, 0,
                                               state.SETTINGS.encoding.sample_size))
    return decoded


def _byte(byte_value):
    if isinstance(byte_value, bool) or not isinstance(byte_value, int) or not 0 <= byte_value <= 255:
        raise ValueError(f'byte_value must be 0–255, got {byte_value!r}')
    return byte_value


def check_binary_filled_pf(path, byte_value=0):
    target = canonical(path)
    _not_dir(target, _sync(act_names.FS_FILE_INFO_ACT_NAME, target))
    return bool(_sync(act_names.FS_BINARY_CHECK_FILLED_ACT_NAME, target, _byte(byte_value)))


async def check_binary_filled_pf_async(path, byte_value=0):
    target = canonical(path)
    _not_dir(target, await _async(act_names.FS_FILE_INFO_ACT_NAME, target))
    return bool(await _async(act_names.FS_BINARY_CHECK_FILLED_ACT_NAME, target, _byte(byte_value)))


#: Имя → (функция, описание, асинхронная ли) — `main.py` регистрирует по этому перечню.
FUNCTIONS = (
    ('read_binary_file_pf', read_binary_file_pf, 'файл → бинарный чанк (path) — долгая синхронная', False),
    ('read_binary_file_pf_async', read_binary_file_pf_async, 'файл → бинарный чанк (path)', True),
    ('companion_file_plan', companion_file_plan, 'Литеральные файлы в соседней папке с суффиксом '
     '(source, suffix, names, max_size) → {name: (path, size)}; прав чтения не выдаёт', True),
    ('write_binary_file_pf', write_binary_file_pf, 'чанк → файл атомарно: временный файл рядом и переименование '
     '(chunk, path, overwrite=False); тело чанка — синхронной попыткой (холодное — BlockingIOError)', False),
    ('write_binary_file_pf_async', write_binary_file_pf_async, 'чанк → файл атомарно окнами: временный файл рядом и '
     'переименование (chunk, path, overwrite=False, *, base=None); с base — относительный путь без перенаправлений', True),
    ('create_directory_pf', create_directory_pf, 'папка со всеми недостающими родителями (path); есть — не ошибка',
     False),
    ('create_directory_pf_async', create_directory_pf_async, 'папка (path, *, base=None); с base — относительный '
     'путь без перенаправлений, база уже существует; есть — не ошибка', True),
    ('append_binary_file_pf', append_binary_file_pf, 'дописать чанк в конец файла (chunk, path)', False),
    ('append_binary_file_pf_async', append_binary_file_pf_async, 'дописать чанк в конец файла окнами (chunk, path)',
     True),
    ('edit_binary_file_pf', edit_binary_file_pf, 'заменить length байт с offset телом чанка (chunk, path, offset, '
     'length=None)', False),
    ('edit_binary_file_pf_async', edit_binary_file_pf_async, 'заменить length байт с offset телом чанка (chunk, '
     'path, offset, length=None)', True),
    ('search_binary_file_pf', search_binary_file_pf, 'позиции сигнатуры (path, signature: bytes, max_hits=1, '
     'direction="forward", start_offset=0, mask: bytes|None — байт 0 не сравнивается)', False),
    ('search_binary_file_pf_async', search_binary_file_pf_async, 'позиции сигнатуры (как search_binary_file_pf)',
     True),
    ('calculate_file_hash_pf', calculate_file_hash_pf, 'хеш файла (path, algorithm="sha256") → hex', False),
    ('calculate_file_hash_pf_async', calculate_file_hash_pf_async, 'хеш файла (path, algorithm="sha256") → hex', True),
    ('get_file_encoding_pf', get_file_encoding_pf, 'кодировка файла по образцу (path) → имя кодека или "binary"',
     False),
    ('get_file_encoding_pf_async', get_file_encoding_pf_async, 'кодировка файла по образцу (path) → имя кодека или '
     '"binary"', True),
    ('detect_binary_content_type_pf', detect_binary_content_type_pf, 'тип контента по шапке файла (path) → '
     '(подсказка | None, кандидаты (подсказка, расширения, анализатор), неоднозначно) — ручка менеджера 043 §7а; '
     'синхронно отвечающие анализаторы', False),
    ('detect_binary_content_type_pf_async', detect_binary_content_type_pf_async, 'тип контента по шапке файла '
     '(path) → (подсказка | None, кандидаты, неоднозначно) — все анализаторы распознавания', True),
    ('check_binary_filled_pf', check_binary_filled_pf, 'все байты файла равны byte_value (path, byte_value=0)', False),
    ('check_binary_filled_pf_async', check_binary_filled_pf_async, 'все байты файла равны byte_value (path, '
     'byte_value=0)', True),
)
