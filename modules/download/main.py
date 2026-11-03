# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль скачивания — `download` (арх `architecture_module_download.md`; ТЗ `TZ_modules_web_access` §2).

Узкоспециализированные руки для скачивания по сети: в файл с докачкой и политикой замены (`download`,
`download_async`), прямо в ответ (`download_inline`), сведения об объекте по ссылке (`get_info` и пятёрка `get_*`).
Транспорт — акты модуля `net` (`net.http_client.*`; жёсткая зависимость, `requires_modules`), диск — акты ядра `fs.*`.
Своих актов, утверждений, эффекторов, публичных функций и подписок нет (арх §8–§12, §16).

`init` (арх §4): состояние → настройки → тулы. Состояния модуля в кадре снимка нет (кухни нет: прогресс — в лентах
инструментальных активностей, факт докачки — размер `.download` на диске)."""
from modules.download import schema, snapshot, state


def _tools(ctx):
    from modules.download import tools
    names = []
    for descriptor, body in tools.all_tools(state.SETTINGS):
        ctx.kernel_register_tool_atomic(body=body, **descriptor)
        names.append(descriptor['name'])
    state.TOOLS = tuple(names)


def init(ctx):
    state.reset()
    state.CTX = ctx
    state.SETTINGS = schema.check(ctx.kernel_get_module_settings_atomic(schema.DownloadSettings))
    _tools(ctx)
    return None


def unload(ctx):
    """Снятие тулов в обратном порядке регистрации (живые исполнения ядро уже остановило), сброс состояния."""
    from kernel.tools import ToolInUseError
    for name in reversed(state.TOOLS):
        try:
            ctx.kernel_delete_tool_atomic(name)
        except ToolInUseError:
            pass        # живое исполнение держит имя до своего конца — остаток снимет ядро по журналу
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return snapshot.tool_i_state(ctx, capture, tool_activity)


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return snapshot.tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list)


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return snapshot.tool_restore_body(ctx, tool_activity, i_state, p_states, load_params)
