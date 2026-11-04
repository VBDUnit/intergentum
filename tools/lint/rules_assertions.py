# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждение без прозы — только по перечню (ТЗ «Порядок 04.11» §7; решение владельца 04.11).

Пустая проза утверждения законна (концепт 042: языки обязательны, текст может быть пустым): пустой узел выпадает из
склейки составного, у дерева с пустой прозой модуль ролей не печатает хвост «Ограничение:». Но молчать может только
то, что ничего не ограничивает: у настоящего ограничения проза нужна в причине отказа. Поэтому кому можно молчать —
перечень документа двойного назначения `docs_ru/dev/silent_assertions.md` (арх 000): линтер читает его машинный раздел.

- `silent_assertion_listed` (по репозиторию): в коде ядра и модулей пустая проза, заданная строковыми литералами при
  регистрации утверждения, — у утверждения не из перечня — отказ. Формы: вызов `proses(…)` / `prose(…)`, все
  позиционные аргументы которого — пустые строки (имя утверждения — литерал `name=` или первый строковый литерал
  объемлющего вызова); декоратор `leaf(имя, схема, ru, en)` / `composite(…)` с пустыми `ru` и `en`. Пустая проза,
  вычисленная не литералом, линтеру не видна — её сторожит ревью. Битый перечень — отказ с адресом строки.
"""
import ast
import os

from tools.lint.core import AREA_KERNEL, AREA_MODULES, Rule, Violation

SRC = ('ТЗ «Порядок 04.11» §7, решение владельца 04.11: утверждение без прозы — только по перечню '
       'docs_ru/dev/silent_assertions.md (документ двойного назначения, арх 000)')
#: Документ перечня от корня репозитория.
LIST = 'docs_ru/dev/silent_assertions.md'
HEADING = '## Перечень'
#: Фабрики прозы из шаблонов (`kernel/rules/builtin/_base.py` и копии у модулей) и декораторы встроенных.
PROSE_FACTORIES = ('proses', 'prose')
DECORATORS = ('leaf', 'composite')
AREAS = (AREA_KERNEL, AREA_MODULES)


class ListError(Exception):
    """Перечень не найден или не разбирается: `(строка, причина)`."""

    def __init__(self, line, reason):
        super().__init__(reason)
        self.line = line
        self.reason = reason


def read_list(root):
    """Машинный раздел перечня → множество имён; сбой — `ListError`."""
    path = os.path.join(root, LIST)
    try:
        with open(path, encoding='utf-8') as stream:
            lines = stream.read().splitlines()
    except FileNotFoundError:
        raise ListError(1, f'перечень {LIST} не найден') from None
    return parse_list(lines)


def parse_list(lines):
    headings = [index for index, line in enumerate(lines) if line.strip() == HEADING]
    if len(headings) != 1:
        raise ListError(1, f'заголовок «{HEADING}» должен быть ровно один, найдено {len(headings)}')
    names = set()
    for index in range(headings[0] + 1, len(lines)):
        line = lines[index]
        if line.startswith('#'):
            break
        if not line.strip():
            continue
        name, reason = _item(line)
        if name is None:
            raise ListError(index + 1, f'строка перечня — «- `имя` — почему (чьё решение, дата)», получено «{line}»')
        if name in names:
            raise ListError(index + 1, f'утверждение «{name}» в перечне дважды')
        names.add(name)
    return names


def _item(line):
    if not line.startswith('- `'):
        return None, None
    end = line.find('`', 3)
    name = line[3:end] if end > 3 else ''
    rest = line[end + 1:] if end > 3 else ''
    if not name or ' ' in name or not rest.startswith(' — ') or not rest[3:].strip():
        return None, None
    return name, rest[3:].strip()


def _call_name(node):
    function = node.func
    if isinstance(function, ast.Name):
        return function.id
    if isinstance(function, ast.Attribute):
        return function.attr
    return None


def _empty_literal(node):
    return isinstance(node, ast.Constant) and node.value == ''


def _string(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _silent_factory(node):
    return (isinstance(node, ast.Call) and _call_name(node) in PROSE_FACTORIES and node.args
            and all(_empty_literal(argument) for argument in node.args) and not node.keywords)


def _owner_name(call):
    """Имя утверждения в объемлющем вызове: литерал `name=` либо первый строковый литерал среди позиционных."""
    for keyword in call.keywords:
        if keyword.arg == 'name' and _string(keyword.value):
            return _string(keyword.value)
    for argument in call.args:
        if _string(argument):
            return _string(argument)
    return None


def silent_in(tree):
    """Пустая проза литералами в дереве файла → `[(строка, имя или None)]`."""
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _call_name(node)
        if name in DECORATORS and len(node.args) >= 4 and _empty_literal(node.args[2]) \
                and _empty_literal(node.args[3]):
            found.append((node.lineno, _string(node.args[0])))
            continue
        inner = [value for value in list(node.args) + [keyword.value for keyword in node.keywords]
                 if _silent_factory(value)]
        found.extend((value.lineno, _owner_name(node)) for value in inner)
    return found


def check_silent(root, units):
    try:
        listed = read_list(root)
    except ListError as error:
        return [Violation(LIST, error.line, 0, RULE_SILENT, error.reason)]
    out = []
    for unit in units:
        if unit.area not in AREAS:
            continue
        for line, name in silent_in(unit.tree):
            if name is None:
                out.append(Violation(unit.rel, line, 0, RULE_SILENT,
                                     'пустая проза, а имени утверждения рядом нет (литерал name= или первый аргумент)'))
            elif name not in listed:
                out.append(Violation(unit.rel, line, 0, RULE_SILENT,
                                     f'утверждение «{name}» без прозы, а в перечне {LIST} его нет'))
    return out


RULE_SILENT = Rule('silent_assertion_listed', SRC, AREAS,
                   'утверждение без прозы — только из перечня документа двойного назначения', lambda unit: [])

RULES = []
REPO_RULES = [(RULE_SILENT, check_silent)]
