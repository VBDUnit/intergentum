# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Хранилище записей (ТЗ `TZ_module_recorder` §2).

Корень — `<рабочая папка>/recordings` (глобальная `working_dir` модуля файлов), без неё — `[storage].fallback_dir`,
без него — `<папка настроек>/recorder/recordings`. Запись — папка `<слово>_<ГГГГММДД_ЧЧММСС>`; кадр — файл
`<ГГГГММДД_ЧЧММСС_ммм>_<номер>_<I|P>.frame`; тела — `bodies/`, их пишет дверь ядра `kernel_write_snapshot_async`.
В папке записи ещё описание папки модуля файлов `.folder.toml` и значок `recording.svg` (арх files §4 «Описание
папки», v26.157): в дереве «Файлы и настройки» запись — со своим значком и не раскрывается.

Номер кадра в имени — ради цепочки: пустые P на диск не пишутся, а загрузка ядра требует, чтобы база каждого P была
номером предыдущего кадра (пустой — тоже кадр). Пропуски заполняются пустышками `EMPTY_MAGIC` при чтении (`chain`).

Индекс записи — кеш в памяти по именам файлов, без открытия кадров; у идущей записи его дополняет писалка."""
import os
import re

from kernel.serialization import kernel_deserialize_non_atomic
from kernel.serialization.format import EMPTY_MAGIC
from kernel.snapshots import records as frame_records
from kernel.snapshots.model import FRAME_I, FRAME_P
from sync.collections_rw import ReadWriteList

from modules.recorder import state, words

ROOT_FOLDER = 'recordings'
WORKING_DIR = 'working_dir'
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
ICON = 'recording.svg'
DESCRIPTOR_TEXT = f'[folder]\nicon = "{ICON}"\nsealed = true\n'.encode('utf-8')
ICON_SOURCE = os.path.join(os.path.dirname(__file__), 'assets', ICON)
SERVICE_FILES = (DESCRIPTOR, ICON)

LIST_ACT = 'fs.dir.list_async'
CREATE_ACT = 'fs.dir.create_async'
DELETE_DIR_ACT = 'fs.dir.delete_async'
DELETE_FILE_ACT = 'fs.file.delete_async'
EXISTS_ACT = 'fs.file.exists_async'
RENAME_ACT = 'fs.file.rename_async'
READ_ACT = 'fs.binary.read_async'
WRITE_ACT = 'fs.binary.write_async'


async def run_act(name, *args):
    return (await state.CTX.kernel_get_act_atomic(name).run_async(*args)).value


class Entry:
    """Кадр в индексе: время (текст имени), номер в контексте захвата, вид, имя файла; `delta` — какие активности
    кадр несёт (`activities_delta`), `None` — ещё не разобран (запись с диска; разбор — при первом вопросе)."""

    __slots__ = ('time', 'number', 'kind', 'name', 'delta')

    def __init__(self, time, number, kind, name, delta=None):
        self.time = time
        self.number = number
        self.kind = kind
        self.name = name
        self.delta = delta

    def value(self, position):
        return {'position': position, 'time': self.time, 'number': self.number, 'kind': self.kind}


class Index:
    """Индекс одной записи. `epoch` сдвигается обрезкой будущего: курсоры окон старого поколения — «записи нет»."""

    def __init__(self, name, path):
        self.name = name
        self.path = path
        self.entries = ReadWriteList(f'recorder.index.{name}')
        self.epoch = 0
        self.deleted = False

    @property
    def bodies(self):
        return os.path.join(self.path, BODIES)

    def count(self):
        return len(self.entries)

    def snapshot(self):
        return tuple(self.entries.snapshot())

    def summary(self):
        entries = self.snapshot()
        return {'id': self.name, 'frames': len(entries), 'started': entries[0].time if entries else None,
                'ended': entries[-1].time if entries else None}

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


async def mark_folder(name, path):
    """Папка записи в дереве файлов — запись: значок и «не раскрывать». Сначала значок, потом описание: появившееся
    описание модуль файлов читает сразу и находит значок на месте. Описание уже есть — не трогаем; значок другой
    (сменился значок модуля) — переписываем. Отказ диска — WARNING, запись живёт (в дереве — обычная папка)."""
    from kernel.notifications import SEVERITY_WARNING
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

async def scan():
    """Перечитать корень: индексы всех записей. Запись, которую пишет писалка, не трогаем (её индекс живой).
    Корня нет — записей нет. Вернуть число записей."""
    path, _ = root()
    recording = state.RECORDING.get()
    live = recording.index.name if recording is not None else None
    found = {}
    if path is not None and await run_act(EXISTS_ACT, path):
        for entry in await run_act(LIST_ACT, path):
            if not entry.is_dir or RECORDING_NAME.match(entry.name) is None or entry.name == live:
                continue
            index = Index(entry.name, os.path.join(path, entry.name))
            await mark_folder(entry.name, index.path)        # записи, сделанные до описаний папок
            await load_index(index)
            found[entry.name] = index
    for name in state.INDEXES.keys_snapshot():
        if name != live and name not in found:
            removed, gone = state.INDEXES.try_remove(name)
            if removed:
                gone.deleted = True
    for name, index in found.items():
        known, old = state.INDEXES.try_get(name)
        if known and old.count() == index.count() and not old.deleted:
            continue                            # окна держат прежний индекс; файлы те же
        state.INDEXES.set(name, index)
    return state.INDEXES.size()


async def load_index(index):
    """Индекс по именам файлов папки записи; чужие имена — WARNING один раз на запись."""
    from kernel.notifications import SEVERITY_WARNING
    entries = []
    strange = 0
    for item in await run_act(LIST_ACT, index.path):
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


def recordings():
    """Записи по времени начала, новые первыми."""
    indexes = [index for index in state.INDEXES.values_snapshot() if not index.deleted]
    return sorted(indexes, key=lambda index: index.name.split('_', 1)[1], reverse=True)


# --- удаление и обрезка -------------------------------------------------------------------------------------------

async def delete(index):
    index.deleted = True
    state.INDEXES.try_remove(index.name)
    if await run_act(EXISTS_ACT, index.path):
        await run_act(DELETE_DIR_ACT, index.path, True)


async def truncate_after(index, position):
    """Стереть кадры позже позиции; вернуть, сколько стёрто. Индекс — новым списком, поколение — +1."""
    entries = index.snapshot()
    keep, drop = entries[:position + 1], entries[position + 1:]
    fresh = ReadWriteList(f'recorder.index.{index.name}')
    for entry in keep:
        fresh.append(entry)
    index.entries = fresh
    index.epoch += 1
    for entry in drop:
        path = os.path.join(index.path, entry.name)
        if await run_act(EXISTS_ACT, path):
            await run_act(DELETE_FILE_ACT, path)
    return len(drop)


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


# --- активности кадра (справка «нода окна существует в этом кадре») -----------------------------------------------

def _text(value):
    return getattr(value, 'value', value)


#: Тул интерфейса: его активность в мире кадра — окну gui есть куда сесть после «Вернуться сюда» (gui пересаживает окно
#: на GUI-активность записи, `modules/gui/handlers/reseat.py`; решение владельца 04.11 — узнавать по имени тула).
GUI_TOOL = 'launch_gui'


def activities_delta(kind, records):
    """Из записей кадра: I → `(все активности, активности интерфейса)`; P → `(родились, умерли, родились из них —
    интерфейса)` — множества id текстом. Активности дочерних миров (вложенные кадры) не разбираются: окно gui смотрит
    свой мир."""
    if kind == FRAME_I:
        found = [record for record in records if getattr(record, 'label', None) == frame_records.LABEL_ACTIVITY]
        return (frozenset(_text(record.fields[1]) for record in found),
                frozenset(_text(record.fields[1]) for record in found if record.fields[5] == GUI_TOOL))
    born, gone, interfaces = set(), set(), set()
    for record in records:
        label = getattr(record, 'label', None)
        if label == frame_records.LABEL_ACTIVITY_CREATED:
            activity = frame_records.activity_of(record)
            identifier = _text(activity.fields[1])
            born.add(identifier)
            gone.discard(identifier)
            if activity.fields[5] == GUI_TOOL:
                interfaces.add(identifier)
        elif label == frame_records.LABEL_ACTIVITY_REMOVED:
            identifier = _text(record.fields[1])
            gone.add(identifier)
            born.discard(identifier)
    return frozenset(born), frozenset(gone), frozenset(interfaces)


async def _delta(index, entry):
    if entry.delta is None:
        values, _ = kernel_deserialize_non_atomic(await frame_bytes(index, entry))
        entry.delta = activities_delta(entry.kind, values[1:])
    return entry.delta


async def interface_exists(index, position):
    """Была ли в мире кадра позиции хоть одна активность интерфейса (тул `launch_gui`): I группы + рождения и смерти P
    до позиции. Только справка фронтенду."""
    start = index.group(position)
    if start is None:
        return False
    entries = index.snapshot()
    first = await _delta(index, entries[start])
    alive, interfaces = set(first[0]), set(first[1])
    for entry in entries[start + 1:position + 1]:
        born, gone, born_interfaces = await _delta(index, entry)
        alive -= gone
        alive |= born
        interfaces |= born_interfaces
    return bool(alive & interfaces)