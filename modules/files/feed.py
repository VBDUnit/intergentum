# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Вложения живой активности по абсолютному адресу, в обёртке файлового акта.

Корень ленты показывает бинарные вложения и допускает только создание. Черновики лежат в той же ленте,
но имя файла хранится в метке сообщения, чтобы имена черновика и результата не занимали одно место.
Чтение диапазона использует менеджер блоков: синхронное чтение холодного тела возвращает EAGAIN.
"""
import dataclasses
import hashlib
import stat

from kernel.acts.results import DirEntry, FileInfo, LINK_KIND_DIR, LINK_KIND_FILE, LinkInfo
from kernel.activities.errors import ActivityNotFoundError, MessageNotFoundError
from kernel.entities.chunks import BinaryChunk
from kernel.entities.identifiers import (
    AgentActivityId, Identifier, ToolActivityId, check_custom_tail,
)
from kernel.entities.message import Message, MessageNotInFeedError
from kernel.entities.meta import AREA_GLOBAL
from modules.files import os_errors, state

#: Метка внешнего происхождения сообщения (пересылка ставит `import` по `auto_import_mark` тула): чтение такого
#: вложения поднимает флаг «внешний мир затронут» (арх §12, v26.53-dg — перенос происхождения).
IMPORT_KEY = 'import'
ROOT = '/mnt/attachments_in_feed_as_files'
DRAFT_DIR = 'temp'
DRAFT_KEY = 'files.draft'
NO_FORWARD_KEY = 'no_forward'
FORWARD_GROUP_KEY = 'forward_group'
ACTIVITY_IDS = (AgentActivityId, ToolActivityId)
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
    path: str
    activity: Identifier | None = None
    name: str | None = None
    draft: bool = False
    invalid: bool = False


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
    name: str


# --- разбор пути ---

def is_projection_path(path):
    return path == ROOT or path.startswith(ROOT + '/')


def place_of(clean, path):
    if clean == ROOT:
        return Place(path)
    if not is_projection_path(clean):
        return None
    parts = clean[len(ROOT) + 1:].split('/')
    valid, activity = Identifier.try_parse(parts[0], expected=ACTIVITY_IDS)
    tail = parts[1:]
    draft = bool(tail and tail[0] == DRAFT_DIR)
    if draft:
        tail = tail[1:]
    if not valid or len(tail) > 1:
        return Place(path, invalid=True)
    return Place(path, activity, tail[0] if tail else None, draft)


def child_points(clean):
    return [ROOT.rsplit('/', 1)[1]] if clean == '/mnt' else []


def is_point_parent(clean):
    return clean in ('/', '/mnt')


def current_activity():
    for frame in reversed(state.CTX.kernel_get_action_context_atomic()):
        if frame.activity is not None:
            return frame.activity
    return None


def visible_activities(current, *, draft=False):
    """Вложения доступны в своей ленте и ленте эмиттера. Черновики видны только владельцу."""
    if not isinstance(current, ACTIVITY_IDS):
        return ()
    try:
        caller = state.CTX.kernel_get_activity_atomic(current)
    except ActivityNotFoundError:
        return ()
    if draft:
        return (current,)
    emitter_id = caller.emitter_id
    if isinstance(emitter_id, ACTIVITY_IDS):
        try:
            emitter = state.CTX.kernel_get_activity_atomic(emitter_id)
        except ActivityNotFoundError:
            pass
        else:
            if emitter.room_id == caller.room_id:
                return current, emitter_id
    return (current,)


def visible(place, current):
    return not place.invalid and place.activity in visible_activities(current, draft=place.draft)


def activity_of(place, *, current=None):
    if not visible(place, current if current is not None else current_activity()):
        raise os_errors.not_found(place.path)
    return place.activity


def _messages(activity, path):
    try:
        return state.CTX.kernel_get_feed_messages_non_atomic(activity)
    except ActivityNotFoundError:
        raise os_errors.not_found(path) from None


# --- что видно в точке ---

def file_name(chunk):
    """Имя файла: видимое имя чанка, без служебного расширения."""
    if chunk.extension == MISSING_EXTENSION:
        tail = chunk.custom_tail
        return tail if tail is not None else chunk.id.value
    return chunk.visible_name


def _iter_files(place, activity, messages, name=None):
    for message in messages:
        draft_name = None
        generation = None
        if place.draft:
            marked, draft_name = message.meta.find_visible(DRAFT_KEY)
            if not marked or not isinstance(draft_name, str) or (name is not None and draft_name != name):
                continue
            generation = message.generation_atomic()
        for index, chunk in enumerate(message.chunks_non_atomic()):
            if not isinstance(chunk, BinaryChunk):
                continue
            filename = draft_name if place.draft else file_name(chunk)
            if name is not None and filename != name:
                continue
            if not place.draft and message.meta.find_visible(DRAFT_KEY)[0]:
                break
            if generation is None:
                generation = message.generation_atomic()
            yield Found(activity, message, index, chunk, generation, filename)


class _Projection:
    """Резервируем выданные имена до исчезновения ленты. Объекты и байты здесь не удерживаются."""

    def __init__(self):
        self.by_id = {}
        self.used = {DRAFT_DIR}
        self.next_number = {}

    def bind(self, identifier, name, extension, originals):
        if identifier in self.by_id:
            return self.by_id[identifier]
        candidate = name
        if name in self.used:
            ext = '' if extension == MISSING_EXTENSION else '.' + extension
            stem = name.removesuffix(ext)
            number = self.next_number.get(name, 2)
            while True:
                candidate = f'{stem} ({number}){ext}'
                number += 1
                if candidate not in self.used and candidate not in originals:
                    break
            self.next_number[name] = number
        self.used.add(candidate)
        self.by_id[identifier] = candidate
        return candidate


def _live(activity, path):
    try:
        return state.CTX.kernel_get_activity_atomic(activity)
    except ActivityNotFoundError:
        raise os_errors.not_found(path) from None


def visible_files(place, activity, messages=None):
    if messages is None:
        messages = _messages(activity, place.path)
    files = _iter_files(place, activity, messages)
    if place.draft:
        yield from files
        return
    live = _live(activity, place.path)
    # Несколько вхождений X образуют один файл. Удаление одного не прячет остальные.
    unique = {}
    for found in files:
        unique.setdefault(found.chunk.id, found)
    originals = {found.name for found in unique.values()}
    with state.FEED_NAMES_LOCK.held(state.alive):
        projection = state.FEED_NAMES.setdefault(live, _Projection())
        names = [projection.bind(identifier, found.name, found.chunk.extension, originals)
                 for identifier, found in unique.items()]
    for found, name in zip(unique.values(), names, strict=True):
        yield found if found.name == name else dataclasses.replace(found, name=name)


def find(place, activity, messages=None):
    return next((found for found in visible_files(place, activity, messages) if found.name == place.name), None)


def _reserved(place, activity):
    live = _live(activity, place.path)
    with state.FEED_NAMES_LOCK.held(state.alive):
        projection = state.FEED_NAMES.get(live)
        return projection is not None and place.name in projection.used


def require(place, *, current=None):
    activity = activity_of(place, current=current)
    if place.name is None:
        raise os_errors.is_dir(place.path)
    found = find(place, activity)
    if found is None:
        raise os_errors.not_found(place.path)
    return found


def foreign_origin(found):
    """Несёт ли сообщение файла внешнее происхождение (`import`)."""
    return found.message.meta.find_visible(IMPORT_KEY)[0]


def size_of(chunk):
    return chunk.size


# --- метаданные ---

def entries(place, raise_external_touched):
    if root_available(place):
        return [DirEntry(activity.value, True, False, 0) for activity in visible_activities(current_activity())]
    activity = activity_of(place)
    if place.name is not None:
        found = find(place, activity)
        raise (os_errors.not_dir(place.path) if found is not None else os_errors.not_found(place.path))
    out = []
    if not place.draft and activity == current_activity():
        out.append(DirEntry(DRAFT_DIR, True, False, 0))
    seen = set()
    for found in visible_files(place, activity):
        if found.name in seen:
            continue
        seen.add(found.name)
        if foreign_origin(found):
            raise_external_touched()
        out.append(DirEntry(found.name, False, True, size_of(found.chunk)))
    return out


def _now():
    return state.CTX.kernel_get_coarse_time_atomic().local


def root_available(place):
    return place.activity is None and not place.invalid and bool(visible_activities(current_activity()))


def info(place):
    if root_available(place):
        return parent_dir_info()
    activity = activity_of(place)
    access = 'rw' if activity == current_activity() else 'ro'
    if place.name is None:
        moment = _now()
        return FileInfo(0, moment, moment, True, False, DIR_MODE[access])
    found = require(place)
    moment = found.message.time
    return FileInfo(size_of(found.chunk), moment, moment, False, True,
                    FILE_MODE[access if place.draft else 'ro'])


def link_info(place):
    if exists(place):
        return LinkInfo(LINK_KIND_DIR if place.name is None else LINK_KIND_FILE, 1)
    return None


def exists(place):
    if root_available(place):
        return True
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
    if count == 0:
        return b''
    data = chunk.try_read(offset, count)
    if data is None:
        raise os_errors.again(path)
    return bytes(data)


async def read_async(found, path, offset=0, length=None):
    chunk = found.chunk
    offset, count = _span(chunk, offset, length)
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

def writable(place, *, create=False):
    activity = activity_of(place)
    if place.name is None:
        raise os_errors.is_dir(place.path)
    if activity != current_activity() or (not create and not place.draft):
        raise os_errors.read_only(place.path)
    return activity


def _split_name(name, path):
    """Имя файла → (хвост, расширение): `отчёт.csv` → (`отчёт`, `csv`); без расширения — `MISSING_EXTENSION`; имя с
    этой меткой явно — отказ (иначе `x.__missing_extension__` и `x` были бы одним файлом)."""
    stem, dot, extension = name.rpartition('.')
    if extension == MISSING_EXTENSION:
        raise os_errors.invalid(path)
    if not dot or not stem or not extension:
        return name, MISSING_EXTENSION
    return stem, extension


def chunk_identifier(name, path):
    """Имя файла → (авторский хвост, расширение); имя, негодное в хвост, — `EINVAL`."""
    stem, extension = _split_name(name, path)
    try:
        check_custom_tail(stem)     # запреты хвоста ядра (арх 005): `__`, символ, длина, одни точки — имя не годится
    except ValueError:
        raise os_errors.invalid(path) from None
    return stem, extension


def _new_file(place, data, author):
    tail, extension = chunk_identifier(place.name, place.path)
    chunk = state.CTX.kernel_create_binary_chunk_from_bytes_atomic(
        data, extension=extension, id_tail=None if place.draft else tail)
    message = Message((chunk,), author=author)
    if place.draft:
        message.meta.set_many(AREA_GLOBAL, [(DRAFT_KEY, place.name), (NO_FORWARD_KEY, True)])
    else:
        message.meta.set(AREA_GLOBAL, FORWARD_GROUP_KEY, state.SETTINGS.feed_projection.default_group)
    return message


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
        outcome = state.CTX.kernel_cas_remove_chunk_atomic(found.generation, found.activity, found.message.id,
                                                           found.index)
    except MessageNotFoundError:
        return False
    if not outcome:
        return False
    if found.message.chunk_count_non_atomic() == 0:
        try:
            found.message.cas_remove_atomic(outcome.generation)
        except (MessageNotFoundError, MessageNotInFeedError):
            pass            # сообщение уже убрали — убирать нечего
        # не применилось — в пустое сообщение успели что-то положить: оно больше не наше пустое, остаётся
    return True


def retries():
    """Потолок повторов правки при конфликте с параллельной правкой той же ленты (`[feed_io].conflict_retries`)."""
    return state.SETTINGS.feed_io.conflict_retries


def write(place, data, overwrite=True):
    """Создание в корне или атомарное создание/изменение черновика."""
    activity = writable(place, create=True)
    ctx = state.CTX
    message = None
    for _attempt in range(retries()):
        try:
            generation = ctx.kernel_get_feed_generation_atomic(activity)
            found = find(place, activity)
            if found is not None:
                if not place.draft or not overwrite:
                    raise os_errors.exists(place.path)
                if replace_body(place, found, data):
                    return len(data)
                continue
            if not place.draft and _reserved(place, activity):
                raise os_errors.exists(place.path)
            if message is None:
                message = _new_file(place, data, activity)
            if ctx.kernel_cas_add_message_atomic(generation, activity, message):
                return len(data)
        except ActivityNotFoundError:
            raise os_errors.not_found(place.path) from None
    raise os_errors.again(place.path)


def replace_body(place, found, data):
    writable(place)
    return _put(found, state.CTX.kernel_copy_chunk_atomic(found.chunk, content=data))


def delete(place):
    writable(place)
    for _attempt in range(retries()):
        if _remove(require(place)):
            return None
    raise os_errors.again(place.path)


def rename(source, target):
    """Переименование черновика, включая замену другого черновика, одной операцией ленты."""
    activity = writable(source)
    if writable(target) != activity:
        raise os_errors.cross_device(source.path, target.path)
    chunk_identifier(target.name, target.path)
    ctx = state.CTX
    for _attempt in range(retries()):
        try:
            generation = ctx.kernel_get_feed_generation_atomic(activity)
            messages = _messages(activity, source.path)
            by_name = {found.name: found for found in visible_files(source, activity, messages)}
            found = by_name.get(source.name)
            if found is None:
                raise os_errors.not_found(source.path)
            if source.name == target.name:
                return None
            existing = by_name.get(target.name)
            _stem, extension = _split_name(target.name, target.path)
            chunk = ctx.kernel_copy_chunk_atomic(found.chunk, extension=extension)
            renamed = Message((chunk,), author=activity)
            renamed.meta.set_many(AREA_GLOBAL, [(DRAFT_KEY, target.name), (NO_FORWARD_KEY, True)])
            indexes = [i for i, item in enumerate(messages)
                       if item is found.message or (existing is not None and item is existing.message)]
            span = messages[indexes[0]:indexes[-1] + 1]
            new_messages = tuple(renamed if item is found.message else item.id for item in span
                                 if existing is None or item is not existing.message)
            if ctx.kernel_cas_replace_feed_range_atomic(generation, activity, span[0].id, span[-1].id, new_messages):
                return None
        except ActivityNotFoundError:
            raise os_errors.not_found(source.path) from None
    raise os_errors.again(source.path)


def mkdir(place, parents=True):
    if not root_available(place):
        activity_of(place)
    if place.name is not None:
        raise os_errors.not_permitted(place.path)
    if not parents:
        raise os_errors.exists(place.path)
    return None


def rmdir(place):
    if not root_available(place):
        activity = activity_of(place)
        if place.name is not None:
            found = find(place, activity)
            raise (os_errors.not_dir(place.path) if found is not None else os_errors.not_found(place.path))
    raise os_errors.busy(place.path)
