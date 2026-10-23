# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль пользовательского интерфейса — `gui` (арх `architecture_module_gui.md`, канон v26.70).

Протокол восьми функций, настройки, свой акт открытия браузера, тул `launch_gui` (бекенд — класс сервера в
`server/`, тело тула — тонкая обвязка в `tools/`). Публичные функции, скан `.gui` всех модулей и подписки придут
следующими этапами — каждый своей функцией-шагом в порядке `init` навыка `modules` §5.

`init`: состояние → транспорт есть (модуль `net`) → настройки → акты → тулы. Состояния модуля в кадре пока нет: реестр
просмотрщиков (единственная кухня модуля для снимка, арх §4) появится с ними; пер-туловая тройка — `snapshot.py`.
"""
from modules.gui import schema, state

#: Модуль-поставщик транспорта — жёсткая зависимость (арх gui §3): акты `net.http_server.*`.
NET = 'net'


class GuiTransportMissingError(RuntimeError):
    """Модуля `net` нет — интерфейсу не на чем слушать сеть (арх gui §4: нет net → `init` отказывает)."""


def _transport(ctx):
    if not ctx.kernel_module_exists_atomic(NET):
        raise GuiTransportMissingError('модуль gui: нет модуля «net» — транспорт интерфейса (акты net.http_server.*) '
                                       'взять не у кого; загрузите модуль net')


def _settings(ctx):
    state.SETTINGS = schema.check(ctx.kernel_get_module_settings_atomic(schema.GuiSettings))


def _acts(ctx):
    from modules.gui import acts
    for name, body, categories, arguments, sync, description in acts.ACTS:
        ctx.kernel_register_act_atomic(name, body, categories, arguments, sync, description)
    state.ACTS = tuple(name for name, *_ in acts.ACTS)


def _tools(ctx):
    from modules.gui.tools import launch_gui
    for name, descriptor, body in launch_gui.TOOLS:
        ctx.kernel_register_tool_atomic(body=body, **descriptor(state.SETTINGS))
    state.TOOLS = tuple(name for name, *_ in launch_gui.TOOLS)


def init(ctx):
    state.reset()
    state.CTX = ctx
    _transport(ctx)
    _settings(ctx)
    _acts(ctx)
    _tools(ctx)
    return None


def unload(ctx):
    """Снятие в обратном порядке регистрации: тулы (живые исполнения ядро остановило до `unload`) → акты."""
    for name in reversed(state.TOOLS):
        ctx.kernel_delete_tool_atomic(name)
    for name in reversed(state.ACTS):
        ctx.kernel_delete_act_atomic(name)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    from modules.gui import snapshot
    return snapshot.tool_i_state(ctx, capture, tool_activity)


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    from modules.gui import snapshot
    return snapshot.tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list)


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    from modules.gui import snapshot
    return snapshot.tool_restore_body(ctx, tool_activity, i_state, p_states, load_params)
