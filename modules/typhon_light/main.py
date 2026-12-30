# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль TyphonLight — `typhon_light` (арх `architecture_module_typhon_light.md`; ТЗ пачки A, голова).

Безопасные вычисления над данными: двенадцать тулов (вычисление и одиннадцать регулярок), двадцать одно утверждение
для движка правил (главный потребитель), восемь эффекторов, девять публичных функций регулярок (исполнения кода
публичной функцией нет — арх §8). Всё исполняется песочницей языка Typhon в отдельном процессе; процессы — только
актами ядра через дверь хоста библиотеки, подставленную первым шагом `init`.

`init`: состояние → настройки → дверь хоста (до любого запуска) → банки текстов → утверждения → эффекторы →
публичные функции → тулы. Подписок нет (пауза — забота ядра, вердикт 19.10). Состояния модуля в кадре снимка нет;
тулы восстанавливаются рестартом (вычисление чисто — повтор даёт тот же результат)."""
import os

from modules.typhon_light import host, schema, state, texts
from modules.typhon_light.lib import typhon_light as lib


def _assertions(ctx):
    from modules.typhon_light.assertions import code, mapping, regex
    names = []
    for group in (regex.ASSERTIONS, code.ASSERTIONS, mapping.ASSERTIONS):
        for descriptor in group:
            ctx.kernel_register_assertion_atomic(**descriptor)
            names.append(descriptor['name'])
    state.ASSERTIONS = tuple(names)


def _effectors(ctx):
    from modules.typhon_light.effectors import regex, typhon
    names = []
    for effector in typhon.effectors() + regex.effectors():
        ctx.kernel_register_effector_atomic(effector)
        names.append(effector.name)
    state.EFFECTORS = tuple(names)


def _public_functions(ctx):
    from kernel.modules.model import FUNCTION_ASYNC, FUNCTION_NON_ATOMIC
    from modules.typhon_light.public import api
    for name, function, description in api.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, FUNCTION_ASYNC)
    key = 'get_tool_description_variable_value'
    ctx.kernel_register_public_function_atomic(key, api.get_tool_description_variable_value,
                                               'Разделы языковой справки calculate', FUNCTION_NON_ATOMIC)
    state.PUBLIC_FUNCTIONS = (*tuple(name for name, _, _ in api.FUNCTIONS), key)


def _tools(ctx):
    from modules.typhon_light.tools import calculate, regex
    names = []
    for descriptor, body in ((calculate.build_descriptor(ctx), calculate.calculate),) + regex.TOOLS:
        ctx.kernel_register_tool_non_atomic(body=body, **descriptor)
        names.append(descriptor['name'])
    state.TOOLS = tuple(names)


def init(ctx):
    state.reset()
    state.CTX = ctx
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.TyphonLightSettings)
    state.HOST = host.ActsHost(ctx)
    lib.set_host(state.HOST)
    state.TEXTS = texts.load(ctx, os.path.dirname(__file__), state.SETTINGS.texts)
    _assertions(ctx)
    _effectors(ctx)
    _public_functions(ctx)
    _tools(ctx)
    return None


async def prepare_unload_async(ctx):
    """Подготовка к выгрузке (арх §4 `unload`): закрыть асинхронный пул библиотеки — простаивающие воркеры снимаются
    сразу, занятые — при возврате."""
    await lib.aclose()


def unload(ctx):
    """Снятие в обратном порядке регистраций: тулы (живые исполнения ядро уже остановило) → публичные функции →
    эффекторы (новые запуски запрещены, работающие дождались) → утверждения. Дверь хоста библиотеке не возвращается: по умолчанию она обошла бы акты."""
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
    from modules.typhon_light import snapshot
    return snapshot.restart_body(tool_activity)
