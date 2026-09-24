# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Линтер имён событий по скоупу (навык `linters` §5.4).

Имя события несёт скоуп эмита так же, как имя функции ядра несёт её класс. Менеджер событий сверяет
постфикс типа с классом функции эмита в рантайме; линтер ловит то же расхождение по тексту — раньше,
до исполнения. Проверяются только литералы: имя, собранное из переменной, по тексту не читается.
"""
import ast
import difflib
import os
import tomllib

from tools.lint.core import (
    ROOT,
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

#: Машинный глоссарий: его пишет `tools/registries/glossary.py` вместе с `GLOSSARY.md`. Линтер читает
#: именно `.toml`, а не документы: правила в рантайме канон не читают (`linters` §6), а реестр — это
#: уже извлечённые имена, собранные оркестратором перед прогоном.
GLOSSARY_TOML = os.path.join(ROOT, 'docs_ru', 'dev', 'registries', 'glossary.toml')
#: Виды реестра, из которых складывается множество существующих имён событий.
EVENT_KINDS = ('event_semantic', 'event_derived', 'event_module')
#: Сколько похожих имён показывать в подсказке: одно — чтобы это была подсказка, а не список вариантов.
SUGGEST_COUNT = 1

_GLOSSARY = None


def _glossary():
    """Прочитать машинный глоссарий один раз на прогон; нет файла — громкая ошибка, не тихий пропуск."""
    global _GLOSSARY
    if _GLOSSARY is None:
        if not os.path.exists(GLOSSARY_TOML):
            raise FileNotFoundError(
                f'нет машинного глоссария {GLOSSARY_TOML}: правила имён событий сверять не с чем; '
                f'сначала `python tools/update_registries.py`')
        with open(GLOSSARY_TOML, 'rb') as f:
            _GLOSSARY = tomllib.load(f)
    return _GLOSSARY


def _known_events():
    data = _glossary()
    names = set()
    for kind in EVENT_KINDS:
        names.update(data.get(kind, ()))
    return names


def _known_kernel_functions():
    return set(_glossary().get('kernel_function', ()))


def _check_event_exists(unit):
    known = _known_events()
    out = []
    for call, event in _event_calls(unit.tree):
        if event in known:
            continue
        near = difflib.get_close_matches(event, sorted(known), n=SUGGEST_COUNT)
        hint = f'{event}; ближайшее в реестре: {near[0]}' if near else f'{event}; похожих имён в реестре нет'
        out.append(Violation(unit.rel, call.lineno, call.col_offset, RULE_EVENT_EXISTS, hint))
    return out


def _check_event_derived(unit):
    functions = _known_kernel_functions()
    out = []
    for call, event in _event_calls(unit.tree):
        for prefix in ('before_', 'after_'):
            if not event.startswith(prefix + 'kernel_'):
                continue
            operation = event[len(prefix):]
            if operation not in functions:
                out.append(Violation(unit.rel, call.lineno, call.col_offset, RULE_EVENT_DERIVED,
                                     f'{event}: операции {operation} в реестре нет'))
    return out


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


def _emit_class(call):
    """Класс функции эмита по её имени: `True` — под замком (`kernel_emit*_atomic`), `False` — вне, `None` — не эмит."""
    name = (dotted(call.func) or '').split('.')[-1]
    if not name.startswith('kernel_emit'):
        return None
    postfix = postfix_of(name)
    if postfix is None:
        return None
    return postfix in LOCKED_EVENT_POSTFIXES


def _check_event_scope(unit):
    """Постфикс события совпадает с классом эмита: `kernel_emit_atomic` — только `_atomic`/`_long_atomic`,
    `kernel_emit_non_atomic` — только `_non_atomic`/`_async` (арх 050 §1, вердикт «две отдельные функции»)."""
    out = []
    for call, event in _event_calls(unit.tree):
        locked = _emit_class(call)
        if locked is None:
            continue
        event_postfix = postfix_of(event)
        if event_postfix is None:
            continue
        allowed = LOCKED_EVENT_POSTFIXES if locked else FREE_EVENT_POSTFIXES
        if event_postfix in allowed:
            continue
        emit = (dotted(call.func) or '').split('.')[-1]
        out.append(Violation(unit.rel, call.lineno, call.col_offset, RULE_EVENT_SCOPE, f'{emit} эмитит {event}'))
    return out


RULE_EVENT_POSTFIX = Rule(
    'event_name_postfix', SRC_050, (AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_MODULES),
    'имя события без постфикса скоупа: по постфиксу выбирается эмит (kernel_emit_atomic / kernel_emit_non_atomic)',
    _check_event_postfix)
RULE_EVENT_SCOPE = Rule(
    'event_scope_match', SRC_050, (AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_MODULES),
    'постфикс события не совпадает с классом эмита: kernel_emit_atomic принимает только _atomic/_long_atomic, '
    'kernel_emit_non_atomic — только _non_atomic/_async',
    _check_event_scope)

RULE_EVENT_EXISTS = Rule(
    'event_exists_in_registry', SRC_050, (AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_MODULES),
    'событие, которого нет в реестре имён: подписка или эмит по выдуманному имени не сработает никогда '
    'и молча — имя берётся из глоссария, а не из памяти',
    _check_event_exists)
RULE_EVENT_DERIVED = Rule(
    'event_derived_from_operation', SRC_050, (AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_MODULES),
    'производное событие от несуществующей операции ядра: пара before_/after_ выводится из имени '
    'мутирующей операции, а не сочиняется',
    _check_event_derived)

RULES = [RULE_EVENT_POSTFIX, RULE_EVENT_SCOPE, RULE_EVENT_EXISTS, RULE_EVENT_DERIVED]
