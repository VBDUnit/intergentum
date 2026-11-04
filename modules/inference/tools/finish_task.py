# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул `finish_task` (арх §6.6; ТЗ 2.2 §2.8; канон v26.176 — вложения результата). Тело: ответ дан — эхо-возврат
(пересылка сделает его последним сообщением агента); не дан — копия последнего содержательного сообщения агента с
пометкой (вердикт И13: непустое, автор — сам агент, не слот, без `type` и `inference.hidden`); вложения `attachments`
даны — следом за текстом, тем же сообщением (в копии бинарные куски — именами: вложения едут только аргументом). Реакция на заполненный слот этого тула — из обработчика
правки, задачей: агент удаляется (пересылка доставит его последнее сообщение эмиттеру); корневой агент комнаты —
сносом комнаты (корневую обычным удалением ядро не удаляет; вердикт И3). Генерация после `finish_task` не ставится.

Агент завершается, только если тело отработало (решение владельца 04.11): последний шаг тела — метка `FINISHED_KEY` в
локальной мете своей активности; слот без метки (отказ проверки перед запуском, ошибка тела) — обычный ответ тула,
агент жив и видит причину. Метка читается, пока активность тула жива: пересылка кладёт её финал в слот из обработчика
«перед удалением активности».

Снапшот-контракт — рестарт (эхо идемпотентно); таймаут — 3600 с (`APPENDIX_tool_timeouts`)."""
from kernel.entities.meta import AREA_LOCAL
from kernel.entities.predicates import KIND_NON_EMPTY, MessagePredicate, SearchOptions
from kernel.tools import ToolArgument
from modules.inference import state

NAME = 'finish_task'
TIMEOUT = 3600
#: Метка «тело отработало» в локальной мете активности тула (видит только модуль инференса).
FINISHED_KEY = 'inference.finished'
NO_ANSWER_PREFIX = 'The agent finished its work; its answer:'
AGENT_BACKWARDS = SearchOptions(stop_at_start=True, backwards=True)

DESCRIPTOR = dict(
    name=NAME,
    description={
        'ru': ('Завершить свою задачу и вернуть ответ тому, кто её поставил. Зови, когда работа сделана: агент '
               'исчезает, его ответ уходит постановщику. Аргумент answer — итоговый ответ; без него уйдёт твоё '
               'последнее сообщение. Файлы и прочие результаты работы (документ, картинка, архив) кладутся в '
               'attachments по их именам вложений; имя файла в тексте ответа файл не доставляет. После вызова ничего '
               'не пиши — тебя уже нет.'),
        'en': ('Finish your task and return the answer to whoever gave it. Call it when the work is done: the agent '
               'disappears, its answer goes to the task giver. The answer argument is the final answer; without it '
               'your last message is sent. Files you made (documents, images, archives) go into attachments by their '
               'attachment names; a file name written in the answer text delivers nothing. Write nothing after the '
               'call — you are gone.'),
    },
    arguments=(ToolArgument('answer', 'text', {'ru': 'итоговый ответ задачи', 'en': 'the final answer of the task'},
                            optional=True),
               ToolArgument('attachments', 'chunks',
                            {'ru': 'вложения результата — имена вложений из твоей ленты, по одному на строку',
                             'en': 'result attachments — attachment names from your feed, one per line'},
                            optional=True)),
    default_timeout=TIMEOUT,
)


async def body(answer=None, attachments=None):
    """Текст ответа (данный либо копия последнего содержательного сообщения с пометкой), затем вложения результата —
    кортежем строк и чанков (арх 044): пересылка доставит последнее сообщение агента вместе с ними (канон v26.176)."""
    text = answer if answer is not None else _last_answer()
    result = (text,) + tuple(attachments) if attachments else text
    state.CTX.kernel_get_current_activity_atomic().meta.set(AREA_LOCAL, FINISHED_KEY, True)    # последний шаг тела
    return result


def body_finished(activity):
    """Отработало ли тело `finish_task` в этой активности тула (её метка)."""
    return activity.meta.find_visible(FINISHED_KEY)[1] is True


def slot_finished(message):
    """Решено ли по этому слоту «агент завершён» (метка слота, её ставит `mark_slot`)."""
    return message.meta.find_visible(FINISHED_KEY)[1] is True


def mark_slot(message):
    """Метка на заполненный слот в той же операции, что решение: активность тула после снимка уже снята, и путь
    загрузки снимка (`handlers/lifecycle.py`) опознаёт завершение по слоту. Запись меты — снова правка сообщения:
    повторный проход обработчика видит метку и мимо."""
    message.meta.set(AREA_LOCAL, FINISHED_KEY, True)


def _last_answer():
    ctx = state.CTX
    activity = ctx.kernel_get_current_activity_atomic()
    agent_id = activity.emitter_id
    found = ctx.kernel_find_message_ascending_atomic(agent_id, MessagePredicate(author=agent_id, kind=KIND_NON_EMPTY),
                                                     AGENT_BACKWARDS)
    if found is None:
        return NO_ANSWER_PREFIX
    text = '\n'.join(getattr(chunk, 'text', None) or chunk.visible_name for chunk in found[1].chunks_non_atomic())
    return f'{NO_ANSWER_PREFIX}\n{text}'


TOOLS = ((DESCRIPTOR, body),)


def on_filled(ctx, agent_id):
    """Слот `finish_task` заполнен (обработчик правки, под замком): завершение — задачей модуля."""
    ctx.kernel_spawn_task_non_atomic(_finish_agent, ctx, agent_id, name=f'inference.finish_task {agent_id.value}')


async def _finish_agent(ctx, agent_id):
    activity = ctx.kernel_find_activity_atomic(agent_id)
    if activity is None:
        return
    if activity.is_root:
        ctx.kernel_delete_room_long_atomic(activity.room_id)
        return
    await ctx.kernel_delete_activity_async(agent_id)
