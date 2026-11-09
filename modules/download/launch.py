# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`download_async` (арх §7; ТЗ §2.2): та же работа, что у `download`, без ожидания — **своей фоновой механики нет**.
Тело печатает в свою ленту вызов `run_in_background` (модуль базовых тулов) с нагрузкой `download` и теми же
аргументами — генератором текста ядра (`kernel_generate_tool_call_text_atomic(…, payload=…)`) и обычной дверью
добавления. Дальше эмерджентность (концепт 110 §7.1): распознаватель заводит обёртку ребёнком, обёртка — `download`
своим ребёнком. Тело отвечает сразу: «запущено» (под вызовом встал слот) либо отказ запуска (заполненный отказ
распознавателя); ответ обёртки и результат `download` доедут вызвавшему эскалацией.

Права на печатаемый вызов тело кладёт себе само — сообщениями модуля ролей (`roles_build_rights`, обязательная
процедура 060) **ровно на этот вызов**: `run_in_background` (аргументов нет) и `download` с ограничением каждого
передаваемого аргумента ровно его значением (`str.value_in`). Агенту хватает права на `download_async`: что качать,
решили ограничения его роли на аргументы `download_async`, и лишнего через вызов не получить.

Рестарт после снимка — по отметке: печатный вызов несёт `tool_state=true`; есть он в своей ленте — повтора нет (иначе
скачивание пошло бы дважды в один `.download`), тело отвечает по тому, что легло под ним."""
from kernel.entities.activity import ToolLaunchParams
from kernel.entities.chunks import TextChunk
from kernel.modules import FUNCTION_ASYNC
from modules.download import state, texts
from modules.download.common import (Refusal, browsing_of, checked_url, me, meta_value, own_states, state_message,
                                     text_of)

# CANON-QUESTION: сила самовыданных прав на печатаемый вызов (здесь — сильные ровно на вызов, как решено владельцем для
# `open`/`fetch` 03.11, ТЗ §3.5) для `download_async` в каноне не названа — отчёт захода, «Вопросы архитектору».

ROLES = 'roles'
BUILD_RIGHTS = 'roles_build_rights'
BACKGROUND = 'run_in_background'
DOWNLOAD = 'download'
ANSWER_KEY = 'answer'
REFUSED_KEY = 'recognizer.refused'


def _exact(value):
    return {'assert': 'str.value_in', 'values': [value], 'case_sensitive': True}


async def _grant(activity, arguments):
    """Сильные права ровно на этот вызов — в свою ленту; нет модуля ролей или функции — отказ запуска текстом."""
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(ROLES):
        raise Refusal(texts.text('no_roles'))
    found = next((item for item in ctx.kernel_get_module_public_functions_atomic(ROLES)
                  if item.name == BUILD_RIGHTS), None)
    if found is None or found.function_class != FUNCTION_ASYNC:
        raise Refusal(texts.text('no_roles'))
    constraints = {name: {'constraint': ctx.kernel_dump_strict_yaml_non_atomic(_exact(value))}
                   for name, value in arguments}
    rights = [{'tool': BACKGROUND}, {'tool': DOWNLOAD, 'arguments': constraints}]
    try:
        messages = await ctx.kernel_call_module_function_async(ROLES, BUILD_RIGHTS, rights, True)
    except ValueError as error:          # модуль ролей не собрал право (нет тула `run_in_background` и т. п.)
        raise Refusal(texts.text('not_started', answer=error)) from None
    for message in messages:
        activity.feed.add_message_atomic(message)


def _answer_after(activity, call_id):
    """Сообщение под вызовом (слот или заполненный отказ) — снимком; нет — `None`."""
    messages = activity.feed.snapshot_non_atomic().messages
    ids = [message.id for message in messages]
    if call_id not in ids:
        return None
    for message in messages[ids.index(call_id) + 1:]:
        if meta_value(message, ANSWER_KEY) is True:
            return message
    return None


def _outcome(activity, call_id, url):
    """Исход запуска — сразу, без ожидания: распознаватель отвечает синхронно в той же операции добавления (слот под
    вызовом — обёртка создана; заполненный отказ — нет; ничего — вызов никто не подхватил). Ждать ответа обёртки тело
    не должно: пока оно живо, результат `download`, закончившего раньше, доехал бы эскалацией в его ленту, а не
    вызвавшему (110 §7.1) — тело умирает сразу, и результат идёт вызвавшему."""
    answer = _answer_after(activity, call_id)
    if answer is None:
        return texts.text('not_picked')
    if meta_value(answer, REFUSED_KEY) is True:
        return texts.text('not_started', answer=text_of(answer).strip() or '—')
    return texts.text('started', url=url)


async def download_async_body(url, path=None, replace_policy=None, context=None, referer=None, language=None):
    """Тело `download_async`: печать `run_in_background` с нагрузкой `download` → ответ обёртки (запущено или отказ)."""
    ctx = state.CTX
    activity = me()
    url = checked_url(url)
    browsing_of(referer, language)          # негодное — отказ сразу, а не в фоне
    printed = own_states(activity)
    if printed:
        return _outcome(activity, printed[-1].id, url)
    given = {'url': url, 'path': path, 'replace_policy': replace_policy, 'context': context, 'referer': referer,
             'language': language}
    arguments = tuple((name, value) for name, value in given.items() if isinstance(value, str) and value != '')
    await _grant(activity, arguments)
    text = ctx.kernel_generate_tool_call_text_atomic(BACKGROUND, (), payload=ToolLaunchParams(DOWNLOAD, arguments))
    call_id = activity.feed.add_message_atomic(state_message((TextChunk(text),), activity.id))
    return _outcome(activity, call_id, url)
