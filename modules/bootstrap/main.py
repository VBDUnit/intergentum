# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль старта — `bootstrap` (записка `design_bootstrap_and_run.md` §3): поставщик корневой комнаты и проекции её
ленты на канал процесса; больше ничего. Run кончается вместе с главной комнатой — это ядро.

`init`: состояние → настройки и конфигурация запуска → захват канала вверх (только отсюда) и проекция дверью ядра →
публичные функции → подписки последними. Корневая — по «все модули загружены» (`handlers/lifecycle.py`); проекция —
`handlers/projection.py`; `prepare_unload_async` — хвост вывода наружу до выгрузки. Своего состояния в кадре снимка
нет: функции состояния — `None`.
"""
from modules.bootstrap import schema, state


def _settings(ctx):
    state.SETTINGS = schema.check(ctx.kernel_get_module_settings_atomic(schema.BootstrapSettings))
    state.LAUNCH = ctx.kernel_get_launch_configuration_atomic()


def _channel(ctx):
    state.HANDLE = ctx.kernel_try_capture_stdio_handle_atomic()
    if state.HANDLE is not None:
        from modules.bootstrap.handlers import projection
        state.PROJECTION = projection.make_projection(ctx, state.SETTINGS)


def _public_functions(ctx):
    from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC
    from modules.bootstrap.public import api
    ctx.kernel_register_public_function_atomic(api.GET_ROOT_ROOM, api.get_root_room, api.GET_ROOT_ROOM_DESCRIPTION,
                                               FUNCTION_ATOMIC)
    ctx.kernel_register_public_function_atomic(api.START_ROOT_ROOM, api.start_root_room,
                                               api.START_ROOT_ROOM_DESCRIPTION, FUNCTION_ASYNC)
    ctx.kernel_register_public_function_atomic(api.OVERRIDE_STDIO_INTEGRATION, api.override_stdio_integration,
                                               api.OVERRIDE_STDIO_INTEGRATION_DESCRIPTION, FUNCTION_ATOMIC)
    ctx.kernel_register_public_function_atomic(api.RESTORE_STDIO_INTEGRATION, api.restore_stdio_integration,
                                               api.RESTORE_STDIO_INTEGRATION_DESCRIPTION, FUNCTION_ATOMIC)


def _on_module_unloading(payload):
    """Синхронный: выгружается модуль — затенения с его функциями (или поставленные им) снимаются: дальше его функции
    звать нельзя."""
    from modules.bootstrap.handlers import projection
    projection.remove_overrides(lambda entry: payload.module in entry.owners)
    return None


#: Изменение меты сообщения — переход флага стрима ответа к текстовому собеседнику (`projection.on_meta_changed`).
META_CHANGED = 'after_kernel_change_message_meta_atomic'


def _subscriptions(ctx):
    from kernel.activities import MESSAGE_ADDED_EVENTS, MESSAGE_CHANGED_EVENTS
    from kernel.events import FORM_ASYNC_TASK, FORM_SYNC
    from kernel.modules import ALL_MODULES_LOADED, MODULE_UNLOADING
    from kernel.tools.model import TOOL_FINISHED
    from modules.bootstrap.handlers import lifecycle, projection
    if state.PROJECTION is not None:
        for name in MESSAGE_ADDED_EVENTS:
            ctx.kernel_subscribe_atomic(name, projection.on_feed_added, FORM_SYNC)
        for name in MESSAGE_CHANGED_EVENTS:
            ctx.kernel_subscribe_atomic(name, projection.on_feed_changed, FORM_SYNC)
        ctx.kernel_subscribe_atomic(TOOL_FINISHED, projection.on_tool_finished, FORM_SYNC)
        ctx.kernel_subscribe_atomic(META_CHANGED, projection.on_meta_changed, FORM_SYNC)
    ctx.kernel_subscribe_atomic(MODULE_UNLOADING, _on_module_unloading, FORM_SYNC)
    ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, lifecycle.on_all_loaded, FORM_ASYNC_TASK)


def init(ctx):
    state.reset()
    state.CTX = ctx
    _settings(ctx)
    _channel(ctx)
    _public_functions(ctx)
    _subscriptions(ctx)
    return None


async def prepare_unload_async(ctx):
    """Стадия подготовки к выгрузке (арх 060): писатель проекции дописывает очередь вывода и выходит."""
    from modules.bootstrap.handlers import lifecycle
    await lifecycle.prepare_unload_async()


def unload(ctx):
    """Последним из модулей: задачи модуля гасятся (писатель уже вышел на стадии подготовки); подписки, функции,
    захват канала и проекцию снимает ядро по журналу."""
    for task in state.TASKS:
        task.cancel()
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return None
