# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль универсального доступа к информации — `universal_access` (арх `architecture_module_universal_access.md`;
ТЗ `TZ_modules_web_access` §3).

Оркестратор доступа: пара тулов `open`/`fetch` на одном ядре принимает пачку источников, раздаёт добычу тулам
поставщиков (скачивание, файлы, поиск) печатью вызовов в свою ленту, добытые байты отдаёт извлекателям-эффекторам
модулей контента и собирает один ответ. Некритический, жёстких зависимостей нет: поставщики и форматы деградируют
раздельно. Своих актов, утверждений, публичных функций и подписок нет (арх §8, §10–§12, §16); эффектор один —
извлекатель веб-страниц на своей либе `html_to_md` (арх §9).

`init` (арх §4): состояние → настройки → эффекторы → тулы. Состояния модуля в кадре снимка нет (оркестрация живёт в телах)."""
from modules.universal_access import schema, state


def _effectors(ctx):
    from modules.universal_access.effectors import html
    names = []
    for effector in html.effectors(ctx.kernel_normalize_type_hint_atomic, state.SETTINGS.multimodal.max_images):
        ctx.kernel_register_effector_atomic(effector)
        names.append(effector.name)
    state.EFFECTORS = tuple(names)


def _tools(ctx):
    from modules.universal_access import tools
    names = []
    for descriptor, body in tools.all_tools(state.SETTINGS):
        ctx.kernel_register_tool_atomic(body=body, **descriptor)
        names.append(descriptor['name'])
    state.TOOLS = tuple(names)


def init(ctx):
    state.reset()
    state.CTX = ctx
    state.SETTINGS = schema.check(ctx.kernel_get_module_settings_atomic(schema.AccessSettings))
    _effectors(ctx)
    _tools(ctx)
    return None


def unload(ctx):
    """Снятие тулов и эффекторов в обратном порядке регистрации (живые исполнения ядро уже остановило), сброс состояния."""
    from kernel.tools import ToolInUseError
    for name in reversed(state.TOOLS):
        try:
            ctx.kernel_delete_tool_atomic(name)
        except ToolInUseError:
            pass        # живое исполнение держит имя до своего конца — остаток снимет ядро по журналу
    for name in reversed(state.EFFECTORS):
        ctx.kernel_delete_effector_atomic(name)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None         # оркестрация живёт в телах исполнений, своего состояния нет


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None         # всё для повтора — аргументы вызова в записи активности


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    from modules.universal_access import snapshot
    return snapshot.restart_body(tool_activity)
