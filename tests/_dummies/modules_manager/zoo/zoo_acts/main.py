# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Аккуратный модуль зоопарка: акт, тень акта ядра, тип события и подписка, публичные функции, глобальная
переменная; в `unload` снимает всё сам в обратном порядке — предупреждений от ядра быть не должно."""


def init(ctx):
    from modules.zoo_acts import state
    from modules.zoo_acts.acts.double import double, zoo_hostname
    from modules.zoo_acts.handlers.pulse import on_pulse
    from modules.zoo_acts.public.api import emit_pulse, read_marks, write_mark
    from kernel.acts import SYNC, ActArgument
    from kernel.events import FORM_SYNC, SCOPE_UNDER_LOCK
    from kernel.modules import FUNCTION_ATOMIC
    state.CTX = ctx
    state.UNLOADED = False
    state.reset()
    ctx.kernel_register_event_kind_atomic('zoo_acts_pulse_atomic', 'импульс зоопарка', SCOPE_UNDER_LOCK)
    ctx.kernel_register_act_atomic('zoo.acts.double', double, ('local',), (ActArgument('x'),), SYNC, 'удвоить')
    ctx.kernel_shadow_act_atomic('sys.hostname', zoo_hostname)
    state.SUBSCRIPTION = ctx.kernel_subscribe_atomic('zoo_acts_pulse_atomic', on_pulse, FORM_SYNC)
    ctx.kernel_register_public_function_atomic('emit_pulse', emit_pulse, 'эмит импульса', FUNCTION_ATOMIC)
    ctx.kernel_register_public_function_atomic('write_mark', write_mark, 'мета своей идентичностью', FUNCTION_ATOMIC)
    ctx.kernel_register_public_function_atomic('read_marks', read_marks, 'прочитать мету', FUNCTION_ATOMIC)
    ctx.kernel_global_set_atomic('zoo_acts_loaded', 1)
    return None


def unload(ctx):
    from modules.zoo_acts import state
    ctx.kernel_global_delete_atomic('zoo_acts_loaded')
    for name in ('read_marks', 'write_mark', 'emit_pulse'):
        ctx.kernel_unregister_public_function_atomic(name)
    ctx.kernel_unsubscribe_atomic(state.SUBSCRIPTION)
    ctx.kernel_unshadow_act_atomic('sys.hostname')
    ctx.kernel_delete_act_atomic('zoo.acts.double')
    ctx.kernel_delete_event_kind_atomic('zoo_acts_pulse_atomic')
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
