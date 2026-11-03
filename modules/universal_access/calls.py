# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дочерние вызовы (арх §7, справблок §2; ТЗ §3.3, §3.5): тул не добывает сам — он **зовёт тулы поставщиков** так, как
положено, печатью вызова в свою ленту (генератор текста ядра + дверь добавления сообщения); дальше эмерджентность
(концепт 110 §4 «тул-в-туле»): распознаватель заводит ребёнка и слот под вызовом, пересылка кладёт в слот последнее
сообщение ребёнка. Ответ дочернего тула — чанки слота.

Права на дочерние вызовы тул кладёт себе сам **сильными** (решение владельца 03.11, ТЗ §3.5) — сообщениями модуля
ролей (`roles_build_rights(…, True)`, обязательная процедура 060): агенту хватает права на `open`/`fetch`, что можно
открывать — решают ограничения его роли на `sources`. Ограничение каждого передаваемого аргумента — ровно его значения
(`str.value_in`). Права на один тул в ленте складываются по «И» (навык tool-rights §1 п.3), поэтому на тул кладётся
**одно** право на всю пачку — перечень всех значений, которые пачка ему передаст (`grant`), а не право на каждый вызов.

Ждать заполнения слота — секундомером ядра квантами (пауза мира срок не двигает), с проверкой «модуль жив»; общий
срок — таймаут тула (ядро). Распознаватель отвечает синхронно в той же операции добавления: под вызовом сразу стоит
слот (ребёнок создан) или заполненный отказ; ничего — вызов никто не подхватил."""
import dataclasses

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.modules import FUNCTION_ASYNC
from modules.universal_access import state, texts

ROLES = 'roles'
BUILD_RIGHTS = 'roles_build_rights'
ANSWER_KEY = 'answer'
REFUSED_KEY = 'recognizer.refused'
#: Квант ожидания слота, секунды: ответ поставщика — секунды и дольше (сеть, диск, пул), полсекунды опоздания
#: незаметны, а опрос ленты чаще — лишняя работа.
QUANTUM = 0.5


class ChildRefusal(Exception):
    """Дочерний вызов не состоялся (отказ распознавателя, модуль ролей не собрал право, вызов никто не подхватил):
    текст для агента."""


class RolesMissing(ChildRefusal):
    """Нет модуля ролей или его функции `roles_build_rights`: право на дочерний вызов выдать нечем."""


@dataclasses.dataclass(frozen=True)
class Answer:
    """Ответ дочернего тула: чанки слота и его мета (видимые имена ключей → значения)."""
    chunks: tuple
    meta: dict

    def text(self):
        return ''.join(chunk.text for chunk in self.chunks if isinstance(chunk, TextChunk)).strip()


def _exact(values):
    return {'assert': 'str.value_in', 'values': sorted(set(values)), 'case_sensitive': True}


def _with_default(tool, name, values):
    """Значения ограничения и умолчание аргумента у тула, если оно есть: распознаватель сверяет право и с тем, что тул
    получит, когда аргумент не передан (WARNING `recognizer.default_fails_constraint` на право, отвергающее умолчание);
    без аргумента тул получает ровно умолчание — его же значение и разрешается, ничего сверх."""
    info = state.CTX.kernel_get_tool_info_atomic(tool)
    default = next((argument.default for argument in info.arguments if argument.name == name), None)
    return list(values) + ([default] if default is not None else [])


async def grant(activity, rights):
    """Сильные права в свою ленту: `rights` — `[(тул, {аргумент: значения})]`, по одному праву на тул. Нет модуля
    ролей или его функции — `RolesMissing`; модуль ролей не собрал право — `ChildRefusal` с его причиной."""
    ctx = state.CTX
    if not rights:
        return
    tools = ', '.join(tool for tool, _ in rights)
    if not ctx.kernel_module_exists_atomic(ROLES):
        raise RolesMissing(tools)
    found = next((item for item in ctx.kernel_get_module_public_functions_atomic(ROLES)
                  if item.name == BUILD_RIGHTS), None)
    if found is None or found.function_class != FUNCTION_ASYNC:
        raise RolesMissing(tools)
    built = [{'tool': tool, 'arguments': {name: {'constraint': ctx.kernel_dump_strict_yaml_non_atomic(
        _exact(_with_default(tool, name, values)))} for name, values in arguments.items()}}
             for tool, arguments in rights]
    try:
        messages = await ctx.kernel_call_module_function_async(ROLES, BUILD_RIGHTS, built, True)
    except ValueError as error:          # модуль ролей не собрал право — причина его словами
        raise ChildRefusal(str(error)) from None
    for message in messages:
        activity.feed.add_message_atomic(message)


def _meta(snapshot):
    return {key.name: value for key, value in snapshot.meta}


def _answer_after(activity, call_id):
    """Сообщение-ответ под вызовом (слот или заполненный отказ) — снимком; нет — `None`."""
    messages = activity.feed.snapshot_non_atomic().messages
    ids = [message.id for message in messages]
    if call_id not in ids:
        return None
    for message in messages[ids.index(call_id) + 1:]:
        if _meta(message).get(ANSWER_KEY) is True:
            return message
    return None


def _settled(answer):
    return bool(answer.chunks) or _meta(answer).get(REFUSED_KEY) is True


async def call(activity, tool, arguments):
    """Напечатать вызов `tool` с аргументами (пары «имя, текст») в свою ленту и дождаться ответа → `Answer`; отказ
    распознавателя и неподхваченный вызов — `ChildRefusal` с текстом."""
    ctx = state.CTX
    text = ctx.kernel_generate_tool_call_text_atomic(tool, tuple(arguments))
    call_id = activity.feed.add_message_atomic(Message((TextChunk(text),), author=activity.id))
    answer = _answer_after(activity, call_id)
    if answer is None:
        raise ChildRefusal(texts.text('not_picked', tool=tool))
    while not _settled(answer):
        await ctx.kernel_create_stopwatch_atomic(QUANTUM).wait_async(sanity=state.alive)
        answer = _answer_after(activity, call_id)
    found = Answer(tuple(answer.chunks), _meta(answer))
    if found.meta.get(REFUSED_KEY) is True:
        raise ChildRefusal(texts.text('not_started', tool=tool, answer=found.text() or '—'))
    return found
