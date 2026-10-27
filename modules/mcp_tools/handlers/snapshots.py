# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сироты запросов к модели после загрузки снимка (арх §4 `restore_state`): комната `mcp_sampling=true`, влитая из
снимка, отвечать некому — её адресат, сессия сервера, восстановление не пережил (сервер, если жив, повторит запрос
сам). Рождение влитой комнаты (`restored=True`) — запомнить; «снимок загружен» — снести задачей модуля, вне замка,
с INFO `mcp_tools.sampling_orphan_dropped`."""
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.notifications import SEVERITY_INFO
from modules.mcp_tools import state
from modules.mcp_tools.feedback.sampling import SAMPLING_META

EMITS = ()


def on_room_created(payload):
    if payload.restored and payload.activity_id is not None and state.RESTORED_ROOMS is not None:
        state.RESTORED_ROOMS.set(payload.activity_id.value, payload.activity_id)
    return None


def on_snapshot_loaded(payload):
    ctx = state.CTX
    if ctx is not None and state.RESTORED_ROOMS is not None and state.RESTORED_ROOMS.size():
        ctx.kernel_spawn_task_non_atomic(drop_orphans, name='mcp: сироты запросов к модели')
    return None


async def drop_orphans():
    ctx = state.CTX
    for key, room_id in state.RESTORED_ROOMS.snapshot():
        state.RESTORED_ROOMS.try_remove(key)
        room = ctx.kernel_find_activity_atomic(room_id)
        if room is None:
            continue
        found, marked = room.meta.try_get(AREA_SEMILOCAL, SAMPLING_META)
        if not (found and marked is True):
            continue
        ctx.kernel_notify_atomic(SEVERITY_INFO, 'mcp_tools.sampling_orphan_dropped',
                                 f'комната запроса к модели {room_id.value} влита из снимка — снесена: ответ отдавать '
                                 f'некому')
        await ctx.kernel_delete_activity_async(room_id, cancel=True)
    return None
