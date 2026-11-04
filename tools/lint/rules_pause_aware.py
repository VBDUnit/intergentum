# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Флаг тула `pause_aware` — только по перечню архитектора (арх 044 §7г; решение владельца 30.10).

Перечень живёт в документе двойного назначения `APPENDIX_pause_aware_tools.md` (арх 000): линтер читает его машинный
раздел «Перечень» и сверяет с кодом в обе стороны. Строку в перечень вносит только архитектор — заход исполнителя
канон не правит (сторож канона), поэтому флаг без печати не пройдёт.

- `pause_aware_listed` (по файлу): флаг допустим ровно в двух статических формах — именованный аргумент вызова
  `….kernel_register_tool_atomic(...)` или ключ литерала словаря-дескриптора (`dict(...)` / `{...}`); значение —
  литерал `True`/`False`, имя тула рядом — литерал строки или константа уровня модуля того же файла. Любое другое
  появление слова `pause_aware` — отказ: флаг нельзя протащить мимо статики. `True` у тула не из перечня этого модуля —
  отказ.
- `pause_aware_list_current` (по репозиторию): у каждой строки перечня в коде модуля есть регистрация с флагом —
  перечень обязан быть правдой в обе стороны.

Сбой разбора перечня — отказ с адресом документа, а не «ничего не нашёл»: иначе порча формата тихо пропустила бы всё.
"""
import ast
import os

from tools.lint.core import AREA_MODULES, Rule, Violation

#: Флаг — свойство регистрации тула, а тулы регистрирует модуль; либы модулей тулов не регистрируют (таблица
#: `rules_libs.MODULE_ONLY`).
MODULE_AREAS = (AREA_MODULES,)

SRC = ('арх 044 §7г и APPENDIX_pause_aware_tools.md (документ двойного назначения, арх 000): флаг — только по перечню '
       'архитектора, регистрация — статическая (навык tools)')
#: Документ перечня от корня репозитория.
APPENDIX = 'docs_ru/canon/architecture/kernel/APPENDIX_pause_aware_tools.md'
FLAG = 'pause_aware'
REGISTER = 'kernel_register_tool_atomic'
HEADING = '## Перечень'
COLUMNS = ('Модуль', 'Тул', 'Основание')


class ListError(Exception):
    """Перечень не найден или не разбирается: текст причины с адресом строки."""


def read_list(root):
    """Разобрать машинный раздел перечня → множество `(модуль, тул)`; сбой — `ListError`."""
    path = os.path.join(root, APPENDIX)
    try:
        with open(path, encoding='utf-8') as stream:
            lines = stream.read().splitlines()
    except FileNotFoundError:
        raise ListError(f'перечень {APPENDIX} не найден') from None
    return parse_list(lines)


def parse_list(lines):
    headings = [index for index, line in enumerate(lines) if line.strip() == HEADING]
    if len(headings) != 1:
        raise ListError(f'{APPENDIX}: заголовок «{HEADING}» должен быть ровно один, найдено {len(headings)}')
    index = headings[0] + 1
    while index < len(lines) and not lines[index].strip().startswith('|'):
        if lines[index].startswith('#'):
            raise ListError(f'{APPENDIX}:{index + 1}: после «{HEADING}» нет таблицы')
        index += 1
    rows = []
    while index < len(lines) and lines[index].strip().startswith('|'):
        rows.append((index + 1, [cell.strip() for cell in lines[index].strip().strip('|').split('|')]))
        index += 1
    if len(rows) < 2 or tuple(rows[0][1]) != COLUMNS:
        raise ListError(f'{APPENDIX}: шапка таблицы — ровно «{" | ".join(COLUMNS)}»')
    if not all(set(cell) <= set('-: ') for cell in rows[1][1]) or len(rows[1][1]) != len(COLUMNS):
        raise ListError(f'{APPENDIX}:{rows[1][0]}: вторая строка таблицы — разделитель шапки')
    listed = set()
    for number, cells in rows[2:]:
        if len(cells) != len(COLUMNS):
            raise ListError(f'{APPENDIX}:{number}: в строке {len(cells)} ячеек, нужно {len(COLUMNS)}')
        module, tool, reason = cells
        names = []
        for cell, what in ((module, 'модуль'), (tool, 'тул')):
            if len(cell) < 3 or cell[0] != '`' or cell[-1] != '`' or '`' in cell[1:-1] or not cell[1:-1].strip():
                raise ListError(f'{APPENDIX}:{number}: {what} — одно имя в обратных кавычках, получено «{cell}»')
            names.append(cell[1:-1].strip())
        if not reason:
            raise ListError(f'{APPENDIX}:{number}: основание пусто')
        pair = tuple(names)
        if pair in listed:
            raise ListError(f'{APPENDIX}:{number}: строка {pair[0]}/{pair[1]} повторяется')
        listed.add(pair)
    return listed


def module_of(rel):
    """Имя модуля по пути файла (`modules/<имя>/…`) или `None`."""
    parts = rel.split('/')
    return parts[1] if len(parts) > 2 and parts[0] == 'modules' else None


def _constants(tree):
    """Строковые константы уровня модуля: `ИМЯ = 'литерал'` (одна цель, имя)."""
    found = {}
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)):
            found[node.targets[0].id] = node.value.value
    return found


def _name_value(node, constants):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and node.id in constants:
        return constants[node.id]
    return None


def _callee(call):
    func = call.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return None


def flags(unit):
    """Все появления флага в файле → `(узел, имя тула | None, значение | None, причина отказа формы | None)`."""
    constants = _constants(unit.tree)
    seen = set()
    out = []
    for node in ast.walk(unit.tree):
        if isinstance(node, ast.Call):
            for keyword in node.keywords:
                if keyword.arg != FLAG:
                    continue
                seen.add(id(keyword.value))
                callee = _callee(node)
                if callee == REGISTER:
                    name_node = node.args[0] if node.args else next(
                        (k.value for k in node.keywords if k.arg == 'name'), None)
                elif callee == 'dict' and not node.args:
                    name_node = next((k.value for k in node.keywords if k.arg == 'name'), None)
                else:
                    out.append((keyword.value, None, None, f'флаг вне регистрации тула и словаря-дескриптора ({callee})'))
                    continue
                out.append(_judge(keyword.value, name_node, constants))
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and key.value == FLAG:
                    seen.add(id(key))
                    name_node = next((v for k, v in zip(node.keys, node.values)
                                      if isinstance(k, ast.Constant) and k.value == 'name'), None)
                    out.append(_judge(value, name_node, constants))
    for node in ast.walk(unit.tree):
        if id(node) in seen:
            continue
        if (isinstance(node, ast.Constant) and node.value == FLAG) or (isinstance(node, ast.Name) and node.id == FLAG) \
                or (isinstance(node, ast.Attribute) and node.attr == FLAG):
            out.append((node, None, None, 'флаг не в статической форме регистрации'))
    return out


def _judge(value, name_node, constants):
    if not (isinstance(value, ast.Constant) and type(value.value) is bool):
        return value, None, None, 'значение флага — литерал True или False'
    name = _name_value(name_node, constants) if name_node is not None else None
    if name is None:
        return value, None, value.value, 'имя тула рядом с флагом — литерал строки или константа этого файла'
    return value, name, value.value, None


def _check_listed(unit):
    found = flags(unit)
    if not found:
        return []
    module = module_of(unit.rel)
    violations = []
    listed = None
    for node, name, value, problem in found:
        if problem is not None:
            violations.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_LISTED, problem))
            continue
        if not value:
            continue
        if listed is None:
            try:
                listed = read_list(unit.root)
            except ListError as error:
                violations.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_LISTED, str(error)))
                listed = set()
                continue
        if (module, name) not in listed:
            violations.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_LISTED,
                                        f'тула {module}/{name} нет в перечне {APPENDIX}'))
    return violations


def check_list_current(root, units):
    """Строки перечня без регистрации с флагом в коде своего модуля → нарушения (адрес — документ перечня)."""
    try:
        listed = read_list(root)
    except ListError as error:
        return [Violation(APPENDIX, 1, 0, RULE_LIST_CURRENT, str(error))]
    flagged = set()
    for unit in units:
        if unit.area not in MODULE_AREAS:
            continue
        module = module_of(unit.rel)
        flagged.update((module, name) for _node, name, value, problem in flags(unit) if problem is None and value)
    return [Violation(APPENDIX, 1, 0, RULE_LIST_CURRENT, f'строка {module}/{tool}: в коде модуля нет регистрации '
                                                         f'с флагом')
            for module, tool in sorted(listed - flagged)]


RULE_LISTED = Rule(
    'pause_aware_listed', SRC, MODULE_AREAS,
    'флаг pause_aware — только у тула из перечня архитектора и только в статической форме регистрации',
    _check_listed)

RULE_LIST_CURRENT = Rule(
    'pause_aware_list_current', SRC, MODULE_AREAS,
    'строка перечня pause_aware без регистрации с флагом: перечень обязан быть правдой в обе стороны',
    lambda unit: [])

RULES = [RULE_LISTED]
#: Правила по репозиторию целиком: `run.py` зовёт их один раз на все разобранные файлы.
REPO_RULES = [(RULE_LIST_CURRENT, check_list_current)]
