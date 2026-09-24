# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Задачи ядра — тонкая обёртка над `sync.tasks` с кадром «задача» в контексте действия (арх 040 §2.1).

Любую asyncio-задачу ядро ставит только отсюда: внутри задачи первым делом пушится кадр `ActionFrame`
вида `task` поверх копии стека постановщика — всё, что выше него в стеке, исполняется в корутине;
вложенные задачи дают несколько таких кадров. Слой `sync/` про кадры не знает (он ниже ядра), поэтому
кадр ставит эта обёртка, а не `sync.tasks`.
"""
import contextvars

from kernel.action_context import ActionFrame, frame_scope
from sync.tasks import TaskHandle, schedule_task


async def _framed(name, fn, args):
    with frame_scope(ActionFrame(kind='task', entity=name)):
        return await fn(*args)


def schedule_kernel_task(handle, fn, args, loop, context):
    """Поставить `fn(*args)` задачей ядра в `loop` с контекстом `context`; внутри задачи — кадр «задача»."""
    if not isinstance(handle, TaskHandle):
        raise TypeError('schedule_kernel_task ждёт TaskHandle')
    return schedule_task(handle, _framed, (handle.name, fn, args), loop, context)


def spawn_kernel_task(fn, *args, name, loop, on_done=None, context=None):
    """Создать ручку и поставить задачу ядра; контекст — снимок текущего, если не передан."""
    handle = TaskHandle(name, on_done)
    schedule_kernel_task(handle, fn, args, loop, context if context is not None else contextvars.copy_context())
    return handle
