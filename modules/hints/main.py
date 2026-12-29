# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль подсказок — `hints` (арх `architecture_module_hints.md`; ТЗ `TZ_phase3_hints_budget.md` §2, §4).

Напоминания подмешиваются к поступающим сообщениям агента: появилось сообщение не от него — ниже вставляется
напоминание. Что и кому напоминать — декларации, сообщения лент с английской прозой. `init`: состояние → настройки →
публичные функции → тулы → подписки последними. Состояния модуля в кадре снимка нет (кеш вариантов восстановим):
функции состояния — `None`; тулы — рестарт (постановка сверяет дубль сама)."""
from modules.hints import schema, state

#: Повод — добавление сообщения (обе ветки «заменить или добавить») и вставка под сообщение (ТЗ §2.1); вливание
#: сжатия (замена куска ленты) — не повод.
INSERTED_EVENTS = ('after_kernel_insert_message_after_atomic',)
#: Проход «все внутри» в новую комнату.
ROOM_CREATED_EVENTS = ('after_kernel_create_agent_room_atomic', 'after_kernel_create_tool_room_atomic')
#: Запуск тикера часов (печать при создании и стоковые напоминания).
ALL_MODULES_LOADED = 'all_modules_loaded_atomic'


def _settings(ctx):
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.HintsSettings)


def _public_functions(ctx):
    from kernel.modules.model import FUNCTION_ASYNC, FUNCTION_NON_ATOMIC
    from modules.hints.public import api, gui
    for name, function, description in api.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, FUNCTION_NON_ATOMIC)
    for name, function, description in gui.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, FUNCTION_ASYNC)


def _tools(ctx):
    from modules.hints.tools import reminders
    for descriptor, body in reminders.TOOLS:
        ctx.kernel_register_tool_non_atomic(body=body, **descriptor)


def _subscriptions(ctx):
    from kernel.activities.manager import MESSAGE_ADDED_EVENTS
    from kernel.events import FORM_SYNC
    from modules.hints.handlers import birth, feed
    subscriptions = [ctx.kernel_subscribe_atomic(event, feed.on_message_added, FORM_SYNC, 0)
                     for event in MESSAGE_ADDED_EVENTS]
    subscriptions += [ctx.kernel_subscribe_atomic(event, feed.on_message_inserted, FORM_SYNC, 0)
                      for event in INSERTED_EVENTS]
    subscriptions += [ctx.kernel_subscribe_atomic(event, feed.on_room_created, FORM_SYNC, 0)
                      for event in ROOM_CREATED_EVENTS]
    subscriptions.append(ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, birth.on_all_modules_loaded, FORM_SYNC, 0))
    state.SUBSCRIPTIONS = tuple(subscriptions)


def _clock(ctx):
    """Кеш часов — до подписок: первое рождение уже найдёт готовый текст. Тикер — по «все модули загружены»: задачу
    модуля из `init` не поставить (модуль ещё не загружен)."""
    from modules.hints import clock
    clock.refresh(ctx)


def init(ctx):
    state.reset()
    state.CTX = ctx
    _settings(ctx)
    _clock(ctx)
    _public_functions(ctx)
    _tools(ctx)
    _subscriptions(ctx)
    return None


def unload(ctx):
    from modules.hints.public import api, gui
    from modules.hints.tools import reminders
    for subscription in reversed(state.SUBSCRIPTIONS):
        ctx.kernel_unsubscribe_atomic(subscription)
    state.STOP.set()
    for descriptor, _body in reversed(reminders.TOOLS):
        ctx.kernel_delete_tool_atomic(descriptor['name'])
    for name, _function, _description in reversed(api.FUNCTIONS + gui.FUNCTIONS):
        ctx.kernel_unregister_public_function_atomic(name)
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
    """Рестарт: тело заново с теми же аргументами (постановка не дублирует; снятие и правка идемпотентны по id)."""
    from modules.hints.tools import reminders
    bodies = {descriptor['name']: body for descriptor, body in reminders.TOOLS}
    body = bodies[tool_activity.tool_name]
    arguments = {name: value for name, value in tool_activity.arguments}

    async def restart():
        return await body(**arguments)
    return restart
