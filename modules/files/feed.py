# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Лентовые точки — вложения лент как файлы (арх §12 ветка 1; записка `design_feeds_as_files_virtualization.md`).

Исполняется ЦЕЛИКОМ в обёртке затеняющего акта (внутренняя среда): атомарные операции ядра над лентой, тело акта не
зовётся, внешний мир не затронут. Чья лента — из контекста действия: «своя» — активность на вершине стека (тело тула),
«эмиттер» — её эмиттер. Активности в контексте нет — точки для вызывающего не существует (не настоящий `/mnt`).

Файл — чанк сообщения (по умолчанию бинарный); имя — видимая форма чанка; каталогов внутри точки нет; список — каждый
раз сканирование ленты заново. Создание — новое сообщение с одним чанком; перезапись — новый чанк с тем же видимым
именем на месте прежнего; удаление — чанк убран, сообщение — только если чанков не осталось; перемещение между
точками одной ленты — мета сообщения (`on_write`), чанк не едет. Тело вложения читается диапазонами («прочитать M байт
с N» менеджера блоков): холодное остаётся холодным. Синхронный акт синхронно читает только то, что в ОЗУ; тело на
диске — «Resource temporarily unavailable» (асинхронный двойник прочтёт).

Ответы — стандартные исключения ОС (`os_errors`): вызывающий видит настоящую файловую систему."""
import dataclasses
import hashlib
import stat

from kernel.acts.results import DirEntry, FileInfo, LINK_KIND_DIR, LINK_KIND_FILE, LinkInfo
from kernel.activities.errors import ActivityNotFoundError, MessageGenerationMismatchError, MessageNotFoundError
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from modules.files import os_errors, state

#: Метка внешнего происхождения сообщения (пересылка ставит `import` по `auto_import_mark` тула): чтение такого
#: вложения поднимает флаг «внешний мир затронут» (арх §12, v26.53-dg — перенос происхождения).
IMPORT_KEY = 'import'
#: Расширение чанка файла без расширения (`Makefile`, `README`): поле обязательно у бинарного (арх 010 §6), а имя
#: вроде `bin` столкнуло бы `Makefile` с настоящим `Makefile.bin` (решение архитектора 22.10). В точке такой файл виден
#: и адресуется без расширения; имя с этим расширением явно — отказ.
MISSING_EXTENSION = '__missing_extension__'
#: Права файлов и папок точки для `fs.file.info` (как у `stat`): только чтение / чтение и запись.
FILE_MODE = {'ro': stat.S_IFREG | 0o444, 'rw': stat.S_IFREG | 0o644}
DIR_MODE = {'ro': stat.S_IFDIR | 0o555, 'rw': stat.S_IFDIR | 0o755}


@dataclasses.dataclass(frozen=True)
class Place:
    """Адрес внутри лентовой точки: точка, путь как написан, имя файла (`None` — сама папка точки)."""
    point: object
    path: str
    name: str | None


@dataclasses.dataclass(frozen=True)
class Found:
    """Найденный файл точки: лента, сообщение, позиция чанка в сообщении, чанк и поколение сообщения, прочитанное ДО
    его чанков (правка по найденному — «изменить, если не менялось»: сообщение могли поменять между поиском и правкой).
    """
    activity: object
    message: object
    index: int
    chunk: object
    generation: int


# --- разбор пути ---

def points():
    projection = state.PROJECTION.get()
    return state.POINTS if projection is None else projection


def place_of(clean, path):
    """`Place` по очищенному пути либо `None` — путь не в лентовой точке. Вложенных папок в точке нет."""
    for point in points():
        if clean == point.path:
            return Place(point, path, None)
        if clean.startswith(point.path + '/'):
            rest = clean[len(point.path) + 1:]
            if not rest:
                return Place(point, path, None)
            if '/' in rest:
                raise os_errors.not_found(path)
            return Place(point, path, rest)
    return None


def child_points(clean):
    """Точки, лежащие прямо в папке `clean` (для листинга `/mnt`): имена последних сегментов."""
    out = []
    for point in points():
        parent, _, last = point.path.rpartition('/')
        if (parent or '/') == clean:
            out.append(last)
    return out


def is_point_parent(clean):
    """Лежит ли хоть одна точка ниже папки `clean` (папка «существует» ради точек, даже если на диске её нет)."""
    prefix = clean.rstrip('/') + '/'
    return any(point.path.startswith(prefix) for point in points())


# --- чья лента ---

def _current_activity():
    for frame in reversed(state.CTX.kernel_get_action_context_atomic()):
        if frame.activity is not None:
            return frame.activity
    return None


def activity_of(place):
    """Лента точки для вызывающего; нет — `FileNotFoundError` (точки для него не существует)."""
    current = _current_activity()
    if current is None:
        raise os_errors.not_found(place.path)
    if place.point.activity == 'current':
        return current
    try:
        emitter = state.CTX.kernel_get_emitter_atomic(current)
    except ActivityNotFoundError:
        raise os_errors.not_found(place.path) from None
    if emitter is None:
        raise os_errors.not_found(place.path)
    return emitter


def _messages(activity, path):
    try:
        return state.CTX.kernel_get_feed_messages_non_atomic(activity)
    except ActivityNotFoundError:
        raise os_errors.not_found(path) from None


# --- что видно в точке ---

def _message_visible(point, message):
    if point.visible_when == 'any':
        return True
    found, _value = message.meta.find_visible(point.visible_key)
    return found if point.visible_when == 'present' else not found


def _chunk_visible(point, chunk):
    if point.chunk_types == 'binary':
        return isinstance(chunk, BinaryChunk)
    if point.chunk_types == 'text':
        return isinstance(chunk, TextChunk)
    return isinstance(chunk, (BinaryChunk, TextChunk))


def file_name(chunk):
    """Имя файла в точке: видимая форма чанка; у файла без расширения — хвост (или id) без метки расширения."""
    if chunk.extension == MISSING_EXTENSION:
        tail = chunk.custom_tail
        return tail if tail is not None else chunk.id.value
    return chunk.visible_name


def name_matches(chunk, name):
    """Имя файла в точке совпало с именем побайтно."""
    return file_name(chunk) == name


def visible_files(place, activity):
    """Файлы точки по порядку ленты: кортеж `Found`."""
    point = place.point
    out = []
    for message in _messages(activity, place.path):
        if not _message_visible(point, message):
            continue
        generation = state.CTX.kernel_get_generation_atomic(message)
        for index, chunk in enumerate(message.chunks_non_atomic()):
            if _chunk_visible(point, chunk):
                out.append(Found(activity, message, index, chunk, generation))
    return tuple(out)


def find(place, activity):
    for found in visible_files(place, activity):
        if name_matches(found.chunk, place.name):
            return found
    return None


def find_in_feed(activity, name, path):
    """Файл с таким именем где угодно в ленте (а не только в точке): имена хвостов уникальны на ленту (ядро), и запись
    в `/mnt/temp` имени, лежащего в `/mnt/results`, — это он же (переезжает), а не второй с припиской «(2)»."""
    for message in _messages(activity, path):
        generation = state.CTX.kernel_get_generation_atomic(message)
        for index, chunk in enumerate(message.chunks_non_atomic()):
            if isinstance(chunk, (BinaryChunk, TextChunk)) and name_matches(chunk, name):
                return Found(activity, message, index, chunk, generation)
    return None


def require(place):
    """Файл точки по адресу или `FileNotFoundError`; адрес папки — `IsADirectoryError`."""
    if place.name is None:
        raise os_errors.is_dir(place.path)
    found = find(place, activity_of(place))
    if found is None:
        raise os_errors.not_found(place.path)
    return found


def foreign_origin(found):
    """Несёт ли сообщение файла внешнее происхождение (`import`)."""
    return found.message.meta.find_visible(IMPORT_KEY)[0]


def size_of(chunk):
    return chunk.size if isinstance(chunk, BinaryChunk) else len(chunk.text.encode('utf-8'))


# --- метаданные ---

def entries(place, raise_external_touched):
    """`fs.dir.list` папки точки: записи `DirEntry`. Перечень точки с вложением извне — внешнее происхождение."""
    if place.name is not None:
        found = find(place, activity_of(place))
        raise (os_errors.not_dir(place.path) if found is not None else os_errors.not_found(place.path))
    out = []
    seen = set()
    for found in visible_files(place, activity_of(place)):
        name = file_name(found.chunk)
        if name in seen:
            continue
        seen.add(name)
        if foreign_origin(found):
            raise_external_touched()
        out.append(DirEntry(name, False, True, size_of(found.chunk)))
    return out


def _now():
    return state.CTX.kernel_get_coarse_time_atomic().local


def info(place):
    access = place.point.access
    if place.name is None:
        activity_of(place)                                  # точки для вызывающего нет — «нет такой папки»
        moment = _now()
        return FileInfo(0, moment, moment, True, False, DIR_MODE[access])
    found = require(place)
    moment = found.message.time
    return FileInfo(size_of(found.chunk), moment, moment, False, True, FILE_MODE[access])


def link_info(place):
    if place.name is None:
        try:
            activity_of(place)
        except FileNotFoundError:
            return None
        return LinkInfo(LINK_KIND_DIR, 1)
    try:
        activity = activity_of(place)
    except FileNotFoundError:
        return None
    return LinkInfo(LINK_KIND_FILE, 1) if find(place, activity) is not None else None


def exists(place):
    try:
        activity = activity_of(place)
    except FileNotFoundError:
        return False
    return place.name is None or find(place, activity) is not None


def parent_dir_info():
    moment = _now()
    return FileInfo(0, moment, moment, True, False, DIR_MODE['ro'])


# --- чтение тела ---

def _span(chunk, offset, length):
    size = size_of(chunk)
    offset = max(0, int(offset or 0))
    end = size if length is None or length < 0 else min(size, offset + int(length))
    return offset, max(0, end - offset)


def read_sync(found, path, offset=0, length=None):
    """Диапазон тела синхронно: только то, что в ОЗУ (шапка — всегда); тело на диске — `EAGAIN`."""
    chunk = found.chunk
    offset, count = _span(chunk, offset, length)
    if isinstance(chunk, TextChunk):
        return chunk.text.encode('utf-8')[offset:offset + count]
    if count == 0:
        return b''
    data = chunk.try_read(offset, count)
    if data is None:
        raise os_errors.again(path)
    return bytes(data)


async def read_async(found, path, offset=0, length=None):
    chunk = found.chunk
    offset, count = _span(chunk, offset, length)
    if isinstance(chunk, TextChunk):
        return chunk.text.encode('utf-8')[offset:offset + count]
    if count == 0:
        return b''
    return bytes(await chunk.read_async(offset, count))


def windows(found):
    """Диапазоны окон тела: (смещение, длина) по `[feed_io].window_bytes`."""
    window = state.SETTINGS.feed_io.window_bytes
    size = size_of(found.chunk)
    return tuple((offset, min(window, size - offset)) for offset in range(0, size, window))


def check_edit_size(found, path, extra=0):
    if size_of(found.chunk) + extra > state.SETTINGS.feed_io.max_edit_bytes:
        raise os_errors.too_large(path)


def new_hash(algorithm, path):
    try:
        return hashlib.new(algorithm)
    except (ValueError, TypeError):
        raise os_errors.invalid(path) from None


def scan(data, signature, max_hits, forward, start, mask):
    """Позиции сигнатуры в теле — та же семантика, что у `fs.binary.scan_signature` ядра (маска: 0 — безразличный)."""
    span = len(signature)
    highest = len(data) - span
    if highest < 0 or not signature:
        return []
    if forward:
        positions = range(0 if start is None else start, highest + 1)
    else:
        positions = range(highest if start is None else min(start, highest), -1, -1)
    hits = []
    for offset in positions:
        if mask is None:
            matched = data[offset:offset + span] == signature
        else:
            matched = all(m == 0 or data[offset + i] == b for i, (b, m) in enumerate(zip(signature, mask)))
        if matched:
            hits.append(offset)
            if len(hits) >= max_hits:
                break
    return hits


# --- запись ---

def writable(place):
    if place.name is None:
        raise os_errors.is_dir(place.path)
    if place.point.access != 'rw':
        raise os_errors.read_only(place.path)


def _split_name(name, path):
    """Имя файла → (хвост, расширение): `отчёт.csv` → (`отчёт`, `csv`); без расширения — `MISSING_EXTENSION`; имя с
    этой меткой явно — отказ (иначе `x.__missing_extension__` и `x` были бы одним файлом)."""
    stem, dot, extension = name.rpartition('.')
    if extension == MISSING_EXTENSION:
        raise os_errors.invalid(path)
    if not dot or not stem or not extension:
        return name, MISSING_EXTENSION
    return stem, extension


def _identifier(name, path):
    stem, extension = _split_name(name, path)
    try:
        return new_identifier_with_custom_tail(ChunkId, stem), extension
    except ValueError:              # запреты хвоста ядра (арх 005): точка, `__`, символ, длина — имя не годится
        raise os_errors.invalid(path) from None


def _apply_on_write(point, message):
    """Пост-обработка записи по конфигурации точки (арх §13 `on_write`): метка пересылки ставится или снимается."""
    if point.on_write == 'set_group':
        message.meta.set(AREA_GLOBAL, point.visible_key, state.SETTINGS.feed_projection.default_group)
    elif point.on_write == 'unset':
        message.meta.try_delete(AREA_GLOBAL, point.visible_key)


def _replacement(chunk, data, name, path):
    """Новый чанк с тем же видимым именем и новым телом (чанки неизменяемы — кеши по старому id протухают сами)."""
    if isinstance(chunk, BinaryChunk):
        return state.CTX.kernel_copy_chunk_with_content_atomic(chunk, data)
    identifier, extension = _identifier(name, path)
    return state.CTX.kernel_create_binary_chunk_from_bytes_atomic(data, extension=extension, identifier=identifier)


def _put(found, chunk):
    """Поставить `chunk` на место найденного — «сравнить и заменить»: → удалось ли. Не удалось — файл под нами
    поменяли (или сообщение ушло из ленты); вызывающий ищет заново."""
    current = tuple(found.message.chunks_non_atomic())
    if found.index >= len(current) or current[found.index] is not found.chunk:
        return False
    chunks = current[:found.index] + (chunk,) + current[found.index + 1:]
    try:
        exchanged, _previous = state.CTX.kernel_compare_exchange_message_content_atomic(
            found.activity, found.message.id, chunks, current)
    except MessageNotFoundError:
        return False
    return exchanged


def _remove(found):
    """Убрать чанк найденного; сообщение без чанков — убрать и его. → удалось ли (не менялось ли под нами)."""
    try:
        state.CTX.kernel_remove_chunk_atomic(found.activity, found.message.id, found.index,
                                             expected_generation=found.generation)
    except (MessageGenerationMismatchError, MessageNotFoundError):
        return False
    generation = state.CTX.kernel_get_generation_atomic(found.message)
    if found.message.chunk_count_non_atomic() == 0:
        try:
            state.CTX.kernel_remove_message_atomic(found.activity, found.message.id, expected_generation=generation)
        except (MessageGenerationMismatchError, MessageNotFoundError):
            pass            # в пустое сообщение успели что-то положить — оно больше не наше пустое, остаётся
    return True


def retries():
    """Потолок повторов правки при конфликте с параллельной правкой той же ленты (`[feed_io].conflict_retries`)."""
    return state.SETTINGS.feed_io.conflict_retries


def write(place, data, overwrite=True):
    """Создать или перезаписать файл точки; `overwrite=False` и файл есть — `FileExistsError`. → число байт."""
    writable(place)
    activity = activity_of(place)
    for _attempt in range(retries()):
        found = find_in_feed(activity, place.name, place.path)
        if found is None:
            break
        if not overwrite:
            raise os_errors.exists(place.path)
        if _put(found, _replacement(found.chunk, data, place.name, place.path)):
            _apply_on_write(place.point, found.message)
            return len(data)
    else:
        raise os_errors.again(place.path)
    # CANON-QUESTION: хвосты имён в ленте (арх 005 «Коллизии хвостов», код ядра `Feed._tails`) — (1) уникальны без
    # учёта расширения: `report.pdf` рядом с `report.txt` ляжет как `report (2).pdf`; (2) не освобождаются: имя
    # удалённого или переименованного файла новый получает с « (2)»; (3) точка в хвосте запрещена: `a.tar.gz`,
    # `v1.2.txt`, `.bashrc` на точку не положить. Вопросы — в отчёте захода.
    identifier, extension = _identifier(place.name, place.path)
    chunk = state.CTX.kernel_create_binary_chunk_from_bytes_atomic(data, extension=extension, identifier=identifier)
    message = Message((chunk,), author=_current_activity())
    _apply_on_write(place.point, message)
    state.CTX.kernel_add_message_atomic(activity, message)
    return len(data)


def replace_body(place, found, data):
    """Тело файла целиком заменено (дописывание, замена диапазона): тот же файл, то же место. → удалось ли."""
    if not _put(found, _replacement(found.chunk, data, place.name, place.path)):
        return False
    _apply_on_write(place.point, found.message)
    return True


def delete(place):
    writable(place)
    for _attempt in range(retries()):
        if _remove(require(place)):
            return None
    raise os_errors.again(place.path)


def rename_meta_only(source, target, found):
    """Перемещение между точками одной ленты под тем же именем: мета сообщения по точке-цели, чанк не едет."""
    _apply_on_write(target.point, found.message)
    return None


def rename_copy(source, target, found, data):
    """Переименование: новый чанк с новым именем и тем же телом на месте прежнего; занятое имя цели — заменяется.
    → удалось ли (не удалось — источник или цель поменяли под нами; вызывающий начинает заново)."""
    existing = find_in_feed(found.activity, target.name, target.path)
    if existing is not None and existing.chunk is not found.chunk:
        if not _remove(existing):
            return False
        found = find_in_feed(found.activity, source.name, source.path)
        if found is None:
            raise os_errors.not_found(source.path)
    identifier, extension = _identifier(target.name, target.path)
    if isinstance(found.chunk, BinaryChunk) and extension == found.chunk.extension:
        chunk = state.CTX.kernel_copy_chunk_with_content_atomic(found.chunk, data, identifier=identifier)
    else:
        chunk = state.CTX.kernel_create_binary_chunk_from_bytes_atomic(data, extension=extension, identifier=identifier)
    if not _put(found, chunk):
        return False
    _apply_on_write(target.point, found.message)
    return True


def check_rename(source, target):
    """Общие проверки переименования внутри точек → найденный источник (или его отсутствие — исключение)."""
    if source.name is None or target.name is None:
        raise os_errors.not_permitted(source.path if source.name is None else target.path)
    if source.point.access != 'rw':
        raise os_errors.read_only(source.path)
    if target.point.access != 'rw':
        raise os_errors.read_only(target.path)
    if activity_of(source) != activity_of(target):
        raise os_errors.cross_device(source.path, target.path)
    return require(source)


def mkdir(place, parents=True):
    if place.name is not None:
        raise os_errors.not_permitted(place.path)          # каталогов в точке нет: лента плоская
    activity_of(place)
    if not parents:
        raise os_errors.exists(place.path)
    return None


def rmdir(place):
    if place.name is not None:
        found = find(place, activity_of(place))
        raise (os_errors.not_dir(place.path) if found is not None else os_errors.not_found(place.path))
    raise os_errors.busy(place.path)                        # папку точки снести нельзя
