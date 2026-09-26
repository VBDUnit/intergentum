# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Встроенные `any.*`, `bool.*` (кроме `bool.not` — класс движка), `assertion.*` (каталог 042_builtin §2, §12,
§13). Константы `const.*` и `error.*` — классы движка (`kernel/rules/model.py`)."""
from kernel.rules import kit
from kernel.rules.builtin._base import CS, P, composite, leaf, same
from kernel.rules.model import NOT_PROVIDED


@leaf('any.value_in', (P('values', 'value_list'), CS), 'равно одному из: {values}{_cs}', 'equals one of: {values}{_cs}')
def any_value_in(argument, values, case_sensitive):
    return any(same(argument, value, case_sensitive) for value in values)


@leaf('any.is_provided', (), 'аргумент задан', 'the argument is provided')
def any_is_provided(argument):
    return argument is not NOT_PROVIDED


def _join(parts, glue, empty):
    return glue.join(f'({part})' for part in parts) if parts else empty


_NODES = ('вложенных утверждений', 'nested assertions')


@composite('bool.all', (P('inners', 'assertions'),),
           lambda p: _join(p['inners'], ' и ', 'всегда верно (пустое «все»)'),
           lambda p: _join(p['inners'], ' and ', 'always true (empty «all»)'))
def bool_all(argument, ctx, inners):
    return (yield from kit.quantify(kit.over_nodes(inners, argument), None, kit.EACH, 0, ctx, _NODES))


@composite('bool.none', (P('inners', 'assertions'),),
           lambda p: 'неверно ни одно из: ' + _join(p['inners'], '; ', '—'),
           lambda p: 'none of these holds: ' + _join(p['inners'], '; ', '—'))
def bool_none(argument, ctx, inners):
    return (yield from kit.quantify(kit.over_nodes(inners, argument), None, kit.NONE, 0, ctx, _NODES))


@composite('bool.at_least_n', (P('n', 'int'), P('inners', 'assertions')),
           lambda p: f'верно не менее {p["n"]} из: ' + _join(p['inners'], '; ', '—'),
           lambda p: f'at least {p["n"]} of these hold: ' + _join(p['inners'], '; ', '—'))
def bool_at_least_n(argument, ctx, n, inners):
    return (yield from kit.quantify(kit.over_nodes(inners, argument), None, kit.AT_LEAST, n, ctx, _NODES))


@composite('bool.at_most_n', (P('n', 'int'), P('inners', 'assertions')),
           lambda p: f'верно не более {p["n"]} из: ' + _join(p['inners'], '; ', '—'),
           lambda p: f'at most {p["n"]} of these hold: ' + _join(p['inners'], '; ', '—'))
def bool_at_most_n(argument, ctx, n, inners):
    return (yield from kit.quantify(kit.over_nodes(inners, argument), None, kit.AT_MOST, n, ctx, _NODES))


@leaf('assertion.has_nested', (P('inner_ref', 'assertion_ref'),),
      'утверждение «{inner_ref}» содержит вложенные утверждения', 'assertion «{inner_ref}» has nested assertions')
def assertion_has_nested(argument, inner_ref):
    return inner_ref.has_nested


@leaf('assertion.registered_by', (P('inner_ref', 'assertion_ref'), P('owner', 'str')),
      'утверждение «{inner_ref}» зарегистрировано «{owner}»', 'assertion «{inner_ref}» is registered by «{owner}»')
def assertion_registered_by(argument, inner_ref, owner):
    return inner_ref.owner == owner


SPECS = (any_value_in, any_is_provided, bool_all, bool_none, bool_at_least_n, bool_at_most_n, assertion_has_nested,
         assertion_registered_by)
