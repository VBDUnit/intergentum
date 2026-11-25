# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Передать приложение от отменённого тела к синхронному финалу той же активности."""
import asyncio
from contextvars import ContextVar

from kernel.entities.meta import AREA_GLOBAL
from kernel.tools import OUTCOME_STOPPED, STOP_CANCELLED, STOP_TIMEOUT
from modules.typhon_heavy import state

_PENDING = ContextVar('typhon_heavy_stopped_answer', default=None)


class _Pending:
    def __init__(self, activity, message):
        self.task = asyncio.current_task()
        self.activity = activity
        self.message = message

    def take(self):
        activity, message = self.activity, self.message
        # Копии контекста держат тот же контейнер.
        self.task = self.activity = self.message = None
        return activity, message


def remember(activity, message, group):
    message.meta.set(AREA_GLOBAL, 'forward_group', group)
    message.meta.set(AREA_GLOBAL, 'no_forward', True)
    _PENDING.set(_Pending(activity, message))


def on_tool_finished(payload):
    if payload.tool_name != 'run_python' or payload.outcome != OUTCOME_STOPPED:
        return
    pending = _PENDING.get()
    if pending is None or pending.task is not asyncio.current_task():
        return
    if pending.activity is None or pending.activity.id != payload.activity_id:
        return
    activity, message = pending.take()
    _PENDING.set(None)
    if payload.stop_reason not in (STOP_CANCELLED, STOP_TIMEOUT):
        return
    ctx = state.CTX
    if ctx is not None and ctx.is_alive and ctx.kernel_find_activity_atomic(payload.activity_id) is activity:
        ctx.kernel_add_message_atomic(activity.id, message)
