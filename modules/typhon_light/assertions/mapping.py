# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения группы «конвертация коллекций» (арх §11.4) — шесть: преобразование делает Typhon, проверку результата —
штатное вложенное дерево (связь Typhon с движком правил в обратную сторону).

Выражение над коллекцией — один прогон: статичный код модуля применяет выражение автора к каждому элементу через
`eval` языка (выражение видит элемент в переменной `value`, глобальные — в `global_vars`). Код (многострочный) — по
прогону на элемент: его значение — последнее выражение, а `exec` языка значения не возвращает; цена — процесс на
элемент, отмечена в отчёте захода.

У словарей пара — переменные `key` и `value`, результат выражения или кода становится новым значением того же ключа.
# CANON-QUESTION: «каждая пара преобразована выражением» (арх §11.4) — чем становится результат: новым значением,
# новой парой или чем-то ещё; принято «новым значением ключа» (вопрос в отчёте)."""
import functools

from kernel.rules import AssertionParameter
from kernel.rules import kit
from modules.typhon_light import run
from modules.typhon_light.assertions.common import GLOBAL_VARS, global_vars, not_ready, prose, value_of

EXPRESSION = AssertionParameter('expression', 'str')
CODE = AssertionParameter('code', 'str')
INNER = AssertionParameter('inner', 'assertion')

LIST_BY_EXPRESSION = '[eval(expression) for value in items]'
SET_BY_EXPRESSION = 'set([eval(expression) for value in items])'
DICT_BY_EXPRESSION = 'dict([(key, eval(expression)) for key, value in items.items()])'


async def _by_expression(name, code, expression, items):
    job = run.code_job(code, {'expression': expression, 'items': items, GLOBAL_VARS: global_vars()})
    return await value_of(name, job, expression)


async def _by_code(name, code, items, kind):
    """По прогону на элемент (пару); `kind` — во что собрать: list / set / dict."""
    shared = global_vars()
    if kind == 'dict':
        out = {}
        for key, value in items.items():
            out[key] = await value_of(name, run.code_job(code, {'key': key, 'value': value, GLOBAL_VARS: shared}), code)
        return out
    out = [await value_of(name, run.code_job(code, {'value': item, GLOBAL_VARS: shared}), code) for item in items]
    return set(out) if kind == 'set' else out


def _check(fetch, inner, ctx, what):
    transformed = yield kit.fetch(not_ready, fetch, 'преобразованная коллекция')
    return (yield from kit.transform(transformed, inner, ctx, what))


def list_by_expression_body(argument, expression, inner, ctx):
    fetch = functools.partial(_by_expression, 'typhon.list_mapped_by_expression_asserts', LIST_BY_EXPRESSION,
                              expression, list(argument))
    return (yield from _check(fetch, inner, ctx, ('преобразованного списка', 'the transformed list')))


def list_by_code_body(argument, code, inner, ctx):
    fetch = functools.partial(_by_code, 'typhon.list_mapped_by_code_asserts', code, list(argument), 'list')
    return (yield from _check(fetch, inner, ctx, ('преобразованного списка', 'the transformed list')))


def dict_by_expression_body(argument, expression, inner, ctx):
    fetch = functools.partial(_by_expression, 'typhon.dict_mapped_by_expression_asserts', DICT_BY_EXPRESSION,
                              expression, dict(argument))
    return (yield from _check(fetch, inner, ctx, ('преобразованного словаря', 'the transformed dict')))


def dict_by_code_body(argument, code, inner, ctx):
    fetch = functools.partial(_by_code, 'typhon.dict_mapped_by_code_asserts', code, dict(argument), 'dict')
    return (yield from _check(fetch, inner, ctx, ('преобразованного словаря', 'the transformed dict')))


def set_by_expression_body(argument, expression, inner, ctx):
    fetch = functools.partial(_by_expression, 'typhon.set_mapped_by_expression_asserts', SET_BY_EXPRESSION,
                              expression, list(argument))
    return (yield from _check(fetch, inner, ctx, ('преобразованного множества', 'the transformed set')))


def set_by_code_body(argument, code, inner, ctx):
    fetch = functools.partial(_by_code, 'typhon.set_mapped_by_code_asserts', code, list(argument), 'set')
    return (yield from _check(fetch, inner, ctx, ('преобразованного множества', 'the transformed set')))


def _composite(name, body, parameter, ru, en, description):
    return dict(name=name, body=body, schema=(parameter, INNER), sync_allowed=False, description=description,
                prose=prose(ru, en), awaits=True, disable_code_protection_because_author_guarantees_safety=True)


ASSERTIONS = (
    _composite('typhon.list_mapped_by_expression_asserts', list_by_expression_body, EXPRESSION,
               'для списка, каждый элемент которого преобразован выражением {expression!r}, верно: {inner}',
               'for the list with every item transformed by the expression {expression!r}: {inner}',
               'список, каждый элемент которого преобразован выражением Typhon, проверяется вложенным деревом'),
    _composite('typhon.list_mapped_by_code_asserts', list_by_code_body, CODE,
               'для списка, каждый элемент которого преобразован кодом {code!r}, верно: {inner}',
               'for the list with every item transformed by the code {code!r}: {inner}',
               'список, каждый элемент которого преобразован кодом Typhon, проверяется вложенным деревом'),
    _composite('typhon.dict_mapped_by_expression_asserts', dict_by_expression_body, EXPRESSION,
               'для словаря, каждая пара которого преобразована выражением {expression!r}, верно: {inner}',
               'for the dict with every pair transformed by the expression {expression!r}: {inner}',
               'словарь, значение каждой пары которого заменено выражением Typhon (переменные key, value), '
               'проверяется вложенным деревом'),
    _composite('typhon.dict_mapped_by_code_asserts', dict_by_code_body, CODE,
               'для словаря, каждая пара которого преобразована кодом {code!r}, верно: {inner}',
               'for the dict with every pair transformed by the code {code!r}: {inner}',
               'словарь, значение каждой пары которого заменено кодом Typhon (переменные key, value), '
               'проверяется вложенным деревом'),
    _composite('typhon.set_mapped_by_expression_asserts', set_by_expression_body, EXPRESSION,
               'для множества, каждый элемент которого преобразован выражением {expression!r}, верно: {inner}',
               'for the set with every item transformed by the expression {expression!r}: {inner}',
               'множество, каждый элемент которого преобразован выражением Typhon, проверяется вложенным деревом'),
    _composite('typhon.set_mapped_by_code_asserts', set_by_code_body, CODE,
               'для множества, каждый элемент которого преобразован кодом {code!r}, верно: {inner}',
               'for the set with every item transformed by the code {code!r}: {inner}',
               'множество, каждый элемент которого преобразован кодом Typhon, проверяется вложенным деревом'),
)
