# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Линтер дверей контекста модуля (вердикт архитектора к отчёту 1.13, вопрос 1; арх 040 §1.2–1.3).

Контекст модуля — отдельный узел с собственным семейством декораторов (`kernel/modules/doors.py`): метод
`kernel_*` контекста — дверь к операции ядра, и класс двери (постфикс имени) обязан совпасть с классом всего, что за
дверью зовётся. Правило держит это статически, третий рубеж — декоратор при вызове (`check_target`), второй —
проверка класса при импорте (`check_context_doors`).

Класс-контекст узнаётся по дверям: класс ядра, хотя бы один метод которого несёт декоратор `*_door`, или класс
файла из `CONTEXT_FILES`. В таком классе каждый `kernel_*`-метод: (1) носит ровно одну дверь, и она — по постфиксу;
(2) `async def` тогда и только тогда, когда дверь `_async`; (3) `await`/`async for`/`async with` — только за
`_async`-дверью; (4) всякий вызов `kernel_*` в теле — того же класса, что дверь (`_atomic` зовёт только `_atomic`
и так далее); (5) `_invoke_async` — только за `_async`-дверью, `_invoke` — только за остальными.
"""
import ast

from kernel.lib.names import KERNEL_PREFIX
from tools.lint.core import AREA_KERNEL, Rule, Violation, call_name, decorator_names, own_nodes, postfix_of

SRC = 'architecture_040_kernel §1.2 (двери контекста модуля; вердикт 1.13 в.1)'
#: Файлы, все классы которых — контексты (двери обязательны даже у класса без единого декоратора).
CONTEXT_FILES = ('kernel/modules/context.py',)
#: Постфикс имени → имя двери.
DOOR_BY_POSTFIX = {'_atomic': 'atomic_door', '_long_atomic': 'long_atomic_door', '_non_atomic': 'non_atomic_door',
                   '_async': 'async_door'}
DOOR_NAMES = frozenset(DOOR_BY_POSTFIX.values())
INVOKE_SYNC = '_invoke'
INVOKE_ASYNC = '_invoke_async'


def _is_context_class(unit, cls):
    if unit.rel in CONTEXT_FILES:
        return True
    for member in cls.body:
        if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)) and DOOR_NAMES & set(decorator_names(member)):
            return True
    return False


def _context_methods(unit):
    for node in unit.tree.body:
        if isinstance(node, ast.ClassDef) and _is_context_class(unit, node):
            for member in node.body:
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)) and member.name.startswith(KERNEL_PREFIX):
                    yield node, member


def _check(unit):
    out = []

    def bad(node, text):
        out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_CONTEXT_DOOR, text))

    for cls, method in _context_methods(unit):
        label = f'{cls.name}.{method.name}'
        postfix = postfix_of(method.name)
        doors = [name for name in decorator_names(method) if name in DOOR_NAMES]
        wanted = DOOR_BY_POSTFIX.get(postfix)
        if wanted is None:
            bad(method, f'{label}: метод контекста без классового постфикса')
            continue
        if doors != [wanted]:
            bad(method, f'{label}: нужна ровно одна дверь @{wanted}, есть {doors or "ни одной"}')
        is_async = isinstance(method, ast.AsyncFunctionDef)
        if is_async != (postfix == '_async'):
            bad(method, f'{label}: {"async def" if is_async else "def"} у двери {wanted}')
        for node in own_nodes(method):
            if isinstance(node, (ast.Await, ast.AsyncFor, ast.AsyncWith)) and postfix != '_async':
                bad(node, f'{label}: ожидание за дверью {wanted}')
            if isinstance(node, (ast.Attribute, ast.Name)):
                # Имя функции ядра в теле — и как вызов, и как цель `_invoke(...)`: класс читается из имени.
                name = node.attr if isinstance(node, ast.Attribute) else node.id
                if name.startswith(KERNEL_PREFIX) and postfix_of(name) != postfix:
                    bad(node, f'{label}: за дверью {wanted} зовётся «{name}» класса {postfix_of(name)}')
                continue
            if not isinstance(node, ast.Call):
                continue
            name = call_name(node)
            if name is None:
                continue
            if name == INVOKE_ASYNC and postfix != '_async':
                bad(node, f'{label}: {INVOKE_ASYNC} за дверью {wanted}')
            if name == INVOKE_SYNC and postfix == '_async':
                bad(node, f'{label}: {INVOKE_SYNC} за дверью {wanted} (нужен {INVOKE_ASYNC})')
    return out


RULE_CONTEXT_DOOR = Rule(
    'context_door_match', SRC, (AREA_KERNEL,),
    'дверь контекста модуля не по классу: метод kernel_* контекста несёт дверь своего постфикса и зовёт только функции ядра того же класса',
    _check)

RULES = [RULE_CONTEXT_DOOR]
