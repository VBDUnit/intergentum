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
    root, reason = storage.root()
    if root is None:
        model.set_values(**{model.STORAGE: recording.storage_value(False, None, reason)})
    else:
        try:
            async with state.OPERATIONS.held(state.alive):
                await storage.scan()
                model.set_values(**{model.STORAGE: recording.storage_value(True, root),
                                    model.RECORDINGS: recording.recordings_value()})
                if state.SETTINGS.record.autostart and state.RECORDING.get() is None:
                    await recording.start()     # недоступное хранилище: ERROR и модель — внутри `start`
        except OSError as error:
            model.set_values(**{model.STORAGE: recording.storage_value(False, root, str(error))})
    ctx.kernel_spawn_task_non_atomic(manager.time_poll_async, name='recorder: точки по времени')
    await assertions_dump.dump()
    return None


def on_world_paused(payload):
    model.set_values(**{model.PAUSED: True})
    return None


def on_world_resumed(payload):
    model.set_values(**{model.PAUSED: False})
    breakpoints = state.BREAKPOINTS
    if breakpoints is not None:
        breakpoints.clear_hits()
    return None
