# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы подсказок (арх §7, §7а, §7б): «себе» — `reminder` с операцией (решение владельца 04.11), «другому агенту» —
`reminder_for` с операцией под прямым разрешением (ТЗ «Порядок 04.11» §2б).

Тела зовут публичные функции модуля (`public/api.py`) напрямую — одна реализация. «Себе» — цель: агент, позвавший тул
(эмиттер). Постановщик пишется в `hint.by` и у само-напоминаний — по нему мягкий кэп считает «поставленные этим агентом
себе» (оператор и модули постановщика не пишут: кэп их не касается). Снапшот-контракт — рестарт; постановка (`set` у `reminder` и `reminder_for`)
сверяет: такая же декларация от того же постановщика уже есть — не дублирует."""
import dataclasses

from modules.hints import declarations as decl
from modules.hints import prose, state, texts
from modules.hints.public import api
from modules.hints.tools.common import (DEFAULT_TIMEOUT, GROUP, GROUP_ADMIN, argument, caller_agent,
                                        declarations_in, parse_declaration, parse_every, parse_scope, parse_times,
                                        resistance, short_list, softcap, target_in_room)

ONLY_DIRECT = (('only_direct_resolution', True),)


def _existing(agent_id, by, rendered):
    for item in declarations_in(agent_id, by):
        if prose.render(item.parsed) == rendered:
            return item
    return None


def _set(agent, by, text, every, scope, times, *, target_phrase=None):
    """Общее тело постановки: проверки → кэп → декларация."""
    if text is None or not text.strip():
        return texts.refusal('empty_text')
    every_text, refusal = parse_every(every)
    if refusal is not None:
        return refusal
    scope_value, refusal = parse_scope(scope)
    if refusal is not None:
        return refusal
    times_value, refusal = parse_times(times, state.SETTINGS.limits.default_times)
    if refusal is not None:
        return refusal
    declaration = api.build(text, every_text, scope_value, times_value)
    existing = _existing(agent.id, by, prose.render(declaration))
    if existing is not None:
        return texts.text('already', id=existing.message.id.value)
    mine = declarations_in(agent.id, None if target_phrase else by)
    if scope_value == prose.SCOPE_INSIDE:
        inside = [item for item in mine if item.parsed.scope == prose.SCOPE_INSIDE]
        if len(inside) >= state.SETTINGS.softcap.hard_everything_inside:
            return texts.refusal('inside_cap', count=len(inside))
    verdict = softcap(len(mine))
    if verdict == 'hard':
        if target_phrase:
            return texts.refusal('hard_cap_target', target=agent.id.value, count=len(mine), list=short_list(mine))
        return texts.refusal('hard_cap', count=len(mine), list=short_list(mine))
    if verdict == 'soft':
        return resistance(mine)
    message_id = api.hints_add_declaration(agent.id, declaration.text, every_text, scope_value, times_value, by=by)
    return texts.text('set', id=message_id.value, prose=prose.render(declaration))


def _own(agent, value):
    """Декларация в ленте агента по id → `(сообщение, отказ)`."""
    message_id, refusal = parse_declaration(value)
    if refusal is not None:
        return None, refusal
    for item in declarations_in(agent.id):
        if item.message.id == message_id:
            return item, None
    return None, None


def _change(agent, item, text, every, scope, times):
    every_text = None
    if every is not None and every.strip():
        every_text, refusal = parse_every(every)
        if refusal is not None:
            return refusal
    scope_value = None
    if scope is not None and scope.strip():
        scope_value, refusal = parse_scope(scope)
        if refusal is not None:
            return refusal
    times_value = None
    if times is not None and times.strip():
        times_value, refusal = parse_times(times, None)
        if refusal is not None:
            return refusal
    api.hints_update_declaration(agent.id, item.message.id, text if text and text.strip() else None, every_text,
                                 scope_value, times_value)
    message = state.CTX.kernel_get_message_atomic(agent.id, item.message.id)
    return texts.text('changed', id=item.message.id.value, prose=decl.text_of(message))


# --- себе: один тул с операцией (решение владельца 04.11) ---

OPERATION_SET = 'set'
OPERATION_REMOVE = 'remove'
#: Аргументы, которые операция принимает (кроме самой `operation`).
OPERATION_ARGUMENTS = {OPERATION_SET: ('declaration_id', 'text', 'every', 'scope', 'times'),
                       OPERATION_REMOVE: ('declaration_id',)}


def _given(value):
    return value is not None and (not isinstance(value, str) or value.strip() != '')


def _operate(agent, by, operation, passed, *, target):
    """Общее тело `reminder` и `reminder_for`: разбор операции и её аргументов → поставить, изменить, снять, список.
    `target` — чужой агент (отказы и `scope` — для чужого: только me)."""
    choices = OPERATION_ARGUMENTS_FOR if target else OPERATION_ARGUMENTS
    chosen = (operation or '').strip().casefold()
    if chosen not in choices:
        return texts.refusal('bad_operation_for' if target else 'bad_operation', value=operation)
    extra = [name for name, value in passed.items() if _given(value) and name not in choices[chosen]]
    if extra:
        if not choices[chosen]:
            return texts.refusal('extra_arguments_none', operation=chosen, names=', '.join(extra))
        return texts.refusal('extra_arguments', operation=chosen, names=', '.join(extra),
                             allowed=', '.join(choices[chosen]))
    if chosen == OPERATION_LIST:
        return _listing(agent)
    scope = passed['scope']
    if target and _given(scope) and scope.strip() != prose.SCOPE_ME:
        return texts.refusal('scope_me_only')
    if not _given(passed['declaration_id']):
        if chosen == OPERATION_REMOVE:
            return texts.refusal('need_declaration_for' if target else 'need_declaration')
        if not _given(passed['every']):
            return texts.refusal('need_every')
        return _set(agent, by, passed['text'], passed['every'], prose.SCOPE_ME if target else scope, passed['times'],
                    target_phrase=target or None)
    item, refusal = _own(agent, passed['declaration_id'])
    if refusal is not None:
        return refusal
    if item is None:
        if target:
            return texts.refusal('not_found_target', id=passed['declaration_id'], target=agent.id.value)
        return texts.refusal('not_found', id=passed['declaration_id'])
    if chosen == OPERATION_REMOVE:
        api.hints_remove_declaration(agent.id, item.message.id)
        return texts.text('removed', id=item.message.id.value)
    return _change(agent, item, passed['text'], passed['every'], None if target else scope, passed['times'])


def _listing(agent):
    lines = []
    for entry in api.hints_list_declarations(agent.id):
        if not entry['own']:
            origin = texts.text('origin_inherited', feed=entry['feed'])
        elif entry['by'] and entry['by'] != agent.id.value:
            origin = texts.text('origin_by', by=entry['by'])
        else:
            origin = texts.text('origin_own')
        rendered = prose.render(prose.Declaration(entry['scope'], entry['every'].split()[1],
                                                  int(entry['every'].split()[0]), entry['times'], entry['text']))
        lines.append(texts.text('list_item', id=entry['id'], origin=origin, prose=rendered))
    return '\n'.join(lines) or texts.text('none')


async def reminder(operation, declaration_id=None, text=None, every=None, scope=None, times=None):
    agent = caller_agent()
    if agent is None:
        return texts.refusal('no_agent')
    passed = {'declaration_id': declaration_id, 'text': text, 'every': every, 'scope': scope, 'times': times}
    return _operate(agent, agent.id, operation, passed, target=False)


# --- другой активности (арх §7б; ТЗ «Порядок 04.11» §2б: один тул с операцией) ---

OPERATION_LIST = 'list'
#: У чужого агента — ещё список (себе он не нужен: декларации видны в своей ленте).
OPERATION_ARGUMENTS_FOR = dict(OPERATION_ARGUMENTS, **{OPERATION_LIST: ()})


async def reminder_for(target_activity_id, operation, declaration_id=None, text=None, every=None, scope=None,
                       times=None):
    target, caller, refusal = target_in_room(target_activity_id)
    if refusal is not None:
        return refusal
    passed = {'declaration_id': declaration_id, 'text': text, 'every': every, 'scope': scope, 'times': times}
    return _operate(target, caller.id, operation, passed, target=True)


# --- дескрипторы ---

_TEXT = argument('text', 'что напоминать; варианты {а|б} и {{global.имя}} допустимы; фигурные скобки буквально — в '
                         '{{#raw}}…{{/raw}}',
                 'what to remind; variants {a|b} and {{global.name}} are allowed; literal braces — inside '
                 '{{#raw}}…{{/raw}}')
_EVERY = argument('every', 'как часто: «N messages» (каждые N твоих ответов), «N minutes» (не чаще раза в 30 минут), '
                           '«N ktokens» (не чаще чем каждые 5 тысяч токенов)',
                  'how often: "N messages" (every N of your answers), "N minutes" (at most once per 30 minutes), '
                  '"N ktokens" (at most every 5 thousand tokens)')
_SCOPE = argument('scope', 'кому: me (по умолчанию), me_and_subagents, everything_inside (только с правом роли)',
                  'to whom: me (default), me_and_subagents, everything_inside (only with a role right)', optional=True)
_TIMES = argument('times', 'сколько раз напомнить (по умолчанию — из настроек модуля)',
                  'how many times to remind (default — from the module settings)', optional=True)
_DECLARATION = argument('declaration_id', 'id сообщения-декларации (он есть в самой декларации и в ответе reminder)',
                        'id of the declaration message (it is in the declaration and in the reminder answer)')
_TARGET = argument('target_activity_id', 'id агента в твоей комнате', 'id of an agent in your room')

REMINDER = dict(
    name='reminder',
    description={
        'ru': 'Напоминание себе: текст будет приходить тебе свежим сообщением — после каждых N твоих ответов, или раз '
              'в N минут, или каждые N тысяч токенов, — столько раз, сколько укажешь. operation=set — поставить (с '
              'declaration_id — изменить: что не указано, остаётся как было); operation=remove — снять по '
              'declaration_id.\n'
              'Когда нужно: есть что-то, что легко забыть по ходу длинной работы (формат вывода, обязательная проверка '
              'перед действием, запись таймкодов); и особенно — если пользователь ткнул тебя в то, что ты уже забыл, '
              'или ты сам замечаешь, что сбиваешься: это дрейф, напоминание — лекарство.\n'
              'Что будет: декларация ляжет в твою ленту обычным сообщением «I will remind you every N …: «…»» с её id — '
              'ты её видишь всегда, отдельного списка нет и не нужно.\n'
              'Чем больше у тебя напоминаний, тем чаще я отвечу «ты уверен?» и не поставлю новое — это не ошибка и не '
              'запрет, а повод перечитать свои декларации и снять устаревшие; повторный вызов — просто новая попытка.',
        'en': 'A reminder for yourself: its text will come to you as a fresh message — after every N of your answers, '
              'or once per N minutes, or every N thousand tokens — as many times as you say. operation=set — set it '
              '(with declaration_id — change it: what you do not give stays as it was); operation=remove — remove it '
              'by declaration_id.\n'
              'When: there is something easy to forget during long work (output format, a check before an action, '
              'writing timecodes); and especially if the user pointed out that you forgot something, or you notice '
              'yourself drifting: that is drift, and a reminder is the cure.\n'
              'What happens: the declaration lands in your feed as a plain message "I will remind you every N …: «…»" '
              'with its id — you always see it, there is no separate list and none is needed.\n'
              'The more reminders you have, the more often I answer "are you sure?" and do not add a new one — this is '
              'not an error and not a ban, but a reason to reread your declarations and drop stale ones; calling again '
              'is just a new try.'},
    arguments=(argument('operation', 'set — поставить или изменить; remove — снять',
                        'set — set or change; remove — remove'),
               argument('declaration_id', 'id декларации — для изменения и снятия (он есть в самой декларации)',
                        'declaration id — to change or remove (it is in the declaration itself)', optional=True),
               dataclasses.replace(_TEXT, optional=True), dataclasses.replace(_EVERY, optional=True), _SCOPE, _TIMES),
    group=GROUP, required=False, default_timeout=DEFAULT_TIMEOUT)
_DIRECT = {'ru': ' Требует прямого разрешения в роли; работает только внутри твоей комнаты.',
           'en': ' Needs a direct right in the role; works only inside your room.'}
REMINDER_FOR = dict(
    name='reminder_for',
    description={'ru': 'Напоминания другому агенту твоей комнаты — если он раз за разом забывает что-то важное. '
                       'operation=set — поставить (с declaration_id — изменить), remove — снять по declaration_id, list '
                       '— какие напоминания на него действуют (свои, поставленные кем-то, унаследованные). Он видит '
                       'декларацию и кто её поставил. Чем больше у него напоминаний, тем чаще отказ «не запаривай его».'
                       + _DIRECT['ru'],
                 'en': 'Reminders for another agent of your room — when it keeps forgetting something important. '
                       'operation=set — set one (with declaration_id — change it), remove — remove by declaration_id, '
                       'list — which reminders act on it (its own, set by someone, inherited). It sees the declaration '
                       'and who set it. The more reminders it has, the more often the answer is "do not overload it".'
                       + _DIRECT['en']},
    arguments=(_TARGET,
               argument('operation', 'set — поставить или изменить; remove — снять; list — список',
                        'set — set or change; remove — remove; list — list'),
               argument('declaration_id', 'id декларации — для изменения и снятия', 'declaration id — to change or '
                        'remove', optional=True),
               dataclasses.replace(_TEXT, optional=True), dataclasses.replace(_EVERY, optional=True),
               argument('scope', 'только me', 'only me', optional=True), _TIMES),
    group=GROUP_ADMIN, required=False, meta=ONLY_DIRECT, default_timeout=DEFAULT_TIMEOUT)

TOOLS = ((REMINDER, reminder), (REMINDER_FOR, reminder_for))
