# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Литературная мастерская. Роли и навыки обнаруживаются из каталогов модуля."""


def init(ctx):
    from modules.literature import sentry
    from kernel.tools import ToolArgument

    async def scan_style(manuscript, language):
        return await sentry.scan_style(ctx, manuscript, language)

    ctx.kernel_register_tool_atomic(
        name='fiction_scan_style', body=scan_style, group='literature', external=True,
        required=False, default_timeout=60,
        meta=(('auto_import_mark', ('filesystem',)),),
        description={'ru': 'Find candidate style patterns in Russian or English prose.', 'en': 'Find candidate style patterns in Russian or English prose.'},
        arguments=(ToolArgument('manuscript', 'chunks', {'ru': 'One UTF-8 attachment', 'en': 'One UTF-8 attachment'}),
                   ToolArgument('language', 'text', {'ru': 'Language: ru or en', 'en': 'Language: ru or en'})))


def unload(ctx):
    from kernel.tools import ToolInUseError
    try:
        ctx.kernel_delete_tool_atomic("fiction_scan_style")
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
    from modules.literature.sentry import scan_style
    arguments = dict(tool_activity.arguments)

    async def restart():
        return await scan_style(ctx, **arguments)
    return restart
