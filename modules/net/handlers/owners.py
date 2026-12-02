# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сторож утечек (арх net §10 «Владение ресурсами», §16): владелец ресурса умер — ресурсы закрываются.

Асинхронные обработчики (реакция содержательная — акт; вмешиваться во время события незачем). Цепочка воздействий
(навык `event-handlers` §7): обработчик → приватный акт `net.resources.release` → пара событий этого акта → на неё
стоковые модули не подписаны (подписка на события актов — только с согласования архитектора) → затухает. Повтор по
тому же владельцу идемпотентен: ресурсов уже нет, акт закрывает ноль."""
from kernel.notifications import SEVERITY_INFO
from modules.net import state
from modules.net.acts import RELEASE_ACT
from modules.net.acts.resources import OWNER_EXECUTION, OWNER_MODULE

#: События, которые порождает обработчик (декларация `emits`, навык `event-handlers` §7): пара асинхронного акта.
EMITS = ('async_act_run_before_non_atomic', 'async_act_run_after_non_atomic')


async def _release(kind, owner):
    ctx = state.CTX
    if ctx is None or owner is None:
        return None                                  # модуль выгружается: ресурсы закрыла подготовка к выгрузке
    closed = (await ctx.kernel_get_act_atomic(RELEASE_ACT).run_async(kind, owner)).value
    if closed:
        ctx.kernel_notify_atomic(SEVERITY_INFO, 'net.resources_released',
                                 f'владелец {kind} {owner} ушёл: закрыто ресурсов — {closed}')
    return None


async def release_execution(number):
    return await _release(OWNER_EXECUTION, str(number))


async def on_execution_ended(payload):
    """Исполнение тула кончилось (тело вернулось или пережило удаление активности): закрыть его ресурсы."""
    return await release_execution(payload.execution_number)


async def on_module_unloaded(payload):
    """Модуль-владелец выгружен: закрыть ресурсы, открытые его задачами и обработчиками."""
    if payload.module == 'net':
        return None
    return await _release(OWNER_MODULE, payload.module or None)
