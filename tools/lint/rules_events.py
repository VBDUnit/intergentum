# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Линтер имён событий по скоупу (навык `linters` §5.4).

Имя события несёт скоуп эмита так же, как имя функции ядра несёт её класс. Менеджер событий сверяет
постфикс с флагом `in_atomic_operation` в рантайме; линтер ловит то же расхождение по тексту — раньше,
до исполнения. Проверяются только литералы: имя, собранное из переменной, по тексту не читается.
"""
import ast

from tools.lint.core import (
    AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_MODULES,
    Rule, Violation, dotted, module_functions, own_nodes, postfix_of,
)

#: Функции ядра, первый аргумент которых — имя события.
EVENT_FUNCS = ('kernel_emit', 'kernel_register_event_kind', 'kernel_subscribe', 'kernel_unsubscribe')
#: Постфиксы имён событий, которые эмитятся ПОД замком ядра.
LOCKED_EVENT_POSTFIXES = ('_atomic', '_long_atomic')
#: Постфиксы имён событий, которые эмитятся ВНЕ замка.
FREE_EVENT_POSTFIXES = ('_non_atomic', '_async')

SRC_050 = 'architecture_050_events §2 (вердикт v26.53-lm: правило имён и скоупа) + events_catalog_scopes'


def _event_calls(node):
    """Вызовы событийных функций ядра внутри узла: пары (узел вызова, литерал имени события)."""
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        name = (dotted(child.func) or '').split('.')[-1]
        if not any(name.startswith(prefix) for prefix in EVENT_FUNCS):
            continue
        if not child.args:
            continue
        first = child.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            yield child, first.value


def _check_event_postfix(unit):
    out = []
    for call, event in _event_calls(unit.tree):
        if postfix_of(event) is None:
            out.append(Violation(unit.rel, call.lineno, call.col_offset, RULE_EVENT_POSTFIX, event))
    return out


def _check_event_scope(unit):
    out = []
    for func in module_functions(unit):
        postfix = postfix_of(func.name)
        if postfix is None:
            continue
        locked = postfix in LOCKED_EVENT_POSTFIXES
        allowed = LOCKED_EVENT_POSTFIXES if locked else FREE_EVENT_POSTFIXES
        for node in own_nodes(func):
            for call, event in _event_calls(node):
                event_postfix = postfix_of(event)
                if event_postfix is None or event_postfix in allowed:
                    continue
                where = 'под замком' if locked else 'вне замка'
                out.append(Violation(unit.rel, call.lineno, call.col_offset, RULE_EVENT_SCOPE,
                                     f'{func.name} ({where}) эмитит {event}'))
    return out


RULE_EVENT_POSTFIX = Rule(
    'event_name_postfix', SRC_050, (AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_MODULES),
    'имя события без постфикса скоупа: по постфиксу менеджер сверяет эмит с флагом in_atomic_operation',
    _check_event_postfix)
RULE_EVENT_SCOPE = Rule(
    'event_scope_match', SRC_050, (AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_MODULES),
    'скоуп события не совпадает с классом функции: под замком эмитятся только _atomic/_long_atomic, '
    'вне замка — только _non_atomic/_async',
    _check_event_scope)

RULES = [RULE_EVENT_POSTFIX, RULE_EVENT_SCOPE]
