# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ленивый модуль зоопарка: тулы (внешний и слепой), утверждение, эффектор, публичные функции; в `unload` не
снимает ничего — ядро снимает по журналу с предупреждением по каждой регистрации. Требует `zoo_acts`."""


def init(ctx):
    from modules.zoo_tools import state
    from modules.zoo_tools.assertions.even import is_even, prose
    from modules.zoo_tools.effectors.length import LengthSession
    from modules.zoo_tools.public.api import peek, steal_semilocal, touch_kernel_global, write_own_local
    from modules.zoo_tools.tools.bodies import ARGUMENT_X, BLIND, DOUBLE_HOST, blind, double_host
    from kernel.modules import FUNCTION_ATOMIC
    from kernel.multimodal import Analyzer
    from kernel.tools import ToolArgument
    state.CTX = ctx
    state.UNLOADED = False
    ctx.kernel_register_tool_atomic('zoo_double_host', double_host, DOUBLE_HOST, (ToolArgument('x', 'text', ARGUMENT_X),),
                                    external=True, default_timeout=0)
    ctx.kernel_register_tool_atomic('zoo_blind', blind, BLIND, (ToolArgument('x', 'text', ARGUMENT_X),),
                                    default_timeout=0)
    ctx.kernel_register_assertion_atomic('zoo.is_even', is_even, (), True, 'чётное?', prose=prose())
    ctx.kernel_register_effector_atomic(Analyzer(name='analyzer_zoo_length', session=LengthSession,
                                                 input_types=('text/plain',), max_duration=9.05))
    ctx.kernel_register_public_function_atomic('steal_semilocal', steal_semilocal, 'чужая полулокальная', FUNCTION_ATOMIC)
    ctx.kernel_register_public_function_atomic('peek', peek, 'чтение меты', FUNCTION_ATOMIC)
    ctx.kernel_register_public_function_atomic('write_own_local', write_own_local, 'своя локальная', FUNCTION_ATOMIC)
    ctx.kernel_register_public_function_atomic('touch_kernel_global', touch_kernel_global, 'ядерная глобальная', FUNCTION_ATOMIC)
    return None


def unload(ctx):
    from modules.zoo_tools import state
    state.UNLOADED = True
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
