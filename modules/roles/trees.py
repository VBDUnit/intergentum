# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Канонические формы деревьев ограничений, которые строит и снимает умное расширение Grant-API (арх модуля §8:
«Умное расширение», «Отзыв»; решения архитектора 27.10).

Деревья здесь — структуры движка 042 (`format='structure'`, канонический вид — после круга «разобрать → напечатать»,
с параметрами по умолчанию): словарь `{'assert': имя, …параметры}`. Формы:
- значение — `any.value_in` (`values`): лесенка «X → X или Y → множество» — одно множество, без матрёшек;
- «ИЛИ» — плоский верхнеуровневый список `bool.at_least_n` с `n: 1`; оборачивается один раз.

Функции чистые: получают каноническое дерево, отдают новое (вход не меняется) либо `UNCHANGED`; `None` — ветвей не
осталось. Код выкидывания и ужимания ветвей — один на отзыв (⚠ ошибка здесь — урон защите: всё, что не в
нашей форме, не трогается никогда)."""
import copy

VALUE_IN = 'any.value_in'
OR = 'bool.at_least_n'
_DECLARED_TRIM_CHARS = ' \t'
# Только формы, которые можно объединять по отдельным именам. Старый разделитель зависит от тула.
DECLARED_LISTS = {
    ('run_python', 'packages'): (';', False),
    ('run_python_file', 'packages'): (';', False),
    ('run_shell_command', 'commands'): (',', True),
}

# У Full та же грамматика имён, но отдельных полномочий для объединения списков это не даёт.
NAME_LISTS = frozenset(DECLARED_LISTS) | {('run_python_full', 'packages'), ('run_python_file_full', 'packages')}
# Порядок знаков не влияет на str.split_each, повторы и лишние разделители не входят в нашу форму.
SEPARATORS = frozenset((',', ';'))


def _has_separator(name):
    return any(separator in name for separator in SEPARATORS)


def list_problem(tree):
    """Внешний value_in задаёт целые вызовы, внутри split_each перечисляются отдельные имена.

    Нельзя превращать одно старое имя с запятой (у Shell с точкой с запятой) в два разрешения.
    Проверяем также альтернативы с базовыми командами, не меняя форму ограничений.
    """
    pending = [(tree, False)]
    while pending:
        node, element = pending.pop()
        if not isinstance(node, dict):
            continue
        kind = str(node.get('assert', '')).strip().casefold()
        if element and kind in ('str.value_in', VALUE_IN):
            names = node.get('values')
            if isinstance(names, list) and any(isinstance(name, str) and _has_separator(name) for name in names):
                return 'A name inside str.split_each contains a reserved comma or semicolon. List each name separately.'
        if kind == 'str.split_each':
            element = True
        if 'inner' in node:
            pending.append((node['inner'], element))
        if isinstance(node.get('inners'), list):
            pending.extend((inner, element) for inner in node['inners'])
    return None


class _Unchanged:
    __slots__ = ()

    def __repr__(self):
        return 'UNCHANGED'


UNCHANGED = _Unchanged()


def is_or(tree):
    return tree.get('assert') == OR and tree.get('n') == 1 and isinstance(tree.get('inners'), list)


def is_value_in(tree):
    return tree.get('assert') == VALUE_IN and isinstance(tree.get('values'), list)


def branches(tree):
    """Ветви плоского «ИЛИ» (копии); не «ИЛИ» — само дерево одной ветвью."""
    return copy.deepcopy(tree['inners'] if is_or(tree) else [tree])


def rebuild(parts):
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    return {'assert': OR, 'n': 1, 'inners': parts}


def add_value(tree, value):
    """Режим значения у цели: значение уже в нашем множестве — `UNCHANGED`; есть множество — дописать; нет — ветка."""
    parts = branches(tree)
    for part in parts:
        if is_value_in(part) and value in part['values']:
            return UNCHANGED
    for part in parts:
        if is_value_in(part):
            part['values'].append(value)
            return rebuild(parts)
    return rebuild(parts + [{'assert': VALUE_IN, 'values': [value], 'case_sensitive': True}])


def add_branch(tree, condition):
    """Режим условия у цели: условие уже веткой — `UNCHANGED`; иначе — в плоский список."""
    parts = branches(tree)
    if condition in parts:
        return UNCHANGED
    return rebuild(parts + [copy.deepcopy(condition)])


def _declared_inner(tree, separator, case_sensitive):
    """Варианты закрытого перечня. Проверяем всю форму, включая нормализацию."""
    if (tree.get('assert') != 'str.split_each' or set(tree) != {'assert', 'separators', 'inner'}
            or not isinstance(tree['inner'], dict)):
        return ()
    signs = tree['separators']
    if signs != [separator] and not (isinstance(signs, list) and len(signs) == 2 and set(signs) == SEPARATORS):
        return ()
    parts = branches(tree['inner'])
    for part in parts:
        if (part.get('assert') != 'str.norm.trimmed' or set(part) - {'assert', 'inner', 'mode', 'chars'}
                or part.get('mode', 'both') != 'both' or part.get('chars', _DECLARED_TRIM_CHARS) != _DECLARED_TRIM_CHARS):
            return ()
        values = part['inner']
        if not isinstance(values, dict) or values.get('assert') != 'str.value_in':
            return ()
        names = values.get('values')
        if (set(values) - {'assert', 'values', 'case_sensitive', 'yo_equals_ye'}
                or values.get('case_sensitive', True) is not case_sensitive
                or values.get('yo_equals_ye', False) or not isinstance(names, list)
                or not all(isinstance(name, str) and name == name.strip() and not _has_separator(name) for name in names)):
            return ()
    return tuple(parts)


def edit_condition(tree, condition, tool, argument, *, remove=False):
    """Расширить или отозвать условие с учётом грамматики объявленного списка."""
    ordinary = remove_branch if remove else add_branch
    grammar = DECLARED_LISTS.get((tool.casefold(), argument.casefold()))
    if grammar is None:
        return ordinary(tree, condition)
    incoming = _declared_inner(condition, *grammar)
    if len(incoming) != 1:
        return ordinary(tree, condition)
    parts = branches(tree)
    for index, part in enumerate(parts):
        prior = _declared_inner(part, *grammar)
        if not prior or set(part['separators']) != set(condition['separators']):
            continue
        if remove:
            if incoming[0] not in prior:
                continue
            kept = [item for item in prior if item != incoming[0]]
        else:
            if incoming[0] in prior:
                return UNCHANGED
            kept = [*prior, incoming[0]]
        if kept:
            parts[index]['inner'] = rebuild(kept)
        else:
            del parts[index]
        return rebuild(parts)
    return ordinary(tree, condition)


# --- отзыв ---

def remove_value(tree, value):
    """Реверс лесенки у цели: вынуть значение из нашего множества; пустое множество — ветка уходит. Не нашли —
    `UNCHANGED`; ветвей не осталось — `None`."""
    parts = branches(tree)
    for index, part in enumerate(parts):
        if is_value_in(part) and value in part['values']:
            part['values'] = [item for item in part['values'] if item != value]
            if not part['values']:
                del parts[index]
            return rebuild(parts)
    return UNCHANGED


def remove_branch(tree, condition):
    parts = branches(tree)
    if condition not in parts:
        return UNCHANGED
    return rebuild([part for part in parts if part != condition])
