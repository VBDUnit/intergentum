# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль поиска — `search` (арх `architecture_module_search.md`; ТЗ `TZ_modules_web_access` §1).

Превращает вопрос в список найденного: объект запроса (параметры + чанки) уходит провайдеру — python-файлу из
`providers/` модуля или `.search/` любого модуля; обратно — пункты (адрес + чанки). Первична публичная функция
`search_web`, тул `web_search` — её обёртка. Некритический, жёстких зависимостей нет: транспорт — акты по именам.

`init` (навык modules §5): состояние → настройки → публичные функции → тул → подписка на «все модули загружены»
(перечень провайдеров собирается там: в `init` на соседей не смотрят). Снапшот-контракт модуля — None (провайдеры без
состояния, перечень — из файлов); тула — рестарт."""
from modules.search import schema, state


def _public_functions(ctx):
    from kernel.modules.model import FUNCTION_ASYNC, FUNCTION_ATOMIC
    from modules.search.public import api
    classes = {'async': FUNCTION_ASYNC, 'atomic': FUNCTION_ATOMIC}
    for name, function, description, kind in api.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, classes[kind])
    state.PUBLIC_FUNCTIONS = tuple(name for name, _, _, _ in api.FUNCTIONS)


def _tools(ctx):
    from modules.search import tools
    names = []
    for descriptor, body in tools.all_tools(state.SETTINGS):
        ctx.kernel_register_tool_atomic(body=body, **descriptor)
        names.append(descriptor['name'])
    state.TOOLS = tuple(names)


def _subscriptions(ctx):
    from kernel.events import FORM_ASYNC_TASK
    from kernel.modules import ALL_MODULES_LOADED
    from modules.search.handlers import lifecycle
    state.SUBSCRIPTIONS = (ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, lifecycle.on_all_loaded, FORM_ASYNC_TASK),)


def init(ctx):
    state.reset()
    state.CTX = ctx
    state.SETTINGS = schema.check(ctx.kernel_get_module_settings_atomic(schema.SearchSettings))
    _public_functions(ctx)
    _tools(ctx)
    _subscriptions(ctx)
    return None


def unload(ctx):
    """Снятие в обратном порядке: подписка → тул (живые исполнения ядро уже остановило) → публичные функции."""
    from kernel.tools import ToolInUseError
    for subscription in reversed(state.SUBSCRIPTIONS):
        ctx.kernel_unsubscribe_atomic(subscription)
    for name in reversed(state.TOOLS):
        try:
            ctx.kernel_delete_tool_atomic(name)
        except ToolInUseError:
            pass        # живое исполнение держит имя до своего конца — остаток снимет ядро по журналу
    for name in reversed(state.PUBLIC_FUNCTIONS):
        ctx.kernel_unregister_public_function_atomic(name)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None         # перечень провайдеров восстанавливается из файлов, своего состояния нет


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None         # всё для повтора — в ленте: аргументы вызова


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    from modules.search import snapshot
    return snapshot.restart_body(tool_activity)
