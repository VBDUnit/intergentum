# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Записывает должность в полулокальную мету вызвавшего агента или тула."""
from kernel.entities.activity import AGENT, TOOL
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.tools import ToolArgument

from modules.gui import state, texts

NAME = 'set_my_function'
KEY = 'gui.function'


async def body(text):
    limit = state.SETTINGS.nodes.function_max_chars
    if len(text) > limit:
        return texts.refusal('function_too_long', limit=limit)
    if not text.strip():
        return texts.refusal('function_empty')
    ctx = state.CTX
    me = ctx.kernel_get_current_activity_atomic()
    caller_id = ctx.kernel_get_emitter_atomic(me.id)
    caller = ctx.kernel_find_activity_atomic(caller_id)
    if caller is None or caller.KIND not in (AGENT, TOOL) or caller.room_id != me.room_id:
        return texts.refusal('no_caller')
    caller.meta.set(AREA_SEMILOCAL, KEY, text)
    return texts.text('function_set')


def descriptor(settings):
    return dict(
        name=NAME,
        description={
            'ru': 'Задаёт должность в заголовке твоей ноды. Назови свою функцию в текущей задаче. '
                  'Передаваемая должность не должна превышать {{max_char_count}} символов. '
                  'Тул подтвердит обновление или сообщит причину отказа.',
            'en': 'Sets the job title in your node header. Name your function in the current task. '
                  'The job title must not exceed {{max_char_count}} characters. '
                  'The tool confirms the update or explains why it was refused.',
        },
        arguments=(ToolArgument('text', 'text', {'ru': 'Должность по текущей задаче',
                                                 'en': 'Job title for the current task'}),),
        group='gui', required=False, external=False, default_timeout=30)


TOOLS = ((NAME, descriptor, body),)
