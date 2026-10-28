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

Упавшая задача не молчит (ТЗ 1.15е-0 §1; плашка п.8): ручке без своего доклада (`handles_failure`) дверь ставит
обработчик падения по умолчанию — доклад воронкой классом `internal_kernel_error` (заход 1.16; у ядра без воронки —
ERROR `kernel.task_failed`) с именем задачи и ошибкой; отмена — штатный финал;
после остановки ядра оповещений нет (кольцо мёртво).
"""
#: MECHANISM: Потоки и задачи
import contextvars

from kernel.action_context import KERNEL_IDENTITY, ActionFrame, FRAME_TASK, frame_scope
from kernel.atomic import detached_context
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from sync.base import running_loop_or_none
from sync.tasks import TaskHandle, schedule_task, spawn_task


async def _framed(name, fn, args):
    from kernel.events.cascade import start_new_chain   # пакет событий сам стоит на задачах ядра — импорт здесь
    start_new_chain()                                    # асинхронное звено рвёт цепочку событий (050 §5)
    with frame_scope(ActionFrame(kind=FRAME_TASK, entity=name)):
        return await fn(*args)


def schedule_kernel_task(handle, fn, args, loop, context):
    """Поставить `fn(*args)` задачей ядра в `loop` с контекстом `context`; внутри задачи — кадр «задача»."""
    if not isinstance(handle, TaskHandle):
        raise TypeError('schedule_kernel_task ждёт TaskHandle')
    return schedule_task(handle, _framed, (handle.name, fn, args), loop, context)


def report_failed_task(kernel, handle):
    """Доклад ядра о задаче, упавшей без своего разбора (080 §2 п.2): упало само ядро — `internal_kernel_error`,
    виновник `kernel`; у ядра без воронки (тесты подсистем) — ERROR `kernel.task_failed`, как до неё. Его зовёт доклад
    по умолчанию и ручка, чей `on_done` разбирает исход сам, — на исход, которого она не знает."""
    if not kernel.is_alive():
        return
    error = handle.error
    if kernel.errors_or_none is None:
        kernel.notifications.kernel_notify_atomic(
            SEVERITY_ERROR, 'kernel.task_failed',
            f'задача ядра «{handle.name}» упала: {type(error).__name__}: {error}', source='kernel')
        return
    from kernel.errors.boundary import report_boundary
    from kernel.errors.kinds import ErrorKind
    report_boundary(kernel, error, ErrorKind.INTERNAL_KERNEL_ERROR, culprit=KERNEL_IDENTITY,
                    where=f'задача ядра «{handle.name}»')


def report_task_failure(kernel, handle):
    """Поставить ручке доклад о падении по умолчанию (`report_failed_task`). Ручка, чей `on_done` докладывает сам
    (`handles_failure=True`), остаётся без него — иначе доклад был бы двойным."""
    return handle.set_failure_handler(lambda failed: report_failed_task(kernel, failed))


def awaited_task_handle(name):
    """Ручка задачи, исход которой разбирает ожидающий (ТЗ 1.15ж, пакет 3.2: WP-02): ошибка уже доставлена ждущему
    `result`/`result_async` — доклада ядра о «фоновой» задаче нет (канон 080 §2 п.2 — доклад только задачам без явного
    ожидания)."""
    handle = TaskHandle(name)
    handle.set_failure_handler(lambda failed: None)
    return handle


def spawn_task_without_kernel(fn, *args, name):
    """Задача стороны без ядра (воркер, приёмопередатчик без ядра): докладывать некому, исход разбирает вызывающий.
    Единственная дверь голой постановки слоя вне `kernel/tasks.py` (правило линтера `kernel_bare_task`)."""
    return spawn_task(fn, *args, name=name)


def spawn_kernel_task(fn, *args, name, loop, on_done=None, context=None, kernel=None):
    """Создать ручку и поставить задачу ядра; контекст — снимок текущего, если не передан; `kernel` — поставить доклад
    о падении по умолчанию (без ядра докладывать некому — вызывающий отвечает сам)."""
    handle = TaskHandle(name, on_done)
    if kernel is not None:
        report_task_failure(kernel, handle)
    schedule_kernel_task(handle, fn, args, loop, context if context is not None else contextvars.copy_context())
    return handle


def spawn_detached_kernel_task(fn, *args, name, loop, on_done=None, kernel=None):
    """Задача ядра с отсоединённым контекстом (`detached_context`): для постановки из-под замка и из таймеров
    подсистем — кадры постановщика едут в задачу, флаги замка и обработчика нет."""
    return spawn_kernel_task(fn, *args, name=name, loop=loop, on_done=on_done, context=detached_context(),
                             kernel=kernel)


def schedule_or_defer_detached_kernel_task(kernel, handle, fn, args, *, reason):
    """`schedule_or_defer_kernel_task` с отсоединённым контекстом (`detached_context`): одна дверь для постановки из
    потоков читателей каналов, из-под замка и из синхронных обработчиков (ТЗ 1.15ж, пакет 3.3: X-13д) — флаги замка
    и обработчика постановщика задаче не принадлежат."""
    return schedule_or_defer_kernel_task(kernel, handle, fn, args, context=detached_context(), reason=reason)


def schedule_or_defer_kernel_task(kernel, handle, fn, args, *, context, reason):
    """Поставить `fn(*args)` задачей ядра сейчас, если цикл известен; иначе — прицепиться к работающему циклу
    (страховка встраивания, 070 §2 шаг 7 — с оповещением `kernel.loop_auto_attached`, `reason` — при чём это
    случилось, в предложном падеже) либо отложить до сигнала «цикл запущен». Возвращает ту же ручку. Ручке без своего
    доклада о падении ставится доклад ядра по умолчанию."""
    report_task_failure(kernel, handle)
    loop = kernel.event_loop
    if loop is None and running_loop_or_none() is not None:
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


async def stop_kernel_timer_async(kernel, timer):
    """Штатная остановка таймера подсистемы (`_shutdown_async`; ТЗ `TZ_kernel_settings_storage_and_timers` §5): такт
    в полёте отменяется и дожидается не дольше периода таймера — синхронная финализация после этого снимает акты и
    ресурсы, которых такт уже не застанет. Часы — акт ядра, актуальность — «ядро живо». Нет таймера — ничего."""
    if timer is None:
        return
    from kernel import system_acts                      # двери времени стоят на актах, акты — на задачах ядра
    await timer.stop_async(within=timer.period, clock=system_acts.monotonic, alive=kernel.is_alive)
