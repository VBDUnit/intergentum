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
import zlib

from kernel.acts import names as act_names
from kernel.entities.chunks import BinaryChunk
from modules.files import feed, router, state, textio
from modules.files.public import api

DIRECTIONS = ('forward', 'backward')


def canonical(path):
    """Путь кода модуля → канонический абсолютный (рендер `{{global.*}}`, база — рабочая папка)."""
    rendered, _clean = router.normalize(path)
    return api.canonize_path(api.working_dir(), rendered)


def _sync(name, *args):
    return state.CTX.kernel_get_act_atomic(name).run(*args).value


async def _async(name, *args):
    return (await state.CTX.kernel_get_act_atomic(act_names.async_twin(name)).run_async(*args)).value


def _check_size(path, size):
    limit = state.SETTINGS.binary.max_size
    if size > limit:
        raise OSError(errno.EFBIG, f'the file would be {size} bytes, above the {limit}-byte ceiling of rebuilding a '
                                   f'file in memory on an edit that changes its length', path)


def _named(path):
    _root, parts = api.split_path(path)
    return feed.chunk_identifier(parts[-1], path)


def _probe(head):
    """Шапка файла → бинарный чанк для ручки распознавания (анализаторы смотрят только на шапку: 043 §7а)."""
    return state.CTX.kernel_create_binary_chunk_from_bytes_atomic(bytes(head[:state.SETTINGS.binary.probe_size]))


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
    elif where.volume is None and found.size > state.SETTINGS.binary.max_size:
        raise OSError(errno.EFBIG, f'the file is {found.size} bytes, above the {state.SETTINGS.binary.max_size}-byte '
                                   f'ceiling of the synchronous form: read it with read_binary_file_pf_async', target)
    data = _sync(act_names.FS_BINARY_READ_ACT_NAME, target, 0, found.size)
    detection = state.CTX.kernel_detect_content_type_or_ambiguity_non_atomic(_probe(data), _named(target)[1])
    return _chunk_of(target, data, detection.content_type)


async def read_binary_file_pf_async(path):
    target = canonical(path)
    return await read_chunk(target, await _async(act_names.FS_FILE_INFO_ACT_NAME, target))


def _feed_chunk(where, path):
    """Бинарный чанк ленточной точки под путём → `(чанк, расширение, id)` либо `None` (текстовый — читается
    байтами)."""
    found = feed.find_in_feed(feed.activity_of(where.place), where.place.name, where.place.path)
    if found is None:
        raise FileNotFoundError(errno.ENOENT, 'No such file or directory', path)
    if not isinstance(found.chunk, BinaryChunk):
        return None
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
    if where.place is not None or where.volume is not None:
        data = await _async(act_names.FS_BINARY_READ_ACT_NAME, target, 0, found.size)
        detection = await state.CTX.kernel_detect_content_type_or_ambiguity_async(_probe(data), _named(target)[1])
        return _chunk_of(target, data, detection.content_type)
    router.gate_real(where, False)
    head = await _async(act_names.FS_BINARY_READ_ACT_NAME, target, 0, state.SETTINGS.binary.probe_size)
    identifier, extension = _named(target)
    detection = await state.CTX.kernel_detect_content_type_or_ambiguity_async(_probe(head), extension)
    return await state.CTX.kernel_create_binary_chunk_from_file_async(where.path, type_hint=detection.content_type,
                                                                     extension=extension, identifier=identifier)


# --- тип контента ---

def detect_binary_content_type_pf(path):
    target = canonical(path)
    _not_dir(target, _sync(act_names.FS_FILE_INFO_ACT_NAME, target))
    head = _sync(act_names.FS_BINARY_READ_ACT_NAME, target, 0, state.SETTINGS.binary.probe_size)
    return _answer(state.CTX.kernel_detect_content_type_or_ambiguity_non_atomic(_probe(head), _named(target)[1]))


async def detect_binary_content_type_pf_async(path):
    target = canonical(path)
    return _answer(await content_type(target, await _async(act_names.FS_FILE_INFO_ACT_NAME, target)))


async def content_type(target, found):
    """Ядро: шапка файла → `ContentTypeDetection` ручкой менеджера (публичная функция и утверждение)."""
    _not_dir(target, found)
    head = await _async(act_names.FS_BINARY_READ_ACT_NAME, target, 0, state.SETTINGS.binary.probe_size)
    return await state.CTX.kernel_detect_content_type_or_ambiguity_async(_probe(head), _named(target)[1])


# --- запись чанка ---

def write_binary_file_pf(chunk, path, overwrite=False):
    target = canonical(path)
    _sync(act_names.FS_BINARY_WRITE_ACT_NAME, target, _whole_body(chunk), bool(overwrite))
    return None


async def write_binary_file_pf_async(chunk, path, overwrite=False):
    await write_chunk(chunk, canonical(path), overwrite=bool(overwrite))
    return None


async def write_stream(target, read, size, *, overwrite=True, append=False):
    """Ядро записи: тело из `read(offset, length)` в файл окнами `[feed_io].window_bytes`. Первое окно — перезаписью
    (без `overwrite` — исключающим созданием: файл есть — `FileExistsError`) либо дописыванием при `append`, дальше —
    дописыванием: гигабайты не поднимаются в память. → записано байт."""
    window = state.SETTINGS.feed_io.window_bytes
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
    ('write_binary_file_pf', write_binary_file_pf, 'чанк → файл (chunk, path, overwrite=False); тело чанка — '
     'синхронной попыткой (холодное — BlockingIOError)', False),
    ('write_binary_file_pf_async', write_binary_file_pf_async, 'чанк → файл окнами (chunk, path, overwrite=False)',
     True),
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
