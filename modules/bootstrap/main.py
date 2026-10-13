# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль старта и завершения работы — `bootstrap` (концепт и архитектура модуля; ТЗ 1.14 §1 п.19).

Восемь функций протокола, стадия подготовки к выгрузке и регистрации. `init`: состояние → настройки и конфигурация
запуска → захват канала процесса вверх (только отсюда — ядро держит захват до выгрузки) → публичная функция →
подписки. Корневая комната — по «все модули загружены» (`handlers/lifecycle.py`); проекция канала —
`handlers/projection.py`; `prepare_unload_async` — хвост вывода наружу до выгрузки. Состояние — свойства живого
процесса, не данные мира: в снимок не идёт (бутстрап §4).
"""
from modules.bootstrap import schema, state


def _settings(ctx):
    state.SETTINGS = schema.check(ctx.kernel_get_module_settings_atomic(schema.BootstrapSettings))
    state.LAUNCH = ctx.kernel_get_launch_configuration_atomic()


def _public_functions(ctx):
    from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC
    from modules.bootstrap.public import api
    ctx.kernel_register_public_function_atomic(api.GET_ROOT_ROOM, api.get_root_room, api.GET_ROOT_ROOM_DESCRIPTION,
                                               FUNCTION_ATOMIC)
    ctx.kernel_register_public_function_atomic(api.START_ROOT_ROOM, api.start_root_room,
                                               api.START_ROOT_ROOM_DESCRIPTION, FUNCTION_ASYNC)


def _subscriptions(ctx):
    from kernel.events import FORM_ASYNC_TASK, FORM_SYNC
    from kernel.modules import ALL_MODULES_LOADED
    from modules.bootstrap.handlers import lifecycle, projection
    for name in lifecycle.ADD_EVENTS:
        ctx.kernel_subscribe_atomic(name, projection.on_root_feed_added, FORM_SYNC)
    ctx.kernel_subscribe_atomic(lifecycle.TOOL_FINISHED, projection.on_root_tool_finished, FORM_SYNC)
    ctx.kernel_subscribe_atomic(lifecycle.ACTIVITY_DELETED, lifecycle.on_room_deleted, FORM_SYNC)
    ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, lifecycle.on_all_loaded, FORM_ASYNC_TASK)


def init(ctx):
    state.reset()
    state.CTX = ctx
    _settings(ctx)
    state.HANDLE = ctx.kernel_try_capture_stdio_handle_atomic()
    if state.HANDLE is not None:
        from modules.bootstrap.handlers import projection
        state.PROJECTION = projection.make_projection(ctx, state.HANDLE, state.SETTINGS)
    _public_functions(ctx)
    _subscriptions(ctx)
    return None


async def prepare_unload_async(ctx):
    """Стадия подготовки к выгрузке (арх 060): писатель проекции дописывает очередь вывода и выходит."""
    from modules.bootstrap.handlers import lifecycle
    await lifecycle.prepare_unload_async()


def unload(ctx):
    """Последним из модулей: задачи проекции гасятся (писатель уже вышел на стадии подготовки); подписки, функция и
    захват канала — снимает ядро по журналу."""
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
