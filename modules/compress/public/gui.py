# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Вклад в интерфейс (арх §7а «Вклад в интерфейс»; арх gui §8, договор пунктов меню): пункт «Сжать контекст» у
агентов. Состояние — виден только агентам; выключен, если лента короче `[gui].min_messages` или её уже жмут.
Нажатие — вызов тула `compress_context` лентой GUI-активности от имени человека (её права — `.gui/rights`); итог
приходит, когда сжатие кончилось."""
from kernel.activities import ActivityNotFoundError
from modules.compress import state, texts
from modules.compress.tools.compress_context import NAME as TOOL

ITEM = 'compress_context'
AGENT = 'agent'


def _agent(activity_id):
    try:
        return state.CTX.kernel_get_activity_info_atomic(activity_id).kind == AGENT
    except ActivityNotFoundError:
        return False


async def gui_activity_menu_state(activity_id, items, context):
    out = {}
    for item in items:
        visible = item == ITEM and _agent(activity_id)
        note = None
        enabled = visible
        if visible:
            _, running = state.RUNNING.try_get(activity_id)
            if running is not None and state.CTX.kernel_find_activity_atomic(activity_id) is running[0]:
                enabled, note = False, texts.text('menu_running')
            elif state.CTX.kernel_get_feed_length_atomic(activity_id) < state.SETTINGS.gui.min_messages:
                enabled, note = False, texts.text('menu_short')
        out[item] = {'visible': visible, 'enabled': enabled, 'note': note}
    return {'items': out}


async def gui_activity_menu_click(activity_id, item, context, *, action=None):
    if item != ITEM:
        return texts.text('menu_unknown')
    outcome = await action.run_tool_async(TOOL, {'target_activity_id': activity_id.value})
    return None if outcome['status'] == 'done' else (outcome['text'] or outcome['reason'])


FUNCTIONS = (
    ('gui_activity_menu_state', gui_activity_menu_state, 'состояние пункта меню «Сжать контекст»'),
    ('gui_activity_menu_click', gui_activity_menu_click, 'нажат пункт меню «Сжать контекст»: вызов compress_context'),
)
