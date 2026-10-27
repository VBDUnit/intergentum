# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль сжатия — `compress` (арх `architecture_module_compress.md`; ТЗ `module_compress`).

Машина политик сжатия над набором сообщений. `init`: состояние → настройки → публичные функции. Функций состояния
нет: операция сжатия либо влилась в ленту, либо не начиналась (транзакционность заменяет снапшот-контракт, арх §4)."""
import os

from modules.compress import schema, state

FOLDER = os.path.dirname(__file__)                   # путь пакета абсолютный: папку модуля ядро импортирует по абсолютному пути


def _settings(ctx):
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.CompressSettings)


def _public_functions(ctx):
    from modules.compress.public import api
    for name, function, function_class, description in api.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, function_class)
        state.PUBLIC.append(name)


def init(ctx):
    state.reset()
    state.CTX = ctx
    state.FOLDER = FOLDER
    _settings(ctx)
    _public_functions(ctx)
    return None


def unload(ctx):
    for name in reversed(state.PUBLIC):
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
    return None
