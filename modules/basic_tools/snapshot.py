# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пер-туловая тройка снимков — одна функция каждого вида, диспетчер по имени тула (арх §16); имена протокола
носят только функции `main.py`, которые сюда делегируют. Состояние тулов — ленты
(`tool_state`), поэтому I/P — `None`. Контракты (арх §7, ТЗ §2.12): рестарт — тело заново с теми же аргументами
(доставки сверяют отметку в своей ленте сами); продолжение — тройка ожидания по сообщению прогресса (ждун цели
регистрируется под замком вливания — смерть цели до первой строки тела не теряется); обрыв —
межкомнатные отправка и рассылка, запись настроек (повтор — дубль или ложное «файл изменился»), запись секрета (секрет
в записи активности не хранится — повтор записал бы заглушку вместо значения; навык `tools` §4)."""
from kernel.tools import ToolArgument
from modules.basic_tools import texts
from modules.basic_tools.tools import background, broadcast, deliver, feed, parent, settings, tree, wait

ABORT = frozenset(('send_message_interroom', 'send_to_all_interroom', 'write_settings', 'write_secret_setting'))
CONTINUE = frozenset(wait.EXPECTED_KINDS)
ABORTED_TEXT = {'ru': 'работа прервана загрузкой состояния: повтор был бы дублем',
                'en': 'the work was interrupted by a state load: a repeat would be a duplicate'}

BODIES = {}
for _module in (deliver, parent, broadcast, feed, tree, settings, background, wait):
    for _descriptor, _body in _module.TOOLS:
        BODIES[_descriptor['name']] = _body


def arguments_of(tool_activity):
    """Аргументы вызова из записи активности словарём (у секретов — заглушки: тул с секретом — обрыв, `ABORT`)."""
    return {name: value for name, value in tool_activity.arguments}


def tool_i_state(ctx, capture, tool_activity):
    return None


def tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def tool_restore_body(ctx, tool_activity, i_state, p_states, load_params):
    name = tool_activity.tool_name
    arguments = arguments_of(tool_activity)
    if name in ABORT:
        async def abort():
            return ABORTED_TEXT.get(texts.language(), ABORTED_TEXT['en'])
        return abort
    if name in CONTINUE:
        waiting = wait.prepare_resume(tool_activity, arguments.get('target_activity_id'))

        async def resume():
            return await wait.resume(tool_activity, arguments.get('target_activity_id'), arguments.get('timeout_sec'),
                                     wait.EXPECTED_KINDS[name], waiting)
        return resume
    body = BODIES[name]

    async def restart():
        return await body(**arguments)
    return restart


__all__ = ('tool_i_state', 'tool_p_state', 'tool_restore_body', 'BODIES', 'ToolArgument')
