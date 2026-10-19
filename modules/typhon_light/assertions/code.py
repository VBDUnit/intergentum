# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения группы «выражения и код» (арх §11.2) — четыре, имена `typhon.expression_*` / `typhon.code_*`.

Значение аргумента — коду в переменной `value`, глобальные переменные ядра — в `global_vars` копиями. Истина — только
значение `True` (как у любого утверждения: успех — `is True`); иное — провал с этим значением в причине. Генераторных
выражений в языке нет — работает форма со списковым включением в скобках (арх §11.3): `all([x > 3 for x in value])`."""
import functools

from kernel.rules import AssertionParameter
from kernel.rules import kit
from modules.typhon_light import run
from modules.typhon_light.assertions.common import (GLOBAL_VARS, global_vars, never, not_ready, prose, short,
                                                    unreachable, value_of)

EXPRESSION = AssertionParameter('expression', 'str')
CODE = AssertionParameter('code', 'str')
INNER = AssertionParameter('inner', 'assertion')
#: Подсказка о форме коллекций — в прозе и описании (арх §11.3: разницу питонист не видит, язык её различает).
COMPREHENSION_NOTE = {'ru': ' (коллекции — списковым включением в скобках: all([x > 3 for x in value]))',
                      'en': ' (collections — a list comprehension in brackets: all([x > 3 for x in value]))'}


def _job(source, argument):
    return run.code_job(source, {'value': argument, GLOBAL_VARS: global_vars()})


async def _is_true(name, source, argument, ctx):
    result = await value_of(name, _job(source, argument), source)
    if result is True:
        return True
    return kit.fail(ctx, f'получено {short(result)} вместо истины', f'got {short(result)} instead of true')


async def expression_is_true_async(argument, expression, ctx=None):
    return await _is_true('typhon.expression_is_true', expression, argument, ctx)


async def code_is_true_async(argument, code, ctx=None):
    return await _is_true('typhon.code_is_true', code, argument, ctx)


def _transformed(name, source, argument, inner, ctx):
    fetch = functools.partial(value_of, name, _job(source, argument), source)
    transformed = yield kit.fetch(not_ready, fetch, 'преобразованное значение')
    return (yield from kit.transform(transformed, inner, ctx, ('преобразованного значения', 'the transformed value')))


def expression_transformed_body(argument, expression, inner, ctx):
    return (yield from _transformed('typhon.expression_transformed_asserts', expression, argument, inner, ctx))


def code_transformed_body(argument, code, inner, ctx):
    return (yield from _transformed('typhon.code_transformed_asserts', code, argument, inner, ctx))


def _leaf(name, body_async, schema, ru, en, description):
    return dict(name=name, body=unreachable, schema=schema, sync_allowed=False, description=description,
                prose=prose(ru + COMPREHENSION_NOTE['ru'], en + COMPREHENSION_NOTE['en']), can_run_sync=never,
                body_async=body_async, disable_code_protection_because_author_guarantees_safety=True)


def _composite(name, body, schema, ru, en, description):
    return dict(name=name, body=body, schema=schema, sync_allowed=False, description=description, prose=prose(ru, en),
                awaits=True, disable_code_protection_because_author_guarantees_safety=True)


ASSERTIONS = (
    _leaf('typhon.expression_is_true', expression_is_true_async, (EXPRESSION,),
          'выражение {expression!r} со значением аргумента в переменной value дало истину',
          'the expression {expression!r} with the argument value in the variable value gives true',
          'выражение Typhon над значением (переменная value, глобальные — global_vars) даёт True'),
    _leaf('typhon.code_is_true', code_is_true_async, (CODE,),
          'код {code!r} со значением аргумента в переменной value дал истину',
          'the code {code!r} with the argument value in the variable value gives true',
          'код Typhon над значением даёт True: последнее выражение либо exit(значение)'),
    _composite('typhon.expression_transformed_asserts', expression_transformed_body, (EXPRESSION, INNER),
               'для значения, преобразованного выражением {expression!r}, верно: {inner}',
               'for the value transformed by the expression {expression!r}: {inner}',
               'значение, преобразованное выражением Typhon, проверяется вложенным деревом'),
    _composite('typhon.code_transformed_asserts', code_transformed_body, (CODE, INNER),
               'для значения, преобразованного кодом {code!r}, верно: {inner}',
               'for the value transformed by the code {code!r}: {inner}',
               'значение, преобразованное кодом Typhon, проверяется вложенным деревом'),
)
