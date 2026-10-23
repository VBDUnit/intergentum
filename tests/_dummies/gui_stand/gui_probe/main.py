# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подставной модуль-пробник стенда модуля gui: кладёт в `.gui` вкладку, меню, палитру, рассказ о себе, субтитры,
анонсы, тексты и один битый файл; регистрирует функции договора. Тест читает `CALLS` и управляет `SLOW`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from sync.async_floor import AsyncManualResetEvent

CALLS = []
#: Подписчики на «набор элементов палитры изменился» (пара функций — атомарная, решение архитектора 23.10).
LISTENERS = []
#: Медленный ответ о состоянии меню: ждёт, пока тест взведёт.
SLOW = AsyncManualResetEvent(name='gui-probe-slow')
_NAMES = []


def _always():
    return True


async def gui_activity_settings_get(activity_id, tab, context):
    CALLS.append(('get', activity_id, tab, dict(context)))
    return {'level': {'value': 3, 'source': 'own', 'base': 1}}


async def gui_activity_setting_get(activity_id, tab, key, context):
    return {'value': 3}


async def gui_activity_settings_set(activity_id, tab, changes, reset, context):
    CALLS.append(('set', activity_id, tab, dict(changes), list(reset)))
    return {key: None for key in changes}


async def gui_activity_menu_state(activity_id, items, context):
    CALLS.append(('state', activity_id, list(items)))
    if 'slow' in items:
        await SLOW.wait(_always)
    return {'items': {item: {'visible': True, 'enabled': True, 'note': None} for item in items}}


async def gui_activity_menu_click(activity_id, item, context):
    CALLS.append(('click', activity_id, item))
    if item == 'broken':
        raise KeyError('probe bug')
    return 'refused by probe' if item == 'refuse' else None


async def gui_palette_items(palette, context):
    return [{'id': 'one', 'title': 'One', 'text': 'the first'}]


async def gui_palette_targets(palette, item, candidates, context):
    CALLS.append(('targets', palette, item, list(candidates)))
    return {'allow': list(candidates) + ['agent_from_nowhere']}


def subscribe_palette_items_changed_event_atomic(handler):
    LISTENERS.append(handler)


def unsubscribe_palette_items_changed_event_atomic(handler):
    LISTENERS.remove(handler)


def fire(palette):
    """Тест: набор элементов палитры изменился."""
    for handler in tuple(LISTENERS):
        handler(palette)


FUNCTIONS = (gui_activity_settings_get, gui_activity_setting_get, gui_activity_settings_set, gui_activity_menu_state,
             gui_activity_menu_click, gui_palette_items, gui_palette_targets)


ATOMIC = (subscribe_palette_items_changed_event_atomic, unsubscribe_palette_items_changed_event_atomic)


def init(ctx):
    from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC
    CALLS.clear()
    LISTENERS.clear()
    SLOW.clear()
    _NAMES.clear()
    for function in FUNCTIONS:
        ctx.kernel_register_public_function_atomic(function.__name__, function, 'пробник', FUNCTION_ASYNC)
        _NAMES.append(function.__name__)
    for function in ATOMIC:
        ctx.kernel_register_public_function_atomic(function.__name__, function, 'пробник', FUNCTION_ATOMIC)
        _NAMES.append(function.__name__)
    return None


def unload(ctx):
    for name in reversed(_NAMES):
        ctx.kernel_unregister_public_function_atomic(name)
    _NAMES.clear()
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
