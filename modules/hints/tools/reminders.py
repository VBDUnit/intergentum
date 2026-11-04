# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы подсказок (арх §7, §7а, §7б): один «себе» (`reminder` с операцией — решение владельца 04.11) и четыре «для
другой активности» под прямым разрешением.

Тела зовут публичные функции модуля (`public/api.py`) напрямую — одна реализация. «Себе» — цель: агент, позвавший тул
(эмиттер). Постановщик пишется в `hint.by` и у само-напоминаний — по нему мягкий кэп считает «поставленные этим агентом
себе» (оператор и модули постановщика не пишут: кэп их не касается). Снапшот-контракт — рестарт; постановка (`reminder` с `set`, `set_reminder_for`)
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


async def reminder(operation, declaration_id=None, text=None, every=None, scope=None, times=None):
    agent = caller_agent()
    if agent is None:
        return texts.refusal('no_agent')
    chosen = (operation or '').strip().casefold()
    if chosen not in OPERATION_ARGUMENTS:
        return texts.refusal('bad_operation', value=operation)
    passed = {'declaration_id': declaration_id, 'text': text, 'every': every, 'scope': scope, 'times': times}
    extra = [name for name, value in passed.items() if _given(value) and name not in OPERATION_ARGUMENTS[chosen]]
    if extra:
        return texts.refusal('extra_arguments', operation=chosen, names=', '.join(extra),
                             allowed=', '.join(OPERATION_ARGUMENTS[chosen]))
    if not _given(declaration_id):
        if chosen == OPERATION_REMOVE:
            return texts.refusal('need_declaration')
        if not _given(every):
            return texts.refusal('need_every')
        return _set(agent, agent.id, text, every, scope, times)
    item, refusal = _own(agent, declaration_id)
    if refusal is not None:
        return refusal
    if item is None:
        return texts.refusal('not_found', id=declaration_id)
    if chosen == OPERATION_REMOVE:
        api.hints_remove_declaration(agent.id, item.message.id)
        return texts.text('removed', id=item.message.id.value)
    return _change(agent, item, text, every, scope, times)


# --- другой активности (арх §7б) ---


async def set_reminder_for(target_activity_id, text, every, scope=None, times=None):
    target, caller, refusal = target_in_room(target_activity_id)
    if refusal is not None:
        return refusal
    if scope is not None and scope.strip() and scope.strip() != prose.SCOPE_ME:
        return texts.refusal('scope_me_only')
    return _set(target, caller.id, text, every, prose.SCOPE_ME, times, target_phrase=True)


async def remove_reminder_for(target_activity_id, declaration_id):
    target, _caller, refusal = target_in_room(target_activity_id)
    if refusal is not None:
        return refusal
    item, refusal = _own(target, declaration_id)
    if refusal is not None:
        return refusal
    if item is None:
        return texts.refusal('not_found_target', id=declaration_id, target=target.id.value)
    api.hints_remove_declaration(target.id, item.message.id)
    return texts.text('removed', id=item.message.id.value)


async def change_reminder_for(target_activity_id, declaration_id, text=None, every=None, times=None):
    target, _caller, refusal = target_in_room(target_activity_id)
    if refusal is not None:
        return refusal
    item, refusal = _own(target, declaration_id)
    if refusal is not None:
        return refusal
    if item is None:
        return texts.refusal('not_found_target', id=declaration_id, target=target.id.value)
    return _change(target, item, text, every, None, times)


async def list_reminders_for(target_activity_id):
    target, _caller, refusal = target_in_room(target_activity_id)
    if refusal is not None:
        return refusal
    lines = []
    for entry in api.hints_list_declarations(target.id):
        if not entry['own']:
            origin = texts.text('origin_inherited', feed=entry['feed'])
        elif entry['by'] and entry['by'] != target.id.value:
            origin = texts.text('origin_by', by=entry['by'])
        else:
            origin = texts.text('origin_own')
        rendered = prose.render(prose.Declaration(entry['scope'], entry['every'].split()[1],
                                                  int(entry['every'].split()[0]), entry['times'], entry['text']))
        lines.append(texts.text('list_item', id=entry['id'], origin=origin, prose=rendered))
    return '\n'.join(lines) or texts.text('none')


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
SET_REMINDER_FOR = dict(
    name='set_reminder_for',
    description={'ru': 'Поставить напоминание другому агенту твоей комнаты — если он раз за разом забывает что-то '
                       'важное; он увидит декларацию и кто её поставил. Чем больше у него напоминаний, тем чаще отказ '
                       '«не запаривай его».' + _DIRECT['ru'],
                 'en': 'Set a reminder for another agent of your room — when it keeps forgetting something important; '
                       'it sees the declaration and who set it. The more reminders it has, the more often the answer '
                       'is "do not overload it".' + _DIRECT['en']},
    arguments=(_TARGET, _TEXT, _EVERY, argument('scope', 'только me', 'only me', optional=True), _TIMES),
    group=GROUP_ADMIN, required=False, meta=ONLY_DIRECT, default_timeout=DEFAULT_TIMEOUT)
REMOVE_REMINDER_FOR = dict(
    name='remove_reminder_for',
    description={'ru': 'Снять напоминание другого агента твоей комнаты по id декларации.' + _DIRECT['ru'],
                 'en': 'Remove a reminder of another agent of your room by the declaration id.' + _DIRECT['en']},
    arguments=(_TARGET, _DECLARATION), group=GROUP_ADMIN, required=False, meta=ONLY_DIRECT,
    default_timeout=DEFAULT_TIMEOUT)
CHANGE_REMINDER_FOR = dict(
    name='change_reminder_for',
    description={'ru': 'Изменить напоминание другого агента твоей комнаты по id декларации.' + _DIRECT['ru'],
                 'en': 'Change a reminder of another agent of your room by the declaration id.' + _DIRECT['en']},
    arguments=(_TARGET, _DECLARATION, argument('text', 'новый текст', 'new text', optional=True),
               argument('every', 'новая частота', 'new frequency', optional=True), _TIMES),
    group=GROUP_ADMIN, required=False, meta=ONLY_DIRECT, default_timeout=DEFAULT_TIMEOUT)
LIST_REMINDERS_FOR = dict(
    name='list_reminders_for',
    description={'ru': 'Список напоминаний, действующих на другого агента твоей комнаты: свои, поставленные кем-то, '
                       'унаследованные.' + _DIRECT['ru'],
                 'en': 'The reminders acting on another agent of your room: its own, set by someone, inherited.'
                       + _DIRECT['en']},
    arguments=(_TARGET,), group=GROUP_ADMIN, required=False, meta=ONLY_DIRECT, default_timeout=DEFAULT_TIMEOUT)

TOOLS = ((REMINDER, reminder), (SET_REMINDER_FOR, set_reminder_for), (REMOVE_REMINDER_FOR, remove_reminder_for),
         (CHANGE_REMINDER_FOR, change_reminder_for), (LIST_REMINDERS_FOR, list_reminders_for))
