# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Согласование метки сжатия с живыми операциями после применения I и P."""
from kernel.modules.errors import ModuleUnloadingError
from modules.compress import state

RESTORED_EVENTS = (
    'after_kernel_create_agent_activity_atomic',
    'after_kernel_create_tool_activity_atomic',
    'after_kernel_create_agent_room_atomic',
    'after_kernel_create_tool_room_atomic',
)
EMITS = ('before_kernel_change_activity_meta_atomic', 'after_kernel_change_activity_meta_atomic')


def on_snapshot_loading(payload):
    state.RESTORED.clear()
    return None


def on_activity_created(payload):
    if not payload.restored:
        return None
    ctx = state.CTX
    for identifier in (payload.activity_id, payload.root_activity_id):
        if identifier is not None:
            activity = ctx.kernel_find_activity_atomic(identifier)
            if activity is not None:
                state.RESTORED.set(identifier, activity)
    return None


def on_snapshot_loaded(payload):
    restored = state.RESTORED.values_snapshot()
    state.RESTORED.clear()
    if restored:
        state.CTX.kernel_spawn_task_non_atomic(reconcile, state.CTX, restored, name='compress.reconcile_snapshot')
    return None


async def reconcile(ctx, restored):
    for activity in restored:
        if not ctx.is_alive:
            return
        try:
            ctx.kernel_call_module_function_atomic('compress', 'compress_update_running', activity)
        except ModuleUnloadingError:
            return
