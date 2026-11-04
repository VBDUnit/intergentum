# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты ответов и отказов тулов подсказок на двух языках (навык `tools` §9а). Язык — глобальная переменная
`kernel_language`; нет языка — английский. Проза деклараций — всегда английская (`prose.py`), здесь её нет."""
from modules.hints import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'

BANK = {
    'refused': {'ru': 'отказ: {reason}', 'en': 'refused: {reason}'},
    'bad_id': {'ru': 'идентификатор «{text}» не разобран', 'en': 'identifier «{text}» is not valid'},
    'no_agent': {'ru': 'напоминания ставятся только агентам', 'en': 'reminders are set for agents only'},
    'outside': {'ru': '{target} вне твоей комнаты', 'en': '{target} is outside your room'},
    'not_found': {'ru': 'декларация {id} не найдена в твоей ленте', 'en': 'declaration {id} is not found in your feed'},
    'not_found_target': {'ru': 'декларация {id} не найдена в ленте {target}',
                         'en': 'declaration {id} is not found in the feed of {target}'},
    'bad_every': {'ru': 'every — «N messages», «N minutes» или «N ktokens», получено «{value}»',
                  'en': 'every is "N messages", "N minutes" or "N ktokens", got «{value}»'},
    'too_often': {'ru': 'слишком часто: не чаще чем раз в {limit} {unit}', 'en': 'too often: at most once per {limit} {unit}'},
    'bad_scope': {'ru': 'scope — me, me_and_subagents или everything_inside, получено «{value}»',
                  'en': 'scope is me, me_and_subagents or everything_inside, got «{value}»'},
    'scope_me_only': {'ru': 'чужому агенту — только scope=me: ставь каждому адресно',
                      'en': 'for another agent only scope=me: set it for each one directly'},
    'bad_times': {'ru': 'times — целое больше нуля, получено «{value}»', 'en': 'times is a whole number above zero, got «{value}»'},
    'empty_text': {'ru': 'текст напоминания пуст', 'en': 'the reminder text is empty'},
    'bad_operation': {'ru': 'operation — set (создать; с declaration_id — изменить) или remove (снять по declaration_id), '
                            'получено «{value}»',
                      'en': 'operation is set (create; with declaration_id — change) or remove (by declaration_id), got '
                            '«{value}»'},
    'bad_operation_for': {'ru': 'operation — set (создать; с declaration_id — изменить), remove (снять по declaration_id) '
                                'или list (список напоминаний агента), получено «{value}»',
                          'en': 'operation is set (create; with declaration_id — change), remove (by declaration_id) or '
                                'list (the reminders of the agent), got «{value}»'},
    'extra_arguments_none': {'ru': 'для operation={operation} лишнее: {names} — у неё нет других аргументов',
                             'en': 'for operation={operation} these are extra: {names} — it takes no other arguments'},
    'need_declaration_for': {'ru': 'для operation=remove нужен declaration_id (его дают ответ на set и operation=list)',
                             'en': 'operation=remove needs declaration_id (the answer to set and operation=list give it)'},
    'extra_arguments': {'ru': 'для operation={operation} лишнее: {names} — у неё есть только {allowed}',
                        'en': 'for operation={operation} these are extra: {names} — it takes only {allowed}'},
    'need_declaration': {'ru': 'для operation=remove нужен declaration_id (он есть в самой декларации в твоей ленте)',
                         'en': 'operation=remove needs declaration_id (it is in the declaration in your feed)'},
    'need_every': {'ru': 'для нового напоминания нужны text и every', 'en': 'a new reminder needs text and every'},
    'hard_cap': {'ru': 'предел: у тебя {count} напоминаний ({list}) — сними лишние: reminder с operation=remove',
                 'en': 'limit: you have {count} reminders ({list}) — remove extra ones: reminder with operation=remove'},
    'hard_cap_target': {'ru': 'предел: у {target} уже {count} напоминаний ({list}) — не запаривай его',
                        'en': 'limit: {target} already has {count} reminders ({list}) — do not overload it'},
    'inside_cap': {'ru': 'предел напоминаний «всем внутри»: {count}', 'en': 'limit of "everyone inside" reminders: {count}'},
    'set': {'ru': 'напоминание поставлено, декларация {id}:\n{prose}', 'en': 'reminder set, declaration {id}:\n{prose}'},
    'already': {'ru': 'такое напоминание уже есть, декларация {id}', 'en': 'this reminder already exists, declaration {id}'},
    'removed': {'ru': 'напоминание снято: {id}', 'en': 'reminder removed: {id}'},
    'changed': {'ru': 'напоминание изменено, декларация {id}:\n{prose}', 'en': 'reminder changed, declaration {id}:\n{prose}'},
    'none': {'ru': 'напоминаний нет', 'en': 'no reminders'},
    'list_item': {'ru': '- {id} ({origin}): {prose}', 'en': '- {id} ({origin}): {prose}'},
    'origin_own': {'ru': 'своя', 'en': 'own'},
    'origin_by': {'ru': 'поставлена {by}', 'en': 'set by {by}'},
    'origin_inherited': {'ru': 'унаследована от {feed}', 'en': 'inherited from {feed}'},
    'unit_messages': {'ru': 'ответов', 'en': 'answers'},
    'unit_minutes': {'ru': 'минут', 'en': 'minutes'},
    'unit_ktokens': {'ru': 'тысяч токенов', 'en': 'thousand tokens'},
}


def language():
    found, value = state.CTX.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    return value if found and isinstance(value, str) and value in BANK['refused'] else DEFAULT_LANGUAGE


def text(_key, **values):
    bank = BANK[_key]
    template = bank.get(language()) or bank[DEFAULT_LANGUAGE]
    return template.format(**values) if values else template


def refusal(_key, **values):
    """Честный отказ тула — текст ответа, не исключение."""
    return text('refused', reason=text(_key, **values))
