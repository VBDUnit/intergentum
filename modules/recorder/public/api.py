# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции для оператора и других модулей (ТЗ `TZ_module_recorder` §9.2; канон §8, урезанный).

Вкладка (`tabs.py`) зовёт те же функции. Отказ по вине вызвавшего — `ValueError`/`RuntimeError` с понятным текстом
(окно gui покажет его человеку). Операции над записями — по одной (`state.OPERATIONS`)."""
from kernel.modules import RemoteControl
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from kernel.serialization.errors import SerializationError
from kernel.snapshots.model import SnapshotLoadError

from modules.recorder import instant, model, pack, playback, reading, recording, seek, state, storage

#: Потолок страницы списка записей.
PAGE_LIMIT = 200


async def recorder_start_recording():
    """Начать запись → id записи."""
    async with state.OPERATIONS.held(state.alive):
        return (await recording.start()).index.name


async def recorder_stop_recording():
    """Остановить запись → шла ли."""
    async with state.OPERATIONS.held(state.alive):
        return await recording.stop()


async def recorder_list_recordings(start=0, count=50):
    """Страница списка записей, новые первыми → `{total, items: [{id, frames, started, ended, recording, packed}]}`."""
    return await recording_page(start, count, refresh_archives=True)


async def refresh_archive_flags():
    """Один листинг корня учитывает также архивы, добавленные или убранные вне рекордера."""
    root, _ = storage.root()
    if root is None:
        return
    version = state.LIST_VERSION.get()
    try:
        entries = await storage.run_act(storage.LIST_ACT, root)
    except FileNotFoundError:
        entries = ()
    if state.LIST_VERSION.get() != version:
        return  # состояние упаковки изменилось, пока читался каталог
    archives = {item.name for item in entries if item.is_file and item.name.endswith(pack.SUFFIX)}
    for index in state.INDEXES.values_snapshot():
        index.packed = index.name + pack.SUFFIX in archives


async def recording_page(start, count, *, refresh_archives):
    if type(start) is not int or start < 0 or type(count) is not int or not 0 < count <= PAGE_LIMIT:
        raise ValueError(f'страница — from ≥ 0 и 0 < count ≤ {PAGE_LIMIT}')
    if refresh_archives:
        await refresh_archive_flags()
    found = storage.recording_names()
    live = state.RECORDING.get()
    items = []
    for name in found[start:start + count]:
        index = playback.index_of(name)
        if index is None:
            continue
        item = index.summary()
        item['recording'] = live is not None and live.index is index
        item['packed'] = index.packed
        items.append(item)
    return {'total': len(found), 'items': items}


async def recorder_pack_recording(name):
    """Упаковать запись в `recordings/<запись>.tar.xz` задачей модуля → `{'archive': путь}` сразу; ход — в модели вкладки
    (`packing`), итог — оповещением. Идущую, неизвестную и уже пакуемую — отказ."""
    index = playback.index_of(name)
    if index is None:
        raise ValueError(f'записи {name!r} нет')
    live = state.RECORDING.get()
    if live is not None and live.index is index:
        raise RuntimeError('запись идёт — сначала остановите её')
    if index.name in (model.get(model.PACKING) or {}):
        raise RuntimeError(f'запись {index.name} уже упаковывается')
    pack.publish(index.name, 0)
    state.CTX.kernel_spawn_task_non_atomic(_pack_task, index, name=f'recorder.pack {index.name}')
    return {'archive': pack.archive_path(index)}


async def recorder_download_recording(name):
    """Описание готового архива записи для скачивания окном gui → `{'download': {ref, name, size, type}}`; архива нет
    или запись пакуется — отказ."""
    index = playback.index_of(name)
    if index is None:
        raise ValueError(f'записи {name!r} нет')
    if index.name in (model.get(model.PACKING) or {}):
        raise RuntimeError(f'запись {index.name} ещё упаковывается')
    size = await pack.archive_size(index)
    if size is None:
        raise RuntimeError(f'записи {index.name} нет архива — сначала упакуйте её (⤓)')
    return {'download': {'ref': index.name, 'name': index.name + pack.SUFFIX, 'size': size,
                         'type': pack.ARCHIVE_TYPE}}


async def _pack_task(index):
    ctx = state.CTX
    try:
        result = await pack.pack(index)
    except OSError as error:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'recorder.pack_failed',
                                 {'recording': index.name, 'reason': f'{type(error).__name__}: {error}'})
    else:
        index.packed = True
        ctx.kernel_notify_atomic(SEVERITY_INFO, 'recorder.recording_packed', {'recording': index.name, **result})
    finally:
        pack.publish(index.name, None)
        model.set_values(**{model.RECORDINGS: recording.recordings_value()})


async def recorder_delete_recording(name):
    """Удалить запись; идущую — отказ. Окна, смотревшие её, на следующем запросе кадров получат `gone`."""
    async with state.OPERATIONS.held(state.alive):
        index = playback.index_of(name)
        if index is None:
            raise ValueError(f'записи {name!r} нет')
        live = state.RECORDING.get()
        if live is not None and live.index is index:
            raise RuntimeError('запись идёт — сначала остановите её')
        if instant.uses_recording(index):
            raise RuntimeError('из записи готовится мгновенный снимок')
        frames = index.count()
        await storage.delete(index)
        playback.forget_recording(index.name)
        model.set_values(**{model.RECORDINGS: recording.recordings_value()})
        state.CTX.kernel_notify_atomic(SEVERITY_INFO, 'recorder.recording_deleted',
                                       {'recording': index.name, 'frames': frames})
        return True


async def recorder_seek(name, position):
    """Перемотать мир на кадр записи. Текущая запись прекращается, файлы сохраняются, мир остаётся на паузе."""
    if type(position) is not int:
        raise ValueError(f'position — целое, получено {position!r}')
    async with state.OPERATIONS.held(state.alive):
        return await seek.return_here(name, position)


def recorder_set_breakpoint(params):
    """Поставить точку останова → id; негодные параметры — `ValueError` с текстом."""
    return state.BREAKPOINTS.add(params)


def recorder_remove_breakpoint(identifier):
    return state.BREAKPOINTS.remove(identifier)


def recorder_toggle_breakpoint(identifier, enabled):
    if not isinstance(enabled, bool):
        raise ValueError('enabled — да/нет')
    try:
        state.BREAKPOINTS.toggle(identifier, enabled)
    except KeyError:
        raise ValueError(f'точки {identifier!r} нет') from None
    return True


def recorder_list_breakpoints():
    return [item.value() for item in state.BREAKPOINTS.ordered()]


def recorder_get_state():
    """Пауза, идущая запись, хранилище — как в модели вкладки."""
    return {'paused': state.CTX.kernel_is_world_paused_atomic(), 'recording': model.get(model.RECORDING),
            'storage': model.get(model.STORAGE)}


async def recorder_get_trace_info(directory_path):
    """Сведения о записи по пути её папки (чужая запись — не из своего списка): кадров, позиции полных, время
    первого и последнего, байт на диске, тел. Не запись — `ValueError` с текстом."""
    return await reading.trace_info(directory_path)


async def recorder_get_frame(directory_path, frame_index, feeds=True, meta_keys=()):
    """Мир на кадре `frame_index` записи по пути её папки: активности, глобальные и (`feeds`) ленты; для каждого чанка
    доступны ID и ссылка. Из меты сообщений и чанков возвращаются только ключи `meta_keys`. Мир системы не трогается."""
    return await reading.frame(directory_path, frame_index, feeds, tuple(meta_keys or ()))


async def recorder_prepare_position(directory_path, frame_index, *, room_path=()):
    """Подготовить факты выбранной позиции для проверок. Пустой room_path выбирает главный мир записи."""
    return await reading.prepare_position(directory_path, frame_index, room_path)


def recorder_prepare_position_frames(frames, previous=None, *, progress: RemoteControl = None):
    """Факты из I/P в памяти или продолжение `previous` новыми P. Результат годится только для чтения."""
    if not frames:
        return previous
    try:
        if previous is None and state.POSITION_CACHE is not None:
            return state.POSITION_CACHE.prepare(frames, progress=progress)
        return reading.prepare_position_frames(frames, previous, progress=progress)
    except (reading.TraceReadError, SnapshotLoadError, SerializationError):
        return None


async def recorder_get_records(directory_path, kinds=(), start=0, count=200):
    """Записи между кадрами записи по пути её папки по порядку, куском `[start, start + count)`: оповещения, рождения
    и смерти активностей, сообщения, мета, глобальные (`kinds` — каких; пусто — всех). → `{total, records}`."""
    return await reading.records(directory_path, tuple(kinds or ()), start, count)


#: (имя, функция, описание, класс) — регистрирует `main.py`.
def registrations():
    from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
    return (
        ('recorder_start_recording', recorder_start_recording, 'начать запись мира → id записи', FUNCTION_ASYNC),
        ('recorder_stop_recording', recorder_stop_recording, 'остановить запись → шла ли', FUNCTION_ASYNC),
        ('recorder_list_recordings', recorder_list_recordings, 'страница списка записей', FUNCTION_ASYNC),
        ('recorder_delete_recording', recorder_delete_recording, 'удалить запись (не идущую)', FUNCTION_ASYNC),
        ('recorder_pack_recording', recorder_pack_recording, 'упаковать запись в .tar.xz рядом с ней', FUNCTION_ASYNC),
        ('recorder_download_recording', recorder_download_recording,
         'описание готового архива записи для скачивания окном gui', FUNCTION_ASYNC),
        ('recorder_seek', recorder_seek, 'перемотать мир на кадр записи; мир остаётся на паузе', FUNCTION_ASYNC),
        ('recorder_set_breakpoint', recorder_set_breakpoint, 'поставить точку останова → id', FUNCTION_NON_ATOMIC),
        ('recorder_remove_breakpoint', recorder_remove_breakpoint, 'снять точку останова', FUNCTION_NON_ATOMIC),
        ('recorder_toggle_breakpoint', recorder_toggle_breakpoint, 'включить или выключить точку останова',
         FUNCTION_NON_ATOMIC),
        ('recorder_list_breakpoints', recorder_list_breakpoints, 'перечень точек останова', FUNCTION_ATOMIC),
        ('recorder_get_state', recorder_get_state, 'пауза, идущая запись, хранилище', FUNCTION_ATOMIC),
        ('recorder_get_trace_info', recorder_get_trace_info, 'сведения о записи по пути её папки', FUNCTION_ASYNC),
        ('recorder_get_frame', recorder_get_frame, 'мир на кадре записи по пути её папки (мир системы не трогается)',
         FUNCTION_ASYNC),
        ('recorder_prepare_position', recorder_prepare_position,
         'подготовить факты мира на позиции для исторических проверок', FUNCTION_ASYNC),
        ('recorder_prepare_position_frames', recorder_prepare_position_frames,
         'подготовить факты мира из I/P в памяти или применить новые P к прежней позиции', FUNCTION_NON_ATOMIC),
        ('recorder_get_records', recorder_get_records,
         'записи между кадрами записи по пути её папки (оповещения, активности, сообщения, мета) кусками',
         FUNCTION_ASYNC),
    )
