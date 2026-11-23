# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль сжатия — `compress` (арх `architecture_module_compress.md`; ТЗ `module_compress`).

Машина политик сжатия над набором сообщений. `init`: состояние → настройки → публичные функции → тул → подписки; по «все модули
загружены» поднимается раздатчик задач машины сжатия (`jobs.py`). Функций состояния
нет: операция сжатия либо влилась в ленту, либо не начиналась (транзакционность заменяет снапшот-контракт, арх §4)."""
import os

from modules.compress import schema, state

#: «Перед созданием инструментальной активности» — пара событий операции `kernel_create_tool_activity_atomic`.
TOOL_CREATING = 'before_kernel_create_tool_activity_atomic'
#: «Все модули загружены» — поднять раздатчик задач машины сжатия (`jobs.py`).
ALL_MODULES_LOADED = 'all_modules_loaded_atomic'
FOLDER = os.path.dirname(__file__)                   # путь пакета абсолютный: папку модуля ядро импортирует по абсолютному пути


def _settings(ctx):
    state.SETTINGS = schema.check(ctx.kernel_get_module_settings_atomic(schema.CompressSettings))


def _public_functions(ctx):
    from kernel.modules import FUNCTION_ASYNC
    from modules.compress.public import api, gui
    functions = api.FUNCTIONS + tuple((name, function, FUNCTION_ASYNC, description)
                                      for name, function, description in gui.FUNCTIONS)
    for name, function, function_class, description in functions:
        ctx.kernel_register_public_function_atomic(name, function, description, function_class)
        state.PUBLIC.append(name)


def _tools(ctx):
    from modules.compress.tools import compress_context
    ctx.kernel_register_tool_atomic(body=compress_context.body, **compress_context.DESCRIPTOR)
    state.TOOLS.append(compress_context.NAME)


def _subscriptions(ctx):
    from kernel.events import FORM_SYNC
    from kernel.snapshots import SNAPSHOT_LOADED, SNAPSHOT_LOADING, TOOL_ACTIVITY_RESTORING
    from modules.compress import jobs
    from modules.compress.handlers import results, snapshots
    # Ядро несёт тело запуска тула подменяемым (Я2): тулу с пометкой `compress.result_prompt` — обёртка сжатия ответа.
    state.SUBSCRIPTIONS.append(ctx.kernel_subscribe_atomic(TOOL_CREATING, results.on_tool_creating, FORM_SYNC))
    state.SUBSCRIPTIONS.append(ctx.kernel_subscribe_atomic(TOOL_ACTIVITY_RESTORING, results.on_tool_restoring,
                                                           FORM_SYNC))
    state.SUBSCRIPTIONS.append(ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, jobs.on_all_modules_loaded, FORM_SYNC))
    for event in snapshots.RESTORED_EVENTS:
        state.SUBSCRIPTIONS.append(ctx.kernel_subscribe_atomic(event, snapshots.on_activity_created, FORM_SYNC))
    state.SUBSCRIPTIONS.append(ctx.kernel_subscribe_atomic(SNAPSHOT_LOADING, snapshots.on_snapshot_loading, FORM_SYNC))
    # После полного I+P сверяем только влитые экземпляры. Правка метки не загружает снимок повторно.
    state.SUBSCRIPTIONS.append(ctx.kernel_subscribe_atomic(SNAPSHOT_LOADED, snapshots.on_snapshot_loaded, FORM_SYNC,
                                                           emits=snapshots.EMITS))


def init(ctx):
    state.reset()
    state.CTX = ctx
    state.FOLDER = FOLDER
    _settings(ctx)
    _public_functions(ctx)
    _tools(ctx)
    _subscriptions(ctx)
    return None


def unload(ctx):
    from kernel.entities.meta import AREA_GLOBAL
    from modules.compress.feed import RUNNING_KEY

    for subscription in reversed(state.SUBSCRIPTIONS):
        ctx.kernel_unsubscribe_atomic(subscription)
    for name in reversed(state.TOOLS):
        ctx.kernel_delete_tool_atomic(name)
    for name in reversed(state.PUBLIC):
        ctx.kernel_unregister_public_function_atomic(name)
    for identifier, (activity, _) in state.RUNNING.snapshot():
        if ctx.kernel_find_activity_atomic(identifier) is activity:
            activity.meta.try_delete(AREA_GLOBAL, RUNNING_KEY)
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
    """Тул прерван снимком: сжатие не влито (транзакция) — стартует заново с теми же аргументами."""
    from modules.compress.tools import compress_context
    arguments = dict(tool_activity.arguments)

    async def restart():
        return await compress_context.body(**arguments)
    return restart
