# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Задачи ядра — тонкая обёртка над `sync.tasks` с кадром «задача» в контексте действия (арх 040 §2.1).

Любую asyncio-задачу ядро ставит только отсюда: внутри задачи первым делом пушится кадр `ActionFrame`
вида `task` поверх копии стека постановщика — всё, что выше него в стеке, исполняется в корутине;
вложенные задачи дают несколько таких кадров. Слой `sync/` про кадры не знает (он ниже ядра), поэтому
кадр ставит эта обёртка, а не `sync.tasks`.

Здесь же — единственная дверь «поставить сейчас или по сигналу» (`schedule_or_defer_kernel_task`): цикл известен —
задача ставится; сигнала «цикл запущен» (070 §2 шаг 7) не было, а цикл уже работает — ядро прицепляется к нему
само и шумит одним оповещением `kernel.loop_auto_attached`; цикла нет — задача ложится в очередь отложенных
`Kernel` (`Kernel.try_defer_task`: проверка и постановка неделимы против сигнала), которую сигнал стравливает первой,
до обхода подсистем. Менеджеры своих очередей и страховок не держат; дверь говорит с `Kernel` только публично.
"""
import asyncio
import contextvars

from kernel.action_context import ActionFrame, FRAME_TASK, frame_scope
from kernel.atomic import detached_context
from kernel.notifications import SEVERITY_WARNING
from sync.tasks import TaskHandle, schedule_task


async def _framed(name, fn, args):
    with frame_scope(ActionFrame(kind=FRAME_TASK, entity=name)):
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


def spawn_detached_kernel_task(fn, *args, name, loop, on_done=None):
    """Задача ядра с отсоединённым контекстом (`detached_context`): для постановки из-под замка и из таймеров
    подсистем — кадры постановщика едут в задачу, флаги замка и обработчика нет."""
    return spawn_kernel_task(fn, *args, name=name, loop=loop, on_done=on_done, context=detached_context())


def schedule_or_defer_kernel_task(kernel, handle, fn, args, *, context, reason):
    """Поставить `fn(*args)` задачей ядра сейчас, если цикл известен; иначе — прицепиться к работающему циклу
    (страховка встраивания, 070 §2 шаг 7 — с оповещением `kernel.loop_auto_attached`, `reason` — при чём это
    случилось, в предложном падеже) либо отложить до сигнала «цикл запущен». Возвращает ту же ручку."""
    loop = kernel.event_loop
    if loop is None and asyncio._get_running_loop() is not None:
        kernel.kernel_attach_event_loop_non_atomic()
        kernel.notifications.kernel_notify_atomic(
            SEVERITY_WARNING, 'kernel.loop_auto_attached',
            f'ядро прицепилось к работающему циклу само при {reason}: сигнал '
            f'kernel_attach_event_loop_non_atomic() не был дан', source='kernel')
        loop = kernel.event_loop
    if loop is None:
        deferred, loop = kernel.try_defer_task(handle, fn, args, context)
        if deferred:
            return handle
    schedule_kernel_task(handle, fn, args, loop, context)
    return handle
