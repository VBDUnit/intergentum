# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Жизненный цикл и пауза мира (ТЗ `TZ_module_recorder` §6.4, §7.1, §8).

«Все модули загружены» — дамп утверждений (если включён, `assertions_dump`), скан записей корня (рабочую папку ведёт
модуль файлов: в `init` её ещё может не быть), запись с порога при `[record].autostart` (арх: «стартует функцией или
настройкой»; хранилище известно только здесь — значит, и старт здесь, сразу за сканом, тем же путём, что
`recorder_start_recording`) и опрос точек по времени.
Пауза и её снятие — ключ модели `paused` (паузу мог поставить кто угодно); снятие гасит подсветку сработавших точек."""
from modules.recorder import assertions_dump, model, recording, state, storage
from modules.recorder.breakpoints import manager

EMITS = ()


async def on_all_modules_loaded(payload):
    ctx = state.CTX
    if ctx is None:
        return None
    model.set_values(**{model.PAUSED: ctx.kernel_is_world_paused_atomic()})
    await scan_catalog(autostart=True)
    ctx.kernel_spawn_task_non_atomic(manager.time_poll_async, name='recorder: точки по времени')
    await assertions_dump.dump()
    return None


async def scan_catalog(autostart=False):
    model.set_values(catalog_scan={'phase': 'scanning'})
    def progress(processed, total):
        model.set_values(catalog_scan={'phase': 'scanning', 'processed': processed, 'total': total})

    root, reason = storage.root()
    try:
        if root is None:
            raise OSError(reason)
        await storage.scan(progress)
    except OSError as error:
        model.set_values(catalog_scan={'phase': 'error', 'error': str(error)},
                         storage=recording.storage_value(False, root, str(error)))
        return
    model.set_values(catalog_scan={'phase': 'ready'}, recordings=recording.recordings_value(),
                     storage=recording.storage_value(True, root))
    if autostart and state.SETTINGS.record.autostart:
        async with state.OPERATIONS.held(state.alive):
            if state.RECORDING.get() is None and not state.WINDOWS.size():
                try:
                    await recording.start()
                except OSError:
                    pass  # start уже опубликовал причину недоступности хранилища


def on_world_paused(payload):
    model.set_values(**{model.PAUSED: True})
    return None


def on_world_resumed(payload):
    model.set_values(**{model.PAUSED: False})
    breakpoints = state.BREAKPOINTS
    if breakpoints is not None:
        breakpoints.clear_hits()
    return None
