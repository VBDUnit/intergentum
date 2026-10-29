# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сироты после загрузки снимка (арх §4 `restore_state`): служебная комната `effector_service=true`, влитая из
снимка, ждать некому — вызов эффектора не пережил восстановление. Рождение влитой комнаты (`restored=True`) —
запомнить; «снимок загружен» — снести задачей модуля, вне замка, с INFO `inference_effectors.orphan_dropped`. Живые
комнаты при добавлении снимка не влиты — не трогаются."""
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.notifications import SEVERITY_INFO
from modules.inference_effectors import room, state

EMITS = ()


def on_room_created(payload):
    if payload.restored and payload.activity_id is not None and state.RESTORED_ROOMS is not None:
        state.RESTORED_ROOMS.set(payload.activity_id.value, payload.activity_id)
    return None


def on_snapshot_loaded(payload):
    ctx = state.CTX
    if ctx is not None and state.RESTORED_ROOMS is not None and state.RESTORED_ROOMS.size():
        ctx.kernel_spawn_task_non_atomic(drop_orphans, name='inference_effectors: сироты служебных комнат')
    return None


async def drop_orphans():
    ctx = state.CTX
    for key, room_id in state.RESTORED_ROOMS.snapshot():
        state.RESTORED_ROOMS.try_remove(key)
        found_room = ctx.kernel_find_activity_atomic(room_id)
        if found_room is None:
            continue
        found, marked = found_room.meta.try_get(AREA_SEMILOCAL, room.EFFECTOR_SERVICE_KEY)
        if not (found and marked is True):
            continue
        ctx.kernel_notify_atomic(SEVERITY_INFO, 'inference_effectors.orphan_dropped',
                                 f'служебная комната эффектора {room_id.value} влита из снимка — снесена: ответ '
                                 f'забирать некому')
        await ctx.kernel_delete_activity_async(room_id, cancel=True)
    return None
