# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения над именем роли (ТЗ 2.5 §2.4; решения архитектора 22.10): `roles.depth_in_range(min, max)` и
`roles.descendant_of(ancestor, min_levels, max_levels)` — ограничения аргумента `role` в правах на тулы создания
агентов. Синхронные (`sync_allowed=True`): разбор короткой строки по сегментам. Не имя роли (абсолютный путь, мусор) —
провал с причиной, не исключение: такие ограничения отсекают и создание роли «по пути»."""
from kernel.rules import AssertionParameter
from modules.roles import names

SCHEMA_DEPTH = (AssertionParameter('min', 'int'), AssertionParameter('max', 'int'))
SCHEMA_DESCENDANT = (AssertionParameter('ancestor', 'str'), AssertionParameter('min_levels', 'int'),
                     AssertionParameter('max_levels', 'int'))


def _not_a_name(argument, ctx):
    return ctx.text(f'«{argument}» — не имя роли', f'«{argument}» is not a role name')


def depth_in_range(argument, min, max, ctx):
    if not names.is_valid(argument):
        return _not_a_name(argument, ctx)
    level = names.depth(argument)
    if min <= level <= max:
        return True
    return ctx.text(f'уровень роли «{argument}» — {level}, а нужен от {min} до {max}',
                    f'the level of the role «{argument}» is {level}, while {min} to {max} is required')


def descendant_of(argument, ancestor, min_levels, max_levels, ctx):
    if not names.is_valid(argument):
        return _not_a_name(argument, ctx)
    if names.is_descendant(argument, ancestor, min_levels, max_levels):
        return True
    return ctx.text(f'роль «{argument}» — не потомок «{ancestor}» на {min_levels}–{max_levels} уровней ниже',
                    f'the role «{argument}» is not a descendant of «{ancestor}» {min_levels} to {max_levels} levels '
                    f'below')


def _prose_depth(language):
    def prose(params):
        low, high = params.get('min'), params.get('max')
        if language == 'ru':
            return f'имя роли уровня от {low} до {high} (уровень — число точек в имени)'
        return f'a role name of level {low} to {high} (the level is the number of dots in the name)'
    return prose


def _prose_descendant(language):
    def prose(params):
        ancestor, low, high = params.get('ancestor'), params.get('min_levels'), params.get('max_levels')
        if language == 'ru':
            return f'имя роли, продолжающее «{ancestor}» на {low}–{high} сегментов («{ancestor}.<имя>»)'
        return f'a role name continuing «{ancestor}» by {low} to {high} segments («{ancestor}.<name>»)'
    return prose


ASSERTIONS = (
    ('roles.depth_in_range', depth_in_range, SCHEMA_DEPTH,
     'Имя роли по конвенции, и его уровень вложенности (число точек) — в диапазоне min..max.',
     {'ru': _prose_depth('ru'), 'en': _prose_depth('en')}),
    ('roles.descendant_of', descendant_of, SCHEMA_DESCENDANT,
     'Имя роли по конвенции — потомок ancestor на min_levels..max_levels уровней ниже него (0 — сама роль).',
     {'ru': _prose_descendant('ru'), 'en': _prose_descendant('en')}),
)
