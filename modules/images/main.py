# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль изображений — `images` (арх `architecture_module_images.md`; решения владельца 26.10).

Вносит тип «изображение»: распознавание по байтам, разворот в пиксели и сворачивание обратно, обработка, показ,
сжатие ленты и цена в контексте модели — на собственной библиотеке `microimg`. Без `.facades` и `.safe_shell` в этом
заходе (их пишет отдельный исполнитель).

`init`: состояние → настройки → дверь хоста библиотеки (до любой работы с ней) → утверждения → эффекторы
(анализаторы → декодеры, кодировщики → конвертеры → обработчики → генераторы) → публичные функции → тулы. Подписок нет
(пауза мира — забота ядра). Состояния модуля в кадре снимка нет; тулы восстанавливаются рестартом."""
from modules.images import host, schema, state
from modules.images.lib import microimg


def _assertions(ctx):
    from modules.images.assertions import image
    names = []
    for descriptor in image.assertions():
        ctx.kernel_register_assertion_atomic(**descriptor)
        names.append(descriptor['name'])
    state.ASSERTIONS = tuple(names)


def _effectors(ctx):
    from modules.images.effectors import analyzers, codecs, processing
    names = []
    for effector in (analyzers.effectors(state.SETTINGS, ctx.kernel_normalize_type_hint_atomic)
                     + codecs.effectors(state.SETTINGS) + processing.effectors(state.SETTINGS)):
        ctx.kernel_register_effector_atomic(effector)
        names.append(effector.name)
    state.EFFECTORS = tuple(names)


def _public_functions(ctx):
    from kernel.modules.model import FUNCTION_ASYNC
    from modules.images.public import viewer
    for name, function, description in viewer.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, FUNCTION_ASYNC)
    state.PUBLIC_FUNCTIONS = tuple(name for name, _, _ in viewer.FUNCTIONS)


def _tools(ctx):
    from modules.images.tools import animation, draw, info, overlay, render, scopes, tone, transform
    names = []
    for group in (info, transform, tone, scopes, draw, overlay, animation, render):
        for descriptor, body in group.tools(state.SETTINGS):
            ctx.kernel_register_tool_atomic(body=body, **descriptor)
            names.append(descriptor['name'])
    state.TOOLS = tuple(names)


def init(ctx):
    state.reset()
    state.CTX = ctx
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.ImagesSettings)
    state.HOST = host.door(ctx)
    microimg.set_host(state.HOST)
    _assertions(ctx)
    _effectors(ctx)
    _public_functions(ctx)
    _tools(ctx)
    return None


def unload(ctx):
    """Снятие в обратном порядке регистраций: тулы (живые исполнения ядро уже остановило) → публичные функции →
    эффекторы → утверждения."""
    from kernel.tools import ToolInUseError
    for name in reversed(state.TOOLS):
        try:
            ctx.kernel_delete_tool_atomic(name)
        except ToolInUseError:
            pass        # живое исполнение держит имя до своего конца — остаток снимет ядро по журналу
    for name in reversed(state.PUBLIC_FUNCTIONS):
        ctx.kernel_unregister_public_function_atomic(name)
    for name in reversed(state.EFFECTORS):
        ctx.kernel_delete_effector_atomic(name)
    for name in reversed(state.ASSERTIONS):
        ctx.kernel_delete_assertion_atomic(name)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None         # всё для повтора — в ленте: аргументы вызова


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None         # посреди работы состояние не меняется


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    from modules.images import snapshot
    return snapshot.restart_body(tool_activity)
