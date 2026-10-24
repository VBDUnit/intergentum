# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`run_in_background` (концепт 110 §7.1, арх `run_in_background`): нагрузка — следующий вызов сообщения, разобранный
распознавателем (`ToolLaunchParams` под аргументом `tool`); права на неё распознаватель уже положил копиями стартовыми
сообщениями обёртки (вердикт Р6). Тело печатает нагрузку эталонным текстом генератора ядра
(`kernel_generate_tool_call_text_atomic`) в свою ленту обычной дверью добавления и возвращается сразу. Дальше —
эмерджентность: распознаватель создаёт целевой тул ребёнком, эта активность умирает, результат ребёнка доедет
эскалацией пересылки (`escalated_from_chain`). Ответ — «запущено: тул, id ребёнка» (вердикт В12): ребёнок рождается
синхронно в операции добавления; нет его (проверка отложена, отказ, распознавателя нет) — честное «пока не запущен».

Нагрузка может закончить раньше, чем эта активность: тогда пересылка кладёт её результат в слот под вызовом в своей
ленте, а последним сообщением при смерти остаётся «запущено» — результат пропал бы. Поэтому слот нагрузки помечается
`forward_group` (`[background].result_group`): пересылка при смерти этой активности допишет помеченный слот к ответу
(110 §7.2); пустой — пропустит. Метка ставится до завершения тела, а собирается при смерти — окна нет; не успела
нагрузка — её результат, как и прежде, доедет эскалацией (110 §7.1).

Рестарт после загрузки снимка — двойная сверка (арх): живой ребёнок есть — «запущено»; вызов уже в своей ленте
(сообщение-вызов несёт отметку `tool_state`) — повтора нет, иначе целевой запустился бы дважды; ни того ни другого —
с нуля."""
from kernel.entities.meta import AREA_GLOBAL
from modules.basic_tools import state, texts
from modules.basic_tools.common import mark, me, message_text, own_marks
from modules.basic_tools.tools.wait import background_child

PAYLOAD = 'tool'
ANSWER_KEY = 'answer'
FORWARD_GROUP_KEY = 'forward_group'


async def run_in_background(tool):
    me_activity = me()
    child = background_child(me_activity)
    if child is not None:
        _mark_slot(me_activity, child)
        return texts.text('started', tool=tool.tool_name, child=child.id.value)
    if own_marks(me_activity):
        return texts.text('started_before', tool=tool.tool_name)
    arguments = tuple(pair for pair in tool.arguments if pair[0] != PAYLOAD)
    payload = dict(tool.arguments).get(PAYLOAD)
    text = state.CTX.kernel_generate_tool_call_text_atomic(tool.tool_name, arguments, payload=payload)
    call_id = state.CTX.kernel_add_message_atomic(me_activity.id, mark(me_activity, text))
    child = background_child(me_activity)
    if child is not None:
        _mark_slot(me_activity, child)
        return texts.text('started', tool=tool.tool_name, child=child.id.value)
    return texts.text('not_started', tool=tool.tool_name, answer=_answer_after(me_activity, call_id))


def _answer_after(me_activity, call_id):
    """Что легло в свою ленту после вызова (ответ мира на него) — текстом; пусто — ответа ещё нет."""
    messages = me_activity.feed.snapshot_non_atomic().messages
    ids = [message.id for message in messages]
    after = messages[ids.index(call_id) + 1:] if call_id in ids else ()
    return ' '.join(text for text in (message_text(message) for message in after) if text) or '—'


RUN_IN_BACKGROUND = dict(
    name='run_in_background',
    description={'ru': 'Запустить следующий вызов тула асинхронно: работаешь дальше, результат доедет позже. '
                       'Аргументов нет — нагрузка берётся из следующего вызова в сообщении.',
                 'en': 'Run the next tool call in the background: keep working, the result arrives later. No '
                       'arguments — the payload is the next call in the message.'},
    arguments=(), required=True, wraps_next_call=True, default_timeout=95)

TOOLS = ((RUN_IN_BACKGROUND, run_in_background),)


def _mark_slot(me_activity, child):
    """Слот нагрузки в своей ленте (ответ, автор — ребёнок) — меткой `forward_group`; уже помечен — не трогать."""
    for _message_id, message in me_activity.feed.find_messages_atomic(ANSWER_KEY, True):
        if message.author == child.id:
            if not message.meta.find_visible(FORWARD_GROUP_KEY)[0]:
                message.meta.set(AREA_GLOBAL, FORWARD_GROUP_KEY, state.SETTINGS.background.result_group)
            return
