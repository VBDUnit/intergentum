# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Хранилище записей (ТЗ `TZ_module_recorder` §2).

Корень — `<рабочая папка>/recordings` (глобальная `working_dir` модуля файлов), без неё — `[storage].fallback_dir`,
без него — `<папка настроек>/recorder/recordings`. Запись — папка `<слово>_<ГГГГММДД_ЧЧММСС>`; кадр — файл
`<ГГГГММДД_ЧЧММСС_ммм>_<номер>_<I|P>.frame`; тела — `bodies/`, их пишет дверь ядра `kernel_write_snapshot_async`.
В папке записи ещё описание папки модуля файлов `.folder.toml` и значок `recording.svg` (арх files §4 «Описание
папки», v26.157): в дереве «Файлы и настройки» запись — со своим значком и не раскрывается. Описание в корне
хранилища исключает его из рекурсивного поиска по файлам.

Номер кадра в имени — ради цепочки: пустые P на диск не пишутся, а загрузка ядра требует, чтобы база каждого P была
номером предыдущего кадра (пустой — тоже кадр). Пропуски заполняются пустышками `EMPTY_MAGIC` при чтении (`chain`).

Индекс записи — кеш в памяти по именам файлов, без открытия кадров; у идущей записи его дополняет писалка."""
import os
import re
import tomllib
from contextlib import suppress

from kernel.lib.toml_update import update_values
from kernel.notifications import SEVERITY_WARNING
from kernel.serialization.format import EMPTY_MAGIC
from kernel.snapshots.model import FRAME_I, FRAME_P
from sync.collections_rw import ReadWriteList

from modules.recorder import state, words

ROOT_FOLDER = 'recordings'
WORKING_DIR = 'working_dir'
ARCHIVE_SUFFIX = '.tar.xz'
SCAN_BATCH = 16
BODIES = 'bodies'
FRAME_SUFFIX = '.frame'
TEMP_SUFFIX = '.tmp'
BODY_SUFFIX = '.body'
RECORDING_NAME = re.compile(r'^[a-z]+_\d{8}_\d{6}(_\d+)?$')
FRAME_NAME = re.compile(r'^(\d{8}_\d{6}_\d{3})_(\d+)_([IP])\.frame$')
TOKEN = re.compile(r'^[A-Za-z0-9_\-]{1,128}$')
NAME_ATTEMPTS = 8
#: Описание папки для модуля файлов: значок в той же папке, «не раскрывать».
DESCRIPTOR = '.folder.toml'
DESCRIPTOR_MAX = 16 * 1024
ROOT_EXCLUDE_KEY = 'exclude_from_file_search'
ROOT_DESCRIPTOR_TEXT = f'[folder]\n{ROOT_EXCLUDE_KEY} = true\n'.encode('utf-8')
ICON = 'recording.svg'
DESCRIPTOR_TEXT = f'[folder]\nicon = "{ICON}"\nsealed = true\n'.encode('utf-8')
ICON_SOURCE = os.path.join(os.path.dirname(__file__), 'assets', ICON)
TRACE_INFO = 'trace.toml'
SERVICE_FILES = (DESCRIPTOR, ICON, TRACE_INFO)

LIST_ACT = 'fs.dir.list_async'
CREATE_ACT = 'fs.dir.create_async'
DELETE_DIR_ACT = 'fs.dir.delete_async'
DELETE_FILE_ACT = 'fs.file.delete_async'
EXISTS_ACT = 'fs.file.exists_async'
RENAME_ACT = 'fs.file.rename_async'
READ_ACT = 'fs.binary.read_async'
READ_PROTECTED_ACT = 'fs.binary.read_protected_async'
WRITE_ACT = 'fs.binary.write_async'


async def run_act(name, *args):
    return (await state.CTX.kernel_get_act_atomic(name).run_async(*args)).value


class Entry:
    """Кадр в индексе: время (текст имени), номер в контексте захвата, вид, имя файла."""

    __slots__ = ('time', 'number', 'kind', 'name')

    def __init__(self, time, number, kind, name):
        self.time = time
        self.number = number
        self.kind = kind
        self.name = name

    def value(self, position):
        return {'position': position, 'time': self.time, 'number': self.number, 'kind': self.kind}


class Index:
    """Индекс одной записи. `epoch` входит в договор курсора с окном GUI."""

    def __init__(self, name, path):
        self.name = name
        self.path = path
        self.entries = ReadWriteList(f'recorder.index.{name}')
        self.epoch = 0
        self.deleted = False
        self.source_version = None
        self.schedule = None
        self.packed = False

    @property
    def bodies(self):
        return os.path.join(self.path, BODIES)

    def count(self):
        return len(self.entries)

    def snapshot(self):
        return tuple(self.entries.snapshot())

    def summary(self):
        count = self.count()
        first = self.entries.try_get(0)[1] if count else None
        last = self.entries.try_get(count - 1)[1] if count else None
        return {'id': self.name, 'frames': count, 'started': first.time if first else None,
                'ended': last.time if last else None}

    def group(self, position):
        """Опорная группа позиции: номер позиции I не позже неё и позиции до неё включительно; I нет — `None`."""
        entries = self.snapshot()
        if not 0 <= position < len(entries):
            return None
        for start in range(position, -1, -1):
            if entries[start].kind == FRAME_I:
                return start
        return None

    def nearest(self, time_text):
        """Позиция кадра, ближайшего к моменту (текст формата имени), — не позже, иначе первый."""
        entries = self.snapshot()
        best = 0
        for position, entry in enumerate(entries):
            if entry.time <= time_text:
                best = position
            else:
                break
        return best


# --- имена ------------------------------------------------------------------------------------------------------

def time_text(moment):
    """`datetime` → `ГГГГММДД_ЧЧММСС_ммм` (местное, как у фото)."""
    return moment.strftime('%Y%m%d_%H%M%S_') + f'{moment.microsecond // 1000:03d}'


def frame_name(time, number, kind):
    return f'{time}_{number}_{kind}{FRAME_SUFFIX}'


def parse_frame_name(name):
    found = FRAME_NAME.match(name)
    if found is None:
        return None
    return Entry(found.group(1), int(found.group(2)), found.group(3), name)


def valid_token(token):
    return isinstance(token, str) and TOKEN.match(token) is not None


# --- корень -----------------------------------------------------------------------------------------------------

def root():
    """`(путь корня, None)` или `(None, причина)` — без проверки диска (её делает создание папки)."""
    ctx = state.CTX
    found, working = ctx.kernel_global_try_get_atomic(WORKING_DIR)
    if found and isinstance(working, str) and working:
        return os.path.join(working, ROOT_FOLDER), None
    fallback = state.SETTINGS.storage.fallback_dir
    if fallback:
        return fallback, None
    settings_dir = ctx.kernel_get_settings_dir_atomic()
    if settings_dir:
        return os.path.join(settings_dir, 'recorder', ROOT_FOLDER), None
    return None, 'нет рабочей папки, папки в настройках и папки настроек пользователя'


async def create_recording(moment):
    """Новая папка записи → `Index`; `OSError` — корень недоступен (честно наверх)."""
    path, reason = root()
    if path is None:
        raise OSError(reason)
    await run_act(CREATE_ACT, path, True)
    await mark_root(path)
    stamp = moment.strftime('%Y%m%d_%H%M%S')
    ctx = state.CTX
    name = None
    for _ in range(NAME_ATTEMPTS):
        candidate = f'{words.NOUNS[ctx.kernel_random_below_atomic(len(words.NOUNS))]}_{stamp}'
        if not await run_act(EXISTS_ACT, os.path.join(path, candidate)):
            name = candidate
            break
    suffix = 2
    while name is None:
        candidate = f'{words.NOUNS[0]}_{stamp}_{suffix}'
        if not await run_act(EXISTS_ACT, os.path.join(path, candidate)):
            name = candidate
        suffix += 1
    folder = os.path.join(path, name)
    await run_act(CREATE_ACT, folder, True)
    await mark_folder(name, folder)
    index = Index(name, folder)
    state.INDEXES.set(name, index)
    return index


async def write_versions(folder, source, snapshot=None):
    fields = {('', 'source_system_version'): source, ('', 'snapshot_system_version'): snapshot}
    data = update_values('', {key: value for key, value in fields.items() if value is not None})
    path = os.path.join(folder, TRACE_INFO)
    await run_act(WRITE_ACT, path + TEMP_SUFFIX, data.encode('utf-8'))
    await run_act(RENAME_ACT, path + TEMP_SUFFIX, path)
    return path


async def mark_root(path):
    """Поставить метку на хранилище записей. Явное решение оператора и остальные поля TOML сохраняются."""
    target = os.path.join(path, DESCRIPTOR)
    try:
        try:
            previous = await run_act(READ_PROTECTED_ACT, target, DESCRIPTOR_MAX)
        except FileNotFoundError:
            with suppress(FileExistsError):
                await run_act(WRITE_ACT, target, ROOT_DESCRIPTOR_TEXT, False)
            return
        text = previous['data'].decode('utf-8')
        folder = tomllib.loads(text).get('folder', {})
        if isinstance(folder, dict) and ROOT_EXCLUDE_KEY in folder:
            return
        updated = update_values(text, {('folder', ROOT_EXCLUDE_KEY): True}).encode('utf-8')
        if len(updated) > DESCRIPTOR_MAX:
            raise ValueError(f'{DESCRIPTOR} would exceed {DESCRIPTOR_MAX} bytes')
        temporary = target + '.' + state.CTX.kernel_random_bytes_atomic(16).hex() + TEMP_SUFFIX
        try:
            await run_act(WRITE_ACT, temporary, updated)
            if await run_act(READ_PROTECTED_ACT, target, DESCRIPTOR_MAX) != previous:
                raise OSError('folder descriptor changed during update')
            await run_act(RENAME_ACT, temporary, target)
        finally:
            with suppress(FileNotFoundError):
                await run_act(DELETE_FILE_ACT, temporary)
    except (OSError, ValueError) as error:
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'recorder.folder_mark_failed',
                                       {'recording': path, 'reason': str(error)})


async def mark_folder(name, path):
    """Папка записи в дереве файлов — запись: значок и «не раскрывать». Сначала значок, потом описание: появившееся
    описание модуль файлов читает сразу и находит значок на месте. Описание уже есть — не трогаем; значок другой
    (сменился значок модуля) — переписываем. Отказ диска — WARNING, запись живёт (в дереве — обычная папка)."""
    try:
        icon = await run_act(READ_ACT, ICON_SOURCE)
        icon_path = os.path.join(path, ICON)
        if not await run_act(EXISTS_ACT, icon_path) or await run_act(READ_ACT, icon_path) != icon:
            await run_act(WRITE_ACT, icon_path, icon)
        if not await run_act(EXISTS_ACT, os.path.join(path, DESCRIPTOR)):
            await run_act(WRITE_ACT, os.path.join(path, DESCRIPTOR), DESCRIPTOR_TEXT)
    except OSError as error:
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'recorder.folder_mark_failed',
                                       {'recording': name, 'reason': str(error)})


# --- скан -------------------------------------------------------------------------------------------------------

async def scan(progress=None):
    """Перечитать корень: индексы всех записей. Запись, которую пишет писалка, не трогаем (её индекс живой).
    Корня нет — записей нет. Вернуть число записей."""
    path, _ = root()
    initial = dict(state.INDEXES.snapshot())
    listing = []
    if path is not None and await run_act(EXISTS_ACT, path):
        await mark_root(path)
        listing = await run_act(LIST_ACT, path)
    names = sorted((item.name for item in listing if item.is_dir and RECORDING_NAME.fullmatch(item.name)),
                   key=recording_order, reverse=True)
    archives = {item.name for item in listing if item.is_file and item.name.endswith(ARCHIVE_SUFFIX)}
    for processed, name in enumerate(names, 1):
        previous = initial.pop(name, None)
        index = Index(name, os.path.join(path, name))
        live = state.RECORDING.get()
        if live is None or live.index.name != name:
            try:
                await mark_folder(name, index.path)
                await load_index(index)
            except FileNotFoundError:
                continue
            current = state.INDEXES.try_get(name)[1]
            if current is previous:
                if current is None or current.deleted or current.count() != index.count() or current.source_version != index.source_version:
                    index.packed = name + ARCHIVE_SUFFIX in archives
                    state.INDEXES.set(name, index)
                else:
                    current.packed = current.packed or name + ARCHIVE_SUFFIX in archives
        if progress and (processed == 1 or processed % SCAN_BATCH == 0):
            progress(processed, len(names))
    for name, old in initial.items():
        live = state.RECORDING.get()
        if (live is None or live.index is not old) and state.INDEXES.try_get(name)[1] is old:
            state.INDEXES.try_remove(name)
            old.deleted = True
    return state.INDEXES.size()


async def load_index(index):
    """Индекс по именам файлов папки записи; чужие имена — WARNING один раз на запись."""
    from kernel.notifications import SEVERITY_WARNING
    entries = []
    strange = 0
    for item in await run_act(LIST_ACT, index.path):
        if item.name == TRACE_INFO and item.is_file:
            try:
                meta = await run_act(READ_PROTECTED_ACT, os.path.join(index.path, TRACE_INFO), DESCRIPTOR_MAX)
                version = tomllib.loads(meta['data'].decode('utf-8')).get('source_system_version')
                if isinstance(version, str):
                    index.source_version = version
            except (OSError, ValueError) as error:
                state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'recorder.trace_metadata_invalid',
                                               {'recording': index.name, 'reason': str(error)})
        if item.is_dir or item.name.endswith(TEMP_SUFFIX) or item.name in SERVICE_FILES:
            continue
        parsed = parse_frame_name(item.name)
        if parsed is None:
            strange += 1
            continue
        entries.append(parsed)
    entries.sort(key=lambda entry: entry.number)
    for entry in entries:
        index.entries.append(entry)
    if strange:
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'recorder.frame_name_invalid',
                                       {'recording': index.name, 'files': strange})


def recording_order(name):
    return name.split('_', 1)[1], name


def recording_names():
    """Записи по времени начала, новые первыми."""
    generation = state.INDEXES.change_counter
    cached, ordered = state.CATALOG_ORDER.get()
    if generation != cached:
        ordered = tuple(sorted(state.INDEXES.keys_snapshot(), key=recording_order, reverse=True))
        state.CATALOG_ORDER.set((generation, ordered))
    return ordered


# --- удаление -----------------------------------------------------------------------------------------------------

async def delete(index):
    index.deleted = True
    state.INDEXES.try_remove(index.name)
    if await run_act(EXISTS_ACT, index.path):
        await run_act(DELETE_DIR_ACT, index.path, True)


# --- чтение -------------------------------------------------------------------------------------------------------

async def frame_bytes(index, entry):
    return bytes(await run_act(READ_ACT, os.path.join(index.path, entry.name)))


def chain(entries):
    """Порядок кадров с местами пустышек: `[(entry | None)]` — `None` там, где пустой P не записан (по номерам)."""
    out = []
    previous = None
    for entry in entries:
        if previous is not None and entry.kind == FRAME_P:
            out.extend([None] * (entry.number - previous - 1))
        out.append(entry)
        previous = entry.number
    return out


async def chain_bytes(index, entries):
    """Байты кадров с пустышками — вход загрузки ядра и окна gui."""
    out = []
    for entry in chain(entries):
        out.append(EMPTY_MAGIC if entry is None else await frame_bytes(index, entry))
    return out


async def bodies_map(index):
    """`{знак: путь}` тел записи."""
    folder = index.bodies
    if not await run_act(EXISTS_ACT, folder):
        return {}
    return {item.name[:-len(BODY_SUFFIX)]: os.path.join(folder, item.name)
            for item in await run_act(LIST_ACT, folder) if item.name.endswith(BODY_SUFFIX)}


async def body_window(index, token, offset, size):
    path = os.path.join(index.bodies, token + BODY_SUFFIX)
    if not await run_act(EXISTS_ACT, path):
        return None
    return bytes(await run_act(READ_ACT, path, offset, size))
