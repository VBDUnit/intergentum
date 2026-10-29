# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции модуля навыков (ТЗ 2.7 §1.7; арх модуля §8) и резолвер подстановок в описании `load_skill`
(конвенция арх 060 «Функция-резолвер»).

Все отвечают из каталога в памяти: за диском не ходят (060 — данные готовы заранее: скан в `init`, сверка по «все
модули загружены», наблюдатели полок). Ключ `skill_announces` — анонсы навыков, прошедших дерево ограничения аргумента
`skill_name` того права, для которого роли готовят описание: анонс ⇔ право по построению. Дерево с асинхронными узлами
синхронно не проверить — честный фолбэк 060 «отдаём всё»; ограничения нет — всё."""
from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from kernel.rules import CheckContext
from modules.skills import schema, state, texts
from modules.skills.shelf import catalog

ANNOUNCES = 'skill_announces'
ANNOUNCES_SHORT = 'skill_announces_short'
NAMES = 'skill_names'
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


def first_sentence(text):
    """Первая фраза анонса — для уровня поменьше: стандарт велит ставить главное в начало описания."""
    for index, char in enumerate(text):
        if char in '.!?' and (index + 1 == len(text) or text[index + 1] == ' '):
            return text[:index + 1]
    return text


def _allowed(argument_constraints):
    """Навыки, которые разрешает дерево ограничения `skill_name`, без отброшенных режимом `drop`."""
    getter = getattr(argument_constraints, 'get', None)
    tree = getter(SKILL_ARGUMENT) if getter is not None else None
    drop = state.SETTINGS.announce.defective_mode == schema.DEFECTIVE_DROP
    return [entry for entry in _catalog().skills if _passes(entry, tree) and not (drop and entry.file.dropped)]


def announces(argument_constraints, *, short=False):
    """Строки `- имя: анонс` навыков, которые разрешает дерево (`short` — только первая фраза анонса); режим
    `defective_mode` — для навыков с отброшенными правами."""
    mode = state.SETTINGS.announce.defective_mode
    lines, marked = [], []
    for entry in _allowed(argument_constraints):
        text = ' '.join(entry.description.split())
        line = f'- {entry.name}: {first_sentence(text) if short else text}'
        if entry.file.dropped and mode == schema.DEFECTIVE_MARK:
            line += texts.text('mark_defective')
        elif entry.file.dropped:
            line += ' [*]'
            marked.append(entry.name)
        lines.append(line)
    if not lines:
        return texts.text('none_available')
    if marked:
        lines.append(texts.text('footnote', skills=', '.join(marked)))
    return '\n'.join(lines)


def names(argument_constraints):
    """Только имена разрешённых навыков через запятую — самый сжатый уровень описания `load_skill`."""
    found = [entry.name for entry in _allowed(argument_constraints)]
    return ', '.join(found) if found else texts.text('none_available')


def get_tool_description_variable_value(keys, tool_name, argument_name, argument_constraints):
    """Пачка ключей → словарь значений (только своих ключей). Уровни подробности — разные ключи: значения рендер
    вставляет как данные, ветки `{{#lod}}` живут в шаблоне описания `load_skill`."""
    answers = {ANNOUNCES: lambda: announces(argument_constraints),
               ANNOUNCES_SHORT: lambda: announces(argument_constraints, short=True),
               NAMES: lambda: names(argument_constraints)}
    return {key: answers[key]() for key in keys if key in answers}


FUNCTIONS = (
    ('skills_get_path', skills_get_path, FUNCTION_ATOMIC, 'Папка навыка по имени или None.'),
    ('skills_list', skills_list, FUNCTION_NON_ATOMIC,
     'Навыки каталога (полки .skills модулей): кортеж (имя, модуль, папка, анонс).'),
    ('get_tool_description_variable_value', get_tool_description_variable_value, FUNCTION_NON_ATOMIC,
     'Резолвер подстановок в описании load_skill (конвенция 060): skill_announces — навыки, разрешённые '
     'ограничением аргумента skill_name права, имя и анонс; skill_announces_short — имя и первая фраза анонса; '
     'skill_names — только имена.'),
)


def _contributions():
    """Функции договора с GUI и публичного события палитры (`public/gui.py`, `public/events.py`) — после основных."""
    from modules.skills.public import events, gui
    return (tuple((name, function, FUNCTION_ASYNC, description) for name, function, description in gui.FUNCTIONS)
            + tuple((name, function, FUNCTION_ATOMIC, description) for name, function, description in events.FUNCTIONS))


FUNCTIONS = FUNCTIONS + _contributions()
