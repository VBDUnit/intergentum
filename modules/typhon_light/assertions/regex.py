# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения группы «регулярные выражения» (арх §11.1) — одиннадцать, имена `typhon.regex_*`.

Одна операция `tre` — прямой вызов движка; несколько шагов над коллекцией — один прогон статичного кода модуля
(шаблон и данные — входами, не вклейкой в текст кода).

Две оговорки, вынесенные в отчёт захода:
- движок `tre` не принимает байтовых шаблонов, поэтому `regex_bytes_search` переводит байты в текст один к одному
  (latin-1) и ищет с флагом ASCII — так классы символов и регистр ведут себя как у байтовых регулярок;
- у `regex_dict_mapped_asserts` «пара преобразована шаблоном» понята как замена и в ключе, и в значении.
  # CANON-QUESTION: что именно преобразуется в паре словаря — ключ, значение или оба (арх §11.1 не уточняет)."""
import functools

from kernel.rules import AssertionParameter
from kernel.rules import kit
from modules.typhon_light import flags, run
from modules.typhon_light.assertions.common import (ASCII_FLAG, BYTES_AS_TEXT, checked, never, not_ready, prose,
                                                    short, unreachable, value_of)
from modules.typhon_light.lib import typhon_light as lib

PATTERN = AssertionParameter('pattern', 'str')
FLAGS = AssertionParameter('flags', 'str', default='')
REPLACEMENT = AssertionParameter('replacement', 'str')
INNER = AssertionParameter('inner', 'assertion')

EACH_MAPPED_CODE = '[tre.sub(pattern, replacement, item) for item in value]'
DICT_MAPPED_CODE = 'dict([(tre.sub(pattern, replacement, k), tre.sub(pattern, replacement, v)) for k, v in value.items()])'
SET_MAPPED_CODE = 'set([tre.sub(pattern, replacement, item) for item in value])'
NONE_OF_CODE = '[p for p in patterns if tre.search(p, value) is not None]'


def _source(pattern, flags_text=''):
    return f'шаблон {pattern!r}' + (f', флаги {flags_text!r}' if flags_text else '')


def _regex(name, operation, pattern, *args):
    return value_of(name, run.regex_job(operation, pattern, *args), _source(pattern))


# --- листья ---

async def fullmatch_async(argument, pattern, flags='', ctx=None):
    snapshot = await _regex('typhon.regex_fullmatch', 'fullmatch', pattern, argument, _mask(flags))
    return True if snapshot is not None else kit.fail(ctx, 'значение не соответствует шаблону целиком',
                                                      'the value does not match the pattern as a whole')


async def search_async(argument, pattern, flags='', ctx=None):
    snapshot = await _regex('typhon.regex_search', 'search', pattern, argument, _mask(flags))
    return True if snapshot is not None else kit.fail(ctx, 'совпадений с шаблоном нет', 'no match with the pattern')


async def match_count_async(argument, pattern, min, max, flags='', ctx=None):
    found = await _regex('typhon.regex_match_count_in_range', 'findall', pattern, argument, _mask(flags))
    count = len(found)
    if min <= count <= max:
        return True
    return kit.fail(ctx, f'совпадений {count}, нужно от {min} до {max}', f'{count} matches, {min} to {max} required')


async def none_of_async(argument, patterns, ctx=None):
    job = run.code_job(NONE_OF_CODE, {'patterns': list(patterns), 'value': argument})
    matched = await value_of('typhon.regex_matches_none_of', job, f'шаблоны {list(patterns)!r}')
    if not matched:
        return True
    return kit.fail(ctx, f'есть совпадения с шаблонами: {short(matched)}', f'matches the patterns: {short(matched)}')


async def bytes_search_async(argument, pattern, ctx=None):
    if not isinstance(argument, bytes):
        raise TypeError(f'typhon.regex_bytes_search: значение — байты, получено {type(argument).__name__}')
    snapshot = await _regex('typhon.regex_bytes_search', 'search', pattern.decode(BYTES_AS_TEXT),
                            argument.decode(BYTES_AS_TEXT), ASCII_FLAG)
    return True if snapshot is not None else kit.fail(ctx, 'совпадений с байтовым шаблоном нет',
                                                      'no match with the byte pattern')


