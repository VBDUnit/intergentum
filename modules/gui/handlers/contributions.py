# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Все модули загружены» (асинхронно): скан `.gui` всех модулей — набор вкладов приходит один раз (горячей загрузки
модулей нет). Реестр подменяется целиком одним присваиванием: читатель видит либо прежний, либо новый.

Затем — подписка на «набор элементов палитры изменился» у модулей с палитрами (решение архитектора 23.10: пара
`subscribe_/unsubscribe_palette_items_changed_event_atomic` — быстрые синхронные, подписка — запись в реестр модуля).
Обработчик синхронный: уведомление `palette_items_changed {module, palette}` кладётся каждому живому серверу в очередь,
в кольцо его кладёт ближайший такт трансляции."""
import functools

from kernel.modules import FUNCTION_ATOMIC

from modules.gui import state
from modules.gui.contributions.scan import Scanner

SUBSCRIBE = 'subscribe_palette_items_changed_event_atomic'
UNSUBSCRIBE = 'unsubscribe_palette_items_changed_event_atomic'


def _has(ctx, module, name):
    return ctx.kernel_module_exists_atomic(module) and any(
        info.name == name and info.function_class == FUNCTION_ATOMIC
        for info in ctx.kernel_get_module_public_functions_atomic(module))


def on_palette_items_changed(module, palette):
    for server in state.SERVERS.values_snapshot():
        server.broadcaster.queue_notice('palette_items_changed', {'module': module, 'palette': palette})


async def on_all_modules_loaded(payload):
    ctx = state.CTX
    found = await Scanner(ctx).scan()
    state.CONTRIBUTIONS = found
    subscribed = []
    for module in sorted({palette.module for palette in found.palettes}):
        if _has(ctx, module, SUBSCRIBE):
            handler = functools.partial(on_palette_items_changed, module)
            ctx.kernel_call_module_function_atomic(module, SUBSCRIBE, handler)
            subscribed.append((module, handler))
    state.PALETTE_SUBSCRIPTIONS = tuple(subscribed)


def unsubscribe_palettes(ctx):
    """Из `unload`: отписаться у модулей с палитрами (синхронно — пара функций атомарная)."""
    for module, handler in reversed(state.PALETTE_SUBSCRIPTIONS):
        if _has(ctx, module, UNSUBSCRIBE):
            ctx.kernel_call_module_function_atomic(module, UNSUBSCRIBE, handler)
    state.PALETTE_SUBSCRIPTIONS = ()
