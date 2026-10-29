# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции модуля навыков (ТЗ 2.7 §1.7; арх модуля §8) и резолвер подстановок в описании `load_skill`
(конвенция арх 060 «Функция-резолвер»).

Все отвечают из каталога в памяти: за диском не ходят (060 — данные готовы заранее: скан в `init`, сверка по «все
модули загружены», наблюдатели полок). Ключ `skill_announces` — анонсы навыков, прошедших дерево ограничения аргумента
`skill_name` того права, для которого роли готовят описание: анонс ⇔ право по построению. Дерево с асинхронными узлами
синхронно не проверить — честный фолбэк 060 «отдаём всё»; ограничения нет — всё."""
from kernel.modules import FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from kernel.rules import CheckContext
from modules.skills import schema, state, texts
from modules.skills.shelf import catalog

ANNOUNCES = 'skill_announces'
SKILL_ARGUMENT = 'skill_name'


def _catalog():
    return state.CATALOG or catalog.EMPTY


def skills_get_path(name):
    """Папка навыка по имени или `None`."""
    entry = _catalog().find(name)
    return entry.folder if entry is not None else None


def skills_list():
    """Навыки каталога: кортеж `(имя, модуль, папка, анонс)`."""
    return tuple((entry.name, entry.module, entry.folder, entry.description) for entry in _catalog().skills)


def _passes(entry, tree):
    if tree is None or state.CTX.kernel_assertion_tree_has_async_nodes_atomic(tree):
        return True
    return tree.check(entry.name, CheckContext(reason_depth=0)) is True


def announces(argument_constraints):
    """Строки `- имя: анонс` навыков, которые разрешает дерево; режим `defective_mode` — для навыков с отброшенными
    правами."""
    getter = getattr(argument_constraints, 'get', None)
    tree = getter(SKILL_ARGUMENT) if getter is not None else None
    mode = state.SETTINGS.announce.defective_mode
    lines, marked = [], []
    for entry in _catalog().skills:
        if not _passes(entry, tree):
            continue
        defective = bool(entry.file.dropped)
        if defective and mode == schema.DEFECTIVE_DROP:
            continue
        line = f'- {entry.name}: {" ".join(entry.description.split())}'
        if defective and mode == schema.DEFECTIVE_MARK:
            line += texts.text('mark_defective')
        elif defective:
            line += ' [*]'
            marked.append(entry.name)
        lines.append(line)
    if not lines:
        return texts.text('none_available')
    if marked:
        lines.append(texts.text('footnote', skills=', '.join(marked)))
    return '\n'.join(lines)


def get_tool_description_variable_value(keys, tool_name, argument_name, argument_constraints):
    """Пачка ключей → словарь значений (только своих ключей)."""
    answers = {ANNOUNCES: lambda: announces(argument_constraints)}
    return {key: answers[key]() for key in keys if key in answers}


FUNCTIONS = (
    ('skills_get_path', skills_get_path, FUNCTION_ATOMIC, 'Папка навыка по имени или None.'),
    ('skills_list', skills_list, FUNCTION_NON_ATOMIC,
     'Навыки каталога (полки .skills модулей): кортеж (имя, модуль, папка, анонс).'),
    ('get_tool_description_variable_value', get_tool_description_variable_value, FUNCTION_NON_ATOMIC,
     'Резолвер подстановок в описании load_skill (конвенция 060): skill_announces — навыки, разрешённые '
     'ограничением аргумента skill_name права, имя и анонс.'),
)