async def completes_async(argument, pattern, ctx=None):
    """Осуществимость, а не результат (арх §11.1): остановка защитой — штатная ложь; прочие ошибки — исключение. Запас —
    настройка модуля `[limits].serotonin_assertions`; ни в имени, ни в параметрах его нет — агент его не видит."""
    result = await run.execute(run.regex_job('search', pattern, argument), run.PATH_ASSERTION, report_source=_source(pattern))
    if result.ok:
        return True
    if result.error.kind == lib.ErrorKind.BURNOUT:
        return kit.fail(ctx, 'применение шаблона к значению требует чрезмерной работы',
                        'applying the pattern to the value takes excessive work')
    return checked('typhon.regex_completes', result, _source(pattern))


def _mask(text):
    """Флаги параметра узла (имена через запятую) → маска движка; чужое имя — ошибка автора дерева."""
    return flags.parse(text or None)


# --- составные: прогон Typhon данными `kit.fetch`, проверка вложенным деревом ---

def named_group_body(argument, pattern, group, inner, ctx):
    fetch = functools.partial(_regex, 'typhon.regex_named_group_asserts', 'search', pattern, argument)
    snapshot = yield kit.fetch(not_ready, fetch, 'совпадение шаблона')
    if snapshot is None:
        return kit.fail(ctx, 'совпадений с шаблоном нет', 'no match with the pattern')
    if group not in snapshot['groupdict']:
        raise ValueError(f'typhon.regex_named_group_asserts: в шаблоне {pattern!r} нет именованной группы «{group}»')
    return (yield from kit.transform(snapshot['groupdict'][group], inner, ctx,
                                     (f'группы «{group}»', f'the group «{group}»')))


def _mapped(name, operation_or_code, argument, pattern, replacement, inner, ctx, what):
    if operation_or_code == 'sub':
        fetch = functools.partial(_regex, name, 'sub', pattern, replacement, argument)
    else:
        job = run.code_job(operation_or_code, {'pattern': pattern, 'replacement': replacement, 'value': argument})
        fetch = functools.partial(value_of, name, job, _source(pattern))
    transformed = yield kit.fetch(not_ready, fetch, 'преобразованное значение')
    return (yield from kit.transform(transformed, inner, ctx, what))


def transformed_body(argument, pattern, replacement, inner, ctx):
    return (yield from _mapped('typhon.regex_transformed_asserts', 'sub', argument, pattern, replacement, inner, ctx,
                               ('преобразованного значения', 'the transformed value')))


def each_mapped_body(argument, pattern, replacement, inner, ctx):
    return (yield from _mapped('typhon.regex_each_mapped_asserts', EACH_MAPPED_CODE, argument, pattern, replacement,
                               inner, ctx, ('преобразованного списка', 'the transformed list')))


def dict_mapped_body(argument, pattern, replacement, inner, ctx):
    return (yield from _mapped('typhon.regex_dict_mapped_asserts', DICT_MAPPED_CODE, argument, pattern, replacement,
                               inner, ctx, ('преобразованного словаря', 'the transformed dict')))


def set_mapped_body(argument, pattern, replacement, inner, ctx):
    return (yield from _mapped('typhon.regex_set_mapped_asserts', SET_MAPPED_CODE, argument, pattern, replacement,
                               inner, ctx, ('преобразованного множества', 'the transformed set')))


# --- регистрации ---

def _leaf(name, body_async, schema, ru, en, description):
    return dict(name=name, body=unreachable, schema=schema, sync_allowed=False, description=description,
                prose=prose(ru, en), can_run_sync=never, body_async=body_async,
                disable_code_protection_because_author_guarantees_safety=True)


def _composite(name, body, schema, ru, en, description):
    return dict(name=name, body=body, schema=schema, sync_allowed=False, description=description, prose=prose(ru, en),
                awaits=True, disable_code_protection_because_author_guarantees_safety=True)


