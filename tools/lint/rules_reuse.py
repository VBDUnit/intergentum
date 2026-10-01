# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Линтер «готовый механизм берётся, а не пишется заново» (ревизия заходов 1.1–1.10, этап 11; плашка п.18).

Четыре правила против повторения находок ревью `docs_ru/dev/TZ/code_reviews/phase1_01_10_review.md`:
приватные поля коллекций слоя снаружи слоя (F-02); константный `sanity` (F-05); вывод идентичности мимо
`kernel/action_context.py` (F-07); приватное чужой подсистемы ядра через её поле (F-16, F-21).

Детекторы — упрощённые, по синтаксическому дереву, как велит ТЗ ревизии; что они не ловят — ловят contract-тесты
(`test_feed_api`, `test_activities_public_contract`). Исключения — только областью или файлом, названным
вердиктом: до вердикта архитектора по F-02 и F-21 два файла стоят в таблице `PENDING_VERDICTS` с адресом вопроса
в ревью; как только вердикт исполнен, строка снимается, и правило действует без скидок.
"""
import ast

from tools.lint.core import AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_MODULES, AREA_SYNC, Rule, Violation, dotted

SRC_006_5 = 'architecture_006_sync_primitives §5 (составные операции — методами коллекции, никогда замком снаружи)'
SRC_006_2 = 'architecture_006_sync_primitives §2 (вердикт v26.53-gd: always_wait не существует; sanity — минимум)'
SRC_040_2_1 = 'architecture_040_kernel §2.1 (идентичность — из ActionContext, одно место) + architecture_060 «Имя модуля»'
SRC_040_1_1 = 'architecture_040_kernel §1.1, §3.0 (подсистемы — через публичные операции); навык kernel §9'

#: Файлы, где правило временно молчит: вопрос архитектору поставлен ревью, код помечен `CANON-QUESTION`;
#: строка снимается вместе с исполнением вердикта (отчёт ревизии, раздел «Вопросы архитектору»).
PENDING_VERDICTS = {
    'sync_private_access': {'kernel/entities/meta.py': 'ревью 1.1–1.10 §5 п.1 (F-02: Meta над ConcurrentDict)'},
    'constant_sanity': {'sync/shared_memory.py': 'ревизия 1.1–1.10, новая находка: sanity файлового мьютекса '
                                                 'разделяемого RW-замка — константа'},
    'foreign_private_access': {'kernel/tools/manager.py': 'ревью 1.1–1.10 §7.4 п.7 (F-21: контракт комнат)'},
}

#: Приватные поля коллекций и замков слоя `sync/` — контракт слоя с самим собой.
LAYER_PRIVATE = frozenset(('_items', '_lock', '_held', '_read', '_write', '_condition'))
#: Методы слоя, чей первый позиционный аргумент — `sanity` (навык sync-primitives §3).
SANITY_METHODS = frozenset(('acquire', 'acquire_read', 'acquire_write', 'held', 'read_held', 'write_held', 'wait',
                            'dequeue', 'join', 'result', 'result_async', 'reading', 'writing'))
#: Файлы, которым принадлежит вывод идентичности и источника оповещения.
IDENTITY_OWNERS = ('kernel/action_context.py', 'kernel/notifications.py')


def _pending(rule_id, unit):
    return unit.rel in PENDING_VERDICTS.get(rule_id, ())


def _is_self(node):
    return isinstance(node, ast.Name) and node.id in ('self', 'cls')


def _check_sync_private_access(unit):
    if _pending('sync_private_access', unit):
        return []
    out = []
    for node in ast.walk(unit.tree):
        if isinstance(node, ast.Attribute) and node.attr in LAYER_PRIVATE and not _is_self(node.value):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_SYNC_PRIVATE, ast.unparse(node)))
    return out


def _trivially_true(func):
    body = [stmt for stmt in func.body
            if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str))]
    return (len(body) == 1 and isinstance(body[0], ast.Return) and isinstance(body[0].value, ast.Constant)
            and body[0].value.value is True)


def _constant_predicate(node, trivial_names):
    if isinstance(node, ast.Lambda):
        return isinstance(node.body, ast.Constant) and node.body.value is True
    return isinstance(node, ast.Name) and node.id in trivial_names


def _check_constant_sanity(unit):
    if _pending('constant_sanity', unit):
        return []
    trivial = {func.name for func in ast.walk(unit.tree)
               if isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)) and _trivially_true(func)}
    out = []
    for node in ast.walk(unit.tree):
        if not isinstance(node, ast.Call):
            continue
        candidates = [keyword.value for keyword in node.keywords if keyword.arg == 'sanity']
        if isinstance(node.func, ast.Attribute) and node.func.attr in SANITY_METHODS and node.args:
            candidates.append(node.args[0])
        for candidate in candidates:
            if _constant_predicate(candidate, trivial):
                out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_CONSTANT_SANITY,
                                     ast.unparse(candidate)))
                break
    return out


def _check_identity_outside_action_context(unit):
    if unit.rel in IDENTITY_OWNERS:
        return []
    out = []
    for node in ast.walk(unit.tree):
        if not (isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or)):
            continue
        first = node.values[0]
        derived = isinstance(first, ast.Call) and (dotted(first.func) or '').endswith('current_module')
        literal = any(isinstance(value, ast.Constant) and value.value == 'kernel' for value in node.values[1:])
        if derived or literal:
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_IDENTITY, ast.unparse(node)))
    return out


def _subsystem_fields(tree):
    """Поля `self._x`, в которые файл кладёт подсистему ядра: `self._x = self._kernel.<имя>` / `= kernel.<имя>`."""
    fields = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
            if (isinstance(target, ast.Attribute) and _is_self(target.value) and target.attr.startswith('_')
                    and isinstance(value, ast.Attribute) and not value.attr.startswith('_')
                    and (dotted(value.value) in ('self._kernel', 'kernel'))):
                fields.add(target.attr)
    return fields


def _private_attr(name):
    return name.startswith('_') and not name.startswith('__')


def _check_foreign_private_access(unit):
    if _pending('foreign_private_access', unit):
        return []
    fields = _subsystem_fields(unit.tree)
    if not fields:
        return []
    out = []
    for func in ast.walk(unit.tree):
        if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        aliases = set()
        for node in ast.walk(func):
            if (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                    and isinstance(node.value, ast.Attribute) and _is_self(node.value.value)
                    and node.value.attr in fields):
                aliases.add(node.targets[0].id)
        for node in ast.walk(func):
            if not (isinstance(node, ast.Attribute) and _private_attr(node.attr)):
                continue
            owner = node.value
            foreign = ((isinstance(owner, ast.Attribute) and _is_self(owner.value) and owner.attr in fields)
                       or (isinstance(owner, ast.Name) and owner.id in aliases))
            if foreign:
                out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_FOREIGN_PRIVATE, ast.unparse(node)))
    return out


RULE_SYNC_PRIVATE = Rule(
    'sync_private_access', SRC_006_5, (AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_MODULES),
    'приватное поле коллекции или замка слоя снаружи слоя: нет нужного метода — расширение слоя с contract-тестом, '
    'не обход',
    _check_sync_private_access)
RULE_CONSTANT_SANITY = Rule(
    'constant_sanity', SRC_006_2, (AREA_SYNC, AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_MODULES),
    'константный sanity (lambda: True или функция «return True»): это always_wait под другим именем; минимум — '
    'holders_alive_sanity(замок) или предикат владельца',
    _check_constant_sanity)
RULE_IDENTITY = Rule(
    'identity_outside_action_context', SRC_040_2_1, (AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_MODULES),
    'вывод идентичности вызывающего мимо kernel/action_context.py (current_module() or …, литерал «kernel»): '
    'владение — только current_identity() и KERNEL_IDENTITY',
    _check_identity_outside_action_context)
RULE_FOREIGN_PRIVATE = Rule(
    'foreign_private_access', SRC_040_1_1, (AREA_KERNEL, AREA_KERNEL_ACT_BODIES),
    'приватное другой подсистемы ядра через её поле: подсистемы говорят публичными kernel_*-функциями с классом '
    'атомарности в имени; нет нужной — она добавляется владельцу',
    _check_foreign_private_access)

RULES = [RULE_SYNC_PRIVATE, RULE_CONSTANT_SANITY, RULE_IDENTITY, RULE_FOREIGN_PRIVATE]
