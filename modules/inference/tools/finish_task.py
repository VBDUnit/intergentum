# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул `finish_task` (арх §6.6; ТЗ 2.2 §2.8; канон v26.176 — вложения результата). Ответ `answer` обязателен (письмо
сессии ролей 13.11, трассы flute и omaha: вызов без ответа обходил право на него, а копия последнего сообщения уходила
постановщику случайным текстом; вызов без ответа ядро отклоняет при запуске). Тело: эхо-возврат ответа (пересылка
сделает его последним сообщением агента); вложения `attachments` даны — следом за текстом, тем же сообщением. Реакция
на заполненный слот этого тула — из обработчика правки, задачей: агент удаляется (пересылка доставит его последнее
сообщение эмиттеру); корневой агент комнаты — сносом комнаты (корневую обычным удалением ядро не удаляет; вердикт И3).
Генерация после `finish_task` не ставится.

Агент завершается, только если тело отработало (решение владельца 04.11): последний шаг тела — метка `FINISHED_KEY` в
локальной мете своей активности; слот без метки (отказ проверки перед запуском, ошибка тела) — обычный ответ тула,
агент жив и видит причину. Метка читается, пока активность тула жива: пересылка кладёт её финал в слот из обработчика
«перед удалением активности».

Снапшот-контракт — рестарт (эхо идемпотентно); таймаут — 3600 с (`APPENDIX_tool_timeouts`)."""
from kernel.entities.meta import AREA_LOCAL
from kernel.tools import ToolArgument
from modules.inference import state

NAME = 'finish_task'
TIMEOUT = 3600
#: Метка «тело отработало» в локальной мете активности тула (видит только модуль инференса).
FINISHED_KEY = 'inference.finished'

DESCRIPTOR = dict(
    name=NAME,
    description={
        'ru': ('Завершить свою задачу и вернуть ответ тому, кто её поставил. Зови, когда работа сделана: агент '
               'исчезает, его ответ уходит постановщику. В обязательном answer изложи итог и при необходимости '
               'укажи исходные или сохранённые файлы. Для отправки вложения скопируй его полный ID из строки attachment id= в attachments. '
               'Постановщик получит текст и только выбранные вложения. После вызова ничего '
               'не пиши — тебя уже нет.'),
        'en': ('Finish your task and return the answer to whoever gave it. Call it when the work is done: the agent '
               'disappears, its answer goes to the task giver. Give the report in the required answer argument. '
               'You can cite source files or files saved on disk. To send an attachment, copy its full ID from the attachment id= line '
               'into attachments. The task giver receives the report and the selected attachments. '
               'Write nothing after the call — you are gone.'),
    },
    arguments=(ToolArgument('answer', 'text', {'ru': 'итоговый ответ задачи', 'en': 'the final answer of the task'}),
               ToolArgument('attachments', 'chunks',
                            {'ru': 'вложения из сообщений, по одному на строку: полный ID бинарного вложения или имя текстового чанка',
                             'en': 'one attachment per line: the full ID of a binary attachment or the displayed name of a text chunk'},
                            optional=True)),
    meta=(('roles.required_grant_constraints', ('attachments',)),),
    default_timeout=TIMEOUT,
)


async def body(answer, attachments=None):
    """Текст ответа, затем вложения результата — кортежем строк и чанков (арх 044): пересылка доставит последнее
    сообщение агента вместе с ними (канон v26.176)."""
    result = (answer,) + tuple(attachments) if attachments else answer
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