ASSERTIONS = (
    _leaf('typhon.regex_fullmatch', fullmatch_async, (PATTERN, FLAGS),
          'значение полностью соответствует шаблону {pattern!r}', 'the value fully matches the pattern {pattern!r}',
          'значение целиком соответствует регулярному выражению (TyphonRegex)'),
    _leaf('typhon.regex_search', search_async, (PATTERN, FLAGS),
          'в значении найдено хотя бы одно совпадение с шаблоном {pattern!r}',
          'the value contains at least one match of the pattern {pattern!r}',
          'в значении есть совпадение с регулярным выражением (TyphonRegex)'),
    _leaf('typhon.regex_match_count_in_range', match_count_async,
          (PATTERN, AssertionParameter('min', 'int'), AssertionParameter('max', 'int'), FLAGS),
          'число совпадений шаблона {pattern!r} в значении — от {min} до {max}',
          'the number of matches of the pattern {pattern!r} in the value is from {min} to {max}',
          'число совпадений регулярного выражения в диапазоне включительно'),
    _composite('typhon.regex_named_group_asserts', named_group_body,
               (PATTERN, AssertionParameter('group', 'str'), INNER),
               'именованная группа «{group}» первого совпадения шаблона {pattern!r} удовлетворяет: {inner}',
               'the named group «{group}» of the first match of the pattern {pattern!r} satisfies: {inner}',
               'именованная группа первого совпадения проверяется вложенным деревом'),
    _leaf('typhon.regex_matches_none_of', none_of_async, (AssertionParameter('patterns', 'str_list'),),
          'значение не содержит совпадений ни с одним из шаблонов {patterns!r}',
          'the value contains no match of any of the patterns {patterns!r}',
          'ни один из шаблонов не находит совпадения в значении'),
    _leaf('typhon.regex_bytes_search', bytes_search_async, (AssertionParameter('pattern', 'bytes'),),
          'в байтах значения найдено совпадение с байтовым шаблоном {pattern!r}',
          'the value bytes contain a match of the byte pattern {pattern!r}',
          'поиск байтового шаблона в байтах значения'),
    _leaf('typhon.regex_completes', completes_async, (PATTERN,),
          'применение шаблона {pattern!r} к значению выполнимо без чрезмерной работы',
          'applying the pattern {pattern!r} to the value is feasible without excessive work',
          'осуществимость применения шаблона: остановка защитой — ложь, прочие ошибки — исключение'),
    _composite('typhon.regex_transformed_asserts', transformed_body, (PATTERN, REPLACEMENT, INNER),
               'для значения, преобразованного шаблоном {pattern!r} в {replacement!r}, верно: {inner}',
               'for the value transformed by the pattern {pattern!r} into {replacement!r}: {inner}',
               'значение после замены шаблоном проверяется вложенным деревом'),
    _composite('typhon.regex_each_mapped_asserts', each_mapped_body, (PATTERN, REPLACEMENT, INNER),
               'для списка, каждый элемент которого преобразован шаблоном {pattern!r} в {replacement!r}, верно: {inner}',
               'for the list with every item transformed by the pattern {pattern!r} into {replacement!r}: {inner}',
               'список после замены шаблоном в каждом элементе проверяется вложенным деревом'),
    _composite('typhon.regex_dict_mapped_asserts', dict_mapped_body, (PATTERN, REPLACEMENT, INNER),
               'для словаря, каждая пара которого преобразована шаблоном {pattern!r} в {replacement!r}, верно: {inner}',
               'for the dict with every pair transformed by the pattern {pattern!r} into {replacement!r}: {inner}',
               'словарь после замены шаблоном в ключах и значениях проверяется вложенным деревом'),
    _composite('typhon.regex_set_mapped_asserts', set_mapped_body, (PATTERN, REPLACEMENT, INNER),
               'для множества, каждый элемент которого преобразован шаблоном {pattern!r} в {replacement!r}, верно: {inner}',
               'for the set with every item transformed by the pattern {pattern!r} into {replacement!r}: {inner}',
               'множество после замены шаблоном в каждом элементе проверяется вложенным деревом'),
)
