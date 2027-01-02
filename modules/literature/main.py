# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Литературная мастерская. Роли и навыки обнаруживаются из каталогов модуля."""


def init(ctx):
    from modules.literature.tools.registry import TOOLS, bind
    for name, (_, description, args) in TOOLS.items():
        marks = (('auto_import_mark', ('filesystem',)),)
        if name == 'fiction_voice_submit':
            marks += (('auto_export_mark', ('filesystem',)),)
        ctx.kernel_register_tool_atomic(name=name, body=bind(ctx, name), group='literature', external=True,
                                        required=False, default_timeout=180 if name == 'fiction_voice_check' else 60,
                                        meta=marks, description={'ru': description, 'en': description}, arguments=args)


def unload(ctx):
    from kernel.tools import ToolInUseError
    from modules.literature.tools.registry import TOOLS
    for name in reversed(TOOLS):
        try:
            ctx.kernel_delete_tool_atomic(name)
        except ToolInUseError:
            pass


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
    from modules.literature.tools.registry import bind
    run = bind(ctx, tool_activity.tool_name)
    arguments = dict(tool_activity.arguments)

    async def restart():
        return await run(**arguments)
    return restart
