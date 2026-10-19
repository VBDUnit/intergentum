# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Края журнала регистраций (ТЗ 1.15ж, пакет 2.8): чужой видимый акт и свой существующий через get_or_register,
разный регистр при регистрации и снятии, жетон блокировки запуска без снятия, регистрация в окне выгрузки."""


def _act_body(*args):
    return None


async def _tool_body(**kwargs):
    return None


def _on_unloading(payload):
    """Своя пометка «выгружается»: регистрация из обработчика в этом окне — отказ, а не дыра журнала."""
    from kernel.modules import ModuleUnloadingError
    from modules.edgy import state
    if payload.module != 'edgy':
        return None
    try:
        state.CTX.kernel_register_tool_atomic('edgy_late', _tool_body, {'ru': 'поздний', 'en': 'late'}, (),
                                              default_timeout=0)
        state.REFUSED = False
    except ModuleUnloadingError:
        state.REFUSED = True
    return None


def init(ctx):
    from kernel.acts import SYNC
    from kernel.events import FORM_SYNC
    from modules.edgy import state
    state.CTX = ctx
    ctx.kernel_get_or_register_act_atomic('fs.file.read', _act_body, ('local',), (), SYNC, 'чужой видимый')
    ctx.kernel_register_act_atomic('edgy.probe.read', _act_body, ('local',), (), SYNC, 'свой')
    ctx.kernel_get_or_register_act_atomic('edgy.probe.read', _act_body, ('local',), (), SYNC, 'свой ещё раз')
    ctx.kernel_register_tool_atomic('Edgy_Case', _tool_body, {'ru': 'регистр', 'en': 'case'}, (), default_timeout=0)
    ctx.kernel_delete_tool_atomic('edgy_case')
    state.TOKEN = ctx.kernel_block_act_atomic('proc.spawn')
    ctx.kernel_subscribe_atomic('module_unloading_atomic', _on_unloading, FORM_SYNC)
    return None


def unload(ctx):
    from modules.edgy import state
    ctx.kernel_delete_act_atomic('edgy.probe.read')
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
