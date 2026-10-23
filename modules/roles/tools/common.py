# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее тел тулов ролей: своя активность, разбор id цели и параметров, граница комнаты, ответ «ничего не сделано».

Отказ по вине вызвавшего — текстом ответа (`(None, текст)`), исключение — только баг тела. Повтор, который ничего не
сделал, отвечает своим сообщением с метой `tool_noop=true` (реестр 120, канон v26.69): тело кладёт его последним и
возвращает `None` — ответ тула = последнее сообщение его ленты."""
from kernel.entities.activity import AgentActivity
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import AgentActivityId, Identifier, IdentifierError
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.tools import ToolArgument
from modules.roles import state, texts

NOOP_KEY = 'tool_noop'


def argument(name, ru, en, *, optional=False):
    return ToolArgument(name, 'text', {'ru': ru, 'en': en}, optional=optional)


#: Доп-роли установки (арх модуля §8, v26.53-d): у тулов смены роли и создания агента.
ADDITIONAL_ARGUMENT = argument('additional_roles', 'доп-роли: имя или YAML-список имён — от них только права и запреты',
                               'additional roles: a name or a YAML list of names — only their rights and denials are '
                               'taken', optional=True)


def me():
    """Своя инструментальная активность (живой объект ядра)."""
    return state.CTX.kernel_get_current_activity_atomic()


async def parse_params(text):
    """Аргумент `params` (строгий YAML-отображение) → `(словарь | None, отказ | None)`."""
    if text is None or not text.strip():
        return None, None
    try:
        documents = state.CTX.kernel_parse_strict_yaml_non_atomic(text)
    except ValueError as error:
        return None, await texts.say(state.CTX, 'refused_params', reason=error)
    if len(documents) != 1 or not isinstance(documents[0], dict):
        return None, await texts.say(state.CTX, 'refused_params', reason='not a mapping')
    return documents[0], None


async def parse_additional(text):
    """Аргумент `additional_roles` (одно имя или путь строкой либо строгий YAML-список «- имя» построчно) →
    `(кортеж | (), отказ | None)`."""
    if text is None or not text.strip():
        return (), None
    if '\n' not in text.strip() and not text.strip().startswith('-'):
        return (text.strip(),), None
    try:
        documents = state.CTX.kernel_parse_strict_yaml_non_atomic(text)
    except ValueError as error:
        return (), await texts.say(state.CTX, 'refused_additional', reason=error)
    value = documents[0] if len(documents) == 1 else None
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
        return (), await texts.say(state.CTX, 'refused_additional', reason='not a role name or a list of role names')
    return tuple(item.strip() for item in value), None


async def parse_target(text):
    """Текст id агента → `(id, отказ | None)`."""
    try:
        return Identifier.parse(text, expected=(AgentActivityId,)), None
    except IdentifierError as error:
        return None, await texts.say(state.CTX, 'refused_target', target=text, reason=error)


async def local_target(target_id, me_activity, *, interroom):
    """Цель в этом мире → `(агент, отказ)`; `(None, None)` — в этом мире её нет (межкомнатному — дальняя ветка)."""
    target = state.CTX.kernel_find_activity_atomic(target_id)
    if target is None:
        if interroom:
            return None, None
        return None, await texts.say(state.CTX, 'refused_gone', target=target_id.value)
    if not isinstance(target, AgentActivity):
        return None, await texts.say(state.CTX, 'refused_not_agent', target=target_id.value)
    if not interroom and target.room_id != me_activity.room_id:
        return None, await texts.say(state.CTX, 'refused_outside', target=target_id.value)
    return target, None


def answer(me_activity, text, *, noop=False):
    """Ответ тула сообщением последним в своей ленте (тело затем завершается без значения); `noop` — «ничего не
    сделано — уже было»: `tool_noop=true` (канон v26.69)."""
    message = Message((TextChunk(text),), author=me_activity.id)
    if noop:
        message.meta.set(AREA_GLOBAL, NOOP_KEY, True)
    me_activity.feed.add_message_atomic(message)
    return None


def noop_answer(me_activity, text):
    """Ответ «ничего не сделано — уже было»."""
    return answer(me_activity, text, noop=True)
