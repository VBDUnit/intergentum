# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Идущая запись (ТЗ `TZ_module_recorder` §3).

Контекст захвата — с опциями окна gui, но на весь мир: `through`, состояния модулей, тела отложенными (их файлами по
знаку пишет дверь ядра один раз), шапка тела в кадре, оповещения; полный кадр — счётчиком контекста. Тикер — на
реальных часах (частота записи — срок внешней среды, не мира: монтаж паузы в запись не пишется, такт на паузе
пропускается). Пустой P на диск не идёт. Кадр пишется во временное имя и переименовывается — читатели видят только
целые файлы. Старт, стоп и прочие операции над записями — под `state.OPERATIONS` (вызывающий)."""
import os

from kernel.notifications import SEVERITY_ERROR, SEVERITY_INFO
from kernel.snapshots.settings import CaptureSettings
from sync.async_floor import AsyncManualResetEvent

from modules.recorder import model, state, storage

#: Модель вкладки о счётчике кадров — не чаще раза в секунду (P окна не едет каждые 100 мс).
MODEL_PERIOD = 1.0


class FinalizationError(RuntimeError):
    """Писатель не успел завершить запись до выгрузки модуля."""


class Session:
    def __init__(self, index, context):
        self.index = index
        self.context = context
        self.stop = AsyncManualResetEvent(f'recorder.session.{index.name}')
        self.task = None
        self.done = AsyncManualResetEvent(f'recorder.session.{index.name}.done')
        self.frames = 0
        self.last_time = ''
        self.since_model = 0.0
        self.failed = None

    def value(self):
        return {'id': self.index.name, 'frames': self.frames, 'started': self.index.snapshot()[0].time
                if self.index.count() else None, 'last': self.last_time or None}


def capture_settings():
    return CaptureSettings(rooms=None, through=True, module_state=True, bodies='skip', bodies_head=True,
                           notifications=True, i_frame_interval=state.SETTINGS.record.i_every_frames)


def storage_value(ok, root=None, reason=None):
    return {'ok': ok, 'root': root, 'reason': reason}


async def start():
    """Начать запись → `Session`; уже идёт — `RuntimeError`; корень недоступен — `OSError` (+ ERROR, модель)."""
    ctx = state.CTX
    if state.RECORDING.get() is not None:
        raise RuntimeError('запись уже идёт')
    moment = ctx.kernel_get_coarse_time_atomic().local
    try:
        index = await storage.create_recording(moment)
    except OSError as error:
        root, _ = storage.root()
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'recorder.storage_unavailable', {'root': root, 'reason': str(error)})
        model.set_values(**{model.STORAGE: storage_value(False, root, str(error))})
        raise
    model.set_values(**{model.STORAGE: storage_value(True, os.path.dirname(index.path))})
    context = ctx.kernel_create_capture_context_atomic(capture_settings())
    session = Session(index, context)
    try:
        index.source_version = ctx.kernel_get_version_atomic()
        await storage.write_versions(index.path, index.source_version)
        _, first = await context.capture_i_frame_async()
        await write(session, first)
    except BaseException:
        ctx.kernel_release_capture_context_atomic(context)
        await storage.delete(index)
        raise
    state.RECORDING.set(session)
    session.task = ctx.kernel_spawn_task_non_atomic(run_async, session, name=f'recorder: запись {index.name}')
    model.set_values(**{model.RECORDING: session.value(), model.RECORDINGS: recordings_value()})
    ctx.kernel_notify_atomic(SEVERITY_INFO, 'recorder.recording_started', {'recording': index.name})
    return session


async def stop(*, require_finalized=False):
    """Остановить запись и освободить контекст. При перемотке ошибка записи прерывает замещение мира."""
    session = state.RECORDING.get()
    if session is None:
        return False
    session.stop.set()
    while not await session.done.try_wait_for(1.0):
        if not state.alive():
            if require_finalized:
                raise FinalizationError('писатель ещё работает, модуль выгружается')
            break
    await _finish(session)
    if require_finalized and session.failed is not None:
        raise session.failed
    return True


async def _finish(session):
    ctx = state.CTX
    if state.RECORDING.compare_exchange(session, None) is not session:
        return
    try:
        if session.failed is None:
            frame = await session.context.capture_frame_async()
            await write(session, frame)
    except OSError as error:
        _write_failed(session, error)
    finally:
        ctx.kernel_release_capture_context_atomic(session.context)
        model.set_values(**{model.RECORDING: None, model.RECORDINGS: recordings_value()})
    ctx.kernel_notify_atomic(SEVERITY_INFO, 'recorder.recording_stopped',
                             {'recording': session.index.name, 'frames': session.frames})


def _write_failed(session, error):
    session.failed = error
    state.CTX.kernel_notify_atomic(SEVERITY_ERROR, 'recorder.frame_write_failed',
                                   {'recording': session.index.name, 'reason': str(error)})


async def write(session, frame):
    """Кадр на диск (пустой P — нет); индекс и счётчик. Отпускает кадр всегда."""
    try:
        if frame.is_degenerate:
            return
        time = storage.time_text(frame.time)
        if session.last_time and time < session.last_time:
            time = session.last_time                    # часы прыгнули назад: имя не меньше прежнего
        name = storage.frame_name(time, frame.number, frame.kind)
        path = os.path.join(session.index.path, name)
        temp = path + storage.TEMP_SUFFIX
        await state.CTX.kernel_write_snapshot_async(frame, temp, session.index.bodies)
        await storage.run_act(storage.RENAME_ACT, temp, path)
        session.index.entries.append(storage.Entry(time, frame.number, frame.kind, name))
        session.frames += 1
        session.last_time = time
    finally:
        frame.release()


async def run_async(session):
    """Тикер записи. Ошибка записи кадра — запись останавливается сама (ERROR)."""
    ctx = state.CTX
    period = 1.0 / state.SETTINGS.record.fps
    try:
        while not session.stop.is_set() and state.alive():
            if await session.stop.try_wait_for(period):
                break
            if ctx.kernel_is_world_paused_atomic():
                continue                                # на паузе кадры не снимаются (канон §8б)
            frame = await session.context.capture_frame_async()
            try:
                await write(session, frame)
            except OSError as error:
                _write_failed(session, error)
                break
            session.since_model += period
            if session.since_model >= MODEL_PERIOD:
                session.since_model = 0.0
                model.set_values(**{model.RECORDING: session.value()})
    finally:
        session.done.set()
    if session.failed is not None:
        async with state.OPERATIONS.held(state.alive):
            await _finish(session)


def recordings_value():
    """Ключ модели о списке записей: сколько и версия списка (сам список вкладка берёт страницами)."""
    return {'count': len(storage.recordings()), 'version': state.LIST_VERSION.increment() + 1}
