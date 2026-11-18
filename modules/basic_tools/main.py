# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль базовых тулов — `basic_tools` (арх `architecture_module_basic_tools.md`; ТЗ 2.6 часть II).

Обычные тулы и один комнатный; публичные функции; три обработчика запросов (межкомнатная доставка,
рассылка, дальняя правка — слой запросов ядра, своих волн нет); две подписки ожиданий (смерть активности и добавление
сообщения — индекс В3(б)). `init`: состояние → настройки → утверждения → публичные функции → тулы → запросы → подписки
последними. Состояния модуля в кадре снимка нет:
функции состояния — `None`; пер-туловая тройка — `snapshot.py`.
"""
from modules.basic_tools import schema, snapshot, state

#: Производное событие «перед» операции `kernel_delete_activity_atomic` — та же фаза, что у пересылки (два читателя
#: одного момента): лента цели ещё жива, последнее сообщение снимается здесь.
BEFORE_ACTIVITY_DELETED = 'before_kernel_delete_activity_atomic'


def _settings(ctx):
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.BasicToolsSettings)
    state.PROTECTED = schema.normalize_protected(state.SETTINGS.protected.meta_keys)


def _public_functions(ctx):
    from kernel.modules.model import FUNCTION_ATOMIC
    from modules.basic_tools.public import api
    ctx.kernel_register_public_function_atomic('basic_tools_protected_meta_keys', api.basic_tools_protected_meta_keys,
                                               'защищённые ключи меты монтажа: пары (ключ, only_if_empty)', FUNCTION_ATOMIC)
    ctx.kernel_register_public_function_atomic('get_tool_link_semantics', api.get_tool_link_semantics,
                                               'смысл тула для связей: {kind, target_argument} либо None', FUNCTION_ATOMIC)
    ctx.kernel_register_public_function_atomic('basic_tools_read_letter', api.basic_tools_read_letter,
                                               'письмо почтового тула: {from, text, variants} либо None', FUNCTION_ATOMIC)
    ctx.kernel_register_public_function_atomic('get_active_wait_target', api.get_active_wait_target,
                                               'фактическая цель действующего ожидания по id исполнения', FUNCTION_ATOMIC)


def _assertions(ctx):
    from modules.basic_tools.assertions import kinship
    for descriptor in kinship.ASSERTIONS:
        ctx.kernel_register_assertion_atomic(**descriptor)


def _tools(ctx):
    from modules.basic_tools.tools import background, broadcast, deliver, feed, parent, room, settings, tree, wait
    for module in (deliver, parent, broadcast, feed, tree, settings, background, wait):
        for descriptor, body in module.TOOLS:
            ctx.kernel_register_tool_atomic(body=body, **descriptor)
    ctx.kernel_register_tool_room_tool_atomic(**room.TOOL_ROOM)


def _request_handlers(ctx):
    from modules.basic_tools.handlers import deliver, edit
    from modules.basic_tools.tools.broadcast import DELIVER_ALL_KIND
    from modules.basic_tools.tools.deliver import DELIVER_KIND
    from modules.basic_tools.tools.parent import FIND_PARENT_KIND
    from modules.basic_tools.tools.feed import REQUEST_KIND
    state.REQUEST_HANDLERS = tuple(ctx.kernel_register_request_handler_atomic(kind, handler) for kind, handler in (
        (DELIVER_KIND, deliver.on_deliver_request), (DELIVER_ALL_KIND, deliver.on_deliver_all_request),
        (FIND_PARENT_KIND, deliver.on_find_parent_request),
        (REQUEST_KIND, edit.on_edit_request)))


def _subscriptions(ctx):
    from kernel.activities.manager import MESSAGE_ADDED_EVENTS
    from kernel.events import FORM_SYNC
    from modules.basic_tools.handlers import wait
    subscriptions = [ctx.kernel_subscribe_atomic(BEFORE_ACTIVITY_DELETED, wait.on_activity_deleting, FORM_SYNC, 0)]
    for event in MESSAGE_ADDED_EVENTS:
        subscriptions.append(ctx.kernel_subscribe_atomic(event, wait.on_message_added, FORM_SYNC, 0))
    state.SUBSCRIPTIONS = tuple(subscriptions)


def init(ctx):
    state.reset()
    state.CTX = ctx
    _settings(ctx)
    _assertions(ctx)
    _public_functions(ctx)
    _tools(ctx)
    _request_handlers(ctx)
    _subscriptions(ctx)
    return None


def unload(ctx):
    """Снятие в обратном порядке: подписки → обработчики запросов → тулы (тела уже сняты ядром перед `unload`; живая
    комната `tool_room` держит имя — её снимет ядро по журналу) → публичные функции → утверждения.
    Ждущие просыпаются с обрывом."""
    from kernel.tools import ToolInUseError
    from modules.basic_tools.tools import room, wait
    for subscription in reversed(state.SUBSCRIPTIONS):
        ctx.kernel_unsubscribe_atomic(subscription)
    for handler in reversed(state.REQUEST_HANDLERS):
        ctx.kernel_unregister_request_handler_atomic(handler)
    wait.wake_all(wait.UNLOADING)
    for name in tuple(reversed(tuple(snapshot.BODIES))) + (room.TOOL_ROOM['name'],):
        try:
            ctx.kernel_delete_tool_atomic(name)
        except ToolInUseError:
            pass        # порождённая комната ещё жива: имя занято до её конца, остаток снимет ядро по журналу
    for name in ('get_active_wait_target', 'basic_tools_read_letter', 'get_tool_link_semantics',
                 'basic_tools_protected_meta_keys'):
        ctx.kernel_unregister_public_function_atomic(name)
    from modules.basic_tools.assertions import kinship
    for descriptor in reversed(kinship.ASSERTIONS):
        ctx.kernel_delete_assertion_atomic(descriptor['name'])
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return snapshot.tool_i_state(ctx, capture, tool_activity)


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return snapshot.tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list)


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return snapshot.tool_restore_body(ctx, tool_activity, i_state, p_states, load_params)
