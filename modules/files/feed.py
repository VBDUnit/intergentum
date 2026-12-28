# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Вложения живой активности по абсолютному адресу, в обёртке файлового акта.

Проекция доступна только для чтения. Старые черновики видны их владельцу по метке сообщения.
Чтение диапазона использует менеджер блоков: синхронное чтение холодного тела возвращает EAGAIN.
"""
import dataclasses
import hashlib
import stat

from kernel.acts.results import DirEntry, FileInfo, LINK_KIND_DIR, LINK_KIND_FILE, LinkInfo
from kernel.activities.errors import ActivityNotFoundError
from kernel.entities.chunks import BinaryChunk
from kernel.entities.identifiers import (
    AgentActivityId, Identifier, ToolActivityId, check_custom_tail,
)
from modules.files import os_errors, state

#: Метка внешнего происхождения сообщения (пересылка ставит `import` по `auto_import_mark` тула): чтение такого
#: вложения поднимает флаг «внешний мир затронут» (арх §12, v26.53-dg — перенос происхождения).
IMPORT_KEY = 'import'
ROOT = '/mnt/attachments_in_feed_as_files'
DRAFT_DIR = 'temp'
DRAFT_KEY = 'files.draft'
ACTIVITY_IDS = (AgentActivityId, ToolActivityId)
#: Расширение чанка файла без расширения (`Makefile`, `README`): поле обязательно у бинарного (арх 010 §6), а имя
#: вроде `bin` столкнуло бы `Makefile` с настоящим `Makefile.bin` (решение архитектора 22.10). В точке такой файл виден
#: и адресуется без расширения; имя с этим расширением явно — отказ.
MISSING_EXTENSION = '__missing_extension__'
FILE_MODE = stat.S_IFREG | 0o444
DIR_MODE = stat.S_IFDIR | 0o555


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
    """Бинарное вложение и сообщение, определяющее его происхождение."""
    message: object
    chunk: object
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
    if clean == '/':
        return ['mnt']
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


def _iter_files(place, messages):
    for message in messages:
        marked, draft_name = message.meta.find_visible(DRAFT_KEY)
        if marked != place.draft or (marked and not isinstance(draft_name, str)):
            continue
        for chunk in message.chunks_non_atomic():
            if isinstance(chunk, BinaryChunk):
                yield Found(message, chunk, draft_name if marked else file_name(chunk))


def _has_drafts(place, activity, messages=None):
    if activity != current_activity():
        return False
    if messages is None:
        messages = _messages(activity, place.path)
    return next(_iter_files(dataclasses.replace(place, draft=True), messages), None) is not None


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
    files = _iter_files(place, messages)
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
    messages = _messages(activity, place.path)
    if not place.draft and _has_drafts(place, activity, messages):
        out.append(DirEntry(DRAFT_DIR, True, False, 0))
    seen = set()
    for found in visible_files(place, activity, messages):
        if found.name in seen:
            continue
        seen.add(found.name)
        if foreign_origin(found):
            raise_external_touched()
        out.append(DirEntry(found.name, False, True, size_of(found.chunk)))
    if place.draft and not out:
        raise os_errors.not_found(place.path)
    return out


def _now():
    return state.CTX.kernel_get_coarse_time_atomic().local


def root_available(place):
    return place.activity is None and not place.invalid and bool(visible_activities(current_activity()))


def info(place):
    if root_available(place):
        return parent_dir_info()
    activity = activity_of(place)
    if place.name is None:
        if place.draft and not _has_drafts(place, activity):
            raise os_errors.not_found(place.path)
        return parent_dir_info()
    found = require(place)
    moment = found.message.time
    return FileInfo(size_of(found.chunk), moment, moment, False, True, FILE_MODE)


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
    if place.name is None:
        return not place.draft or _has_drafts(place, activity)
    return find(place, activity) is not None


def parent_dir_info():
    moment = _now()
    return FileInfo(0, moment, moment, True, False, DIR_MODE)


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


def check_scan_size(found, path):
    if size_of(found.chunk) > state.SETTINGS.feed_io.max_edit_bytes:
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


# --- имя при чтении обычного файла в чанк ---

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
