# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подготовка и выдача разового ZIP оператору. Задания принадлежат сессии окна, в снимки не входят."""
import os

from kernel.modules import FUNCTION_ASYNC
from kernel.notifications import SEVERITY_WARNING
from kernel.serialization import SerializationError
from kernel.snapshots import SnapshotError
from kernel.world_lock import WorldLockError
from sync.async_floor import AsyncAutoResetEvent, AsyncLock

from modules.recorder import instant_source, playback, reader_kit, state, storage

ZIP_MODULE = 'archives'
ZIP_FUNCTION = 'archives_write_zip_async'
REF_PREFIX = 'instant:'
KEEP_SECONDS = 300


class Job:
    def __init__(self, ref, name, folder, index, entries, compress, snapshot_version):
        self.ref = ref
        self.name = name
        self.folder = folder
        self.path = os.path.join(folder, name + '.zip')
        self.index = index
        self.entries = entries
        self.snapshot_version = snapshot_version
        self.compress = compress
        self.size = None
        self.error = None
        self.issued = False
        self.offset = 0
        self.closed = False
        self.started = False
        self.task = None
        self.io = AsyncLock('recorder.instant.read')
        self.activity = AsyncAutoResetEvent('recorder.instant.activity')

    def close(self):
        self.closed = True
        self.activity.set()


def _zip_available(ctx):
    return ctx.kernel_module_exists_atomic(ZIP_MODULE) and any(
        spec.name == ZIP_FUNCTION and spec.function_class == FUNCTION_ASYNC
        for spec in ctx.kernel_get_module_public_functions_atomic(ZIP_MODULE))


def _source(context):
    shown = context.get('world_view_shown')
    if context.get('world_view_live') is True:
        return None, ()
    if not isinstance(shown, dict):
        raise ValueError('для снимка требуется подтверждённый кадр или живой мир')
    _, watch, index = playback.current(context)
    if shown.get('source') != watch.recording or shown.get('position') != {'at': watch.position, 'epoch': watch.epoch}:
        raise ValueError('выбранный кадр ещё не показан')
    entries = index.snapshot()
    start = index.group(watch.position)
    if start is None or watch.position >= len(entries):
        raise ValueError('выбранного кадра нет в записи')
    return index, entries[start:watch.position + 1]


async def start(context):
    ctx = state.CTX
    window = playback.window_of(context)
    async with state.OPERATIONS.held(state.alive):
        _, previous = state.INSTANT_JOBS.try_get(window)
        if previous is not None:
            return {'ref': previous.ref, 'existing': True}
        if not _zip_available(ctx):
            raise ValueError('для скачивания снимка нужен модуль архивов с потоковой записью ZIP')
        index, entries = _source(context)
        root, reason = storage.root()
        if root is None:
            raise ValueError(reason)
        moment = ctx.kernel_get_coarse_time_atomic().local
        nonce = ctx.kernel_random_bytes_atomic(12)
        ref = REF_PREFIX + nonce.hex()
        name = f'snapshot_{moment:%Y%m%d_%H%M%S}_{int.from_bytes(nonce, "big")}'
        folder = os.path.join(root, 'snapshots', nonce.hex())
        job = Job(ref, name, folder, index, entries, state.SETTINGS.pack.compress_instant,
                  ctx.kernel_get_version_atomic())
        state.INSTANT_JOBS.set(window, job)
        try:
            job.task = ctx.kernel_spawn_task_non_atomic(_run, window, job, name='recorder: мгновенный снимок')
        except BaseException:
            state.INSTANT_JOBS.try_remove(window)
            raise
    return {'ref': ref}


def _job(context, ref):
    _, job = state.INSTANT_JOBS.try_get(playback.window_of(context))
    if job is None or job.ref != ref or job.closed:
        raise ValueError('мгновенный снимок недоступен')
    return job


def status(context, ref):
    job = _job(context, ref)
    result = _status(job)
    if job.error is not None:
        job.close()
    return result


def _status(job):
    if job.error is not None:
        return {'phase': 'failed', 'error': job.error}
    return {'phase': 'ready' if job.size is not None else 'preparing'}


def current(context):
    """Задание этой сессии, в том числе после повторного открытия вкладки."""
    _, job = state.INSTANT_JOBS.try_get(playback.window_of(context))
    if job is None:
        return None
    if job.closed:
        return {'ref': job.ref, 'phase': 'closing'}
    if job.issued:
        return {'ref': job.ref, 'phase': 'issued'}
    return {'ref': job.ref, **_status(job)}


def describe(context, ref):
    job = _job(context, ref)
    if job.size is None or job.issued:
        raise ValueError('мгновенный снимок ещё готовится или уже выдан')
    job.issued = True
    job.activity.set()
    return {'download': {'ref': ref, 'name': job.name + '.zip', 'size': job.size, 'type': 'application/zip'}}


async def read(context, ref, offset, size):
    job = _job(context, ref)
    async with job.io.held(state.alive):
        if job.closed or not job.issued or offset != job.offset or size <= 0:
            raise ValueError('неверная позиция чтения мгновенного снимка')
        end = min(job.size, offset + size)
        data = await storage.run_act(storage.READ_ACT, job.path, offset, end - offset)
        if len(data) != end - offset:
            raise OSError('временный ZIP мгновенного снимка оборван')
        job.offset = end
        if end == job.size:
            job.close()
        else:
            job.activity.set()
        return data


def window_gone(context):
    _, job = state.INSTANT_JOBS.try_get(playback.window_of(context))
    if job is not None and not job.issued and not job.closed:
        job.close()
        if job.started and job.task is not None:
            job.task.cancel()


def uses_recording(index):
    return any(job.index is index for job in state.INSTANT_JOBS.values_snapshot())


async def _build(job):
    source_folder = os.path.join(job.folder, 'source')
    if job.index is None:
        members = await instant_source.live(source_folder)
    else:
        members = await instant_source.historical(job.index, job.entries)
    if job.closed:
        return
    version = job.snapshot_version if job.index is None else job.index.source_version
    await storage.run_act(storage.CREATE_ACT, source_folder, True)
    metadata = await storage.write_versions(source_folder, version, job.snapshot_version)
    members.append((metadata, storage.TRACE_INFO))
    members = [(path, f'{job.name}/{name}') for path, name in members]
    members.extend(await reader_kit.stage(source_folder))
    ctx = state.CTX
    if not _zip_available(ctx):
        raise ValueError('модуль архивов недоступен')
    size = await ctx.kernel_call_module_function_async(ZIP_MODULE, ZIP_FUNCTION, members, job.path, job.compress)
    await storage.run_act(storage.DELETE_DIR_ACT, source_folder, True)
    job.size = size


async def _wait_for_download(job):
    while not job.closed and state.alive():
        if not await job.activity.try_wait_for(KEEP_SECONDS):
            async with job.io.held(state.alive):
                if not job.activity.try_wait():
                    job.closed = True


async def _run(window, job):
    job.started = True
    try:
        if job.closed:
            return
        try:
            await _build(job)
        except (OSError, SnapshotError, SerializationError, ValueError, WorldLockError) as error:
            job.error = str(error)
            await _remove_folder(job)
        finally:
            job.index = None
            job.entries = ()
        await _wait_for_download(job)
    finally:
        try:
            await _remove_folder(job)
        finally:
            state.INSTANT_JOBS.try_remove(window)


async def _remove_folder(job):
    try:
        if await storage.run_act(storage.EXISTS_ACT, job.folder):
            await storage.run_act(storage.DELETE_DIR_ACT, job.folder, True)
    except OSError as error:
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'recorder.instant_cleanup_failed', {'reason': str(error)})
