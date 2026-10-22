# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль пользовательского интерфейса — `gui` (арх `architecture_module_gui.md`, канон v26.70).

Каркас: протокол восьми функций, настройки, свой акт открытия браузера. Тул `launch_gui` (бекенд — класс сервера в
своих файлах, тело тула — тонкая обвязка), публичные функции просмотрщиков, скан `.gui` всех модулей и подписки
придут следующими шагами — каждый своей функцией-шагом в порядке `init` навыка `modules` §5.

`init`: состояние → транспорт есть (модуль `net`) → настройки → акты. Состояния модуля в кадре пока нет: реестр
просмотрщиков (единственная кухня модуля для снимка, арх §4) появится с ними.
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


def init(ctx):
    state.reset()
    state.CTX = ctx
    _transport(ctx)
    _settings(ctx)
    _acts(ctx)
    return None


def unload(ctx):
    """Снятие в обратном порядке регистрации: акты."""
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
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    # Тулов у каркаса нет: ядро зовёт эту функцию только для активностей тулов модуля, значит сюда попасть нечем.
    raise LookupError(f'модуль gui: тула «{tool_activity.tool_name}» у модуля нет — восстанавливать нечего')
