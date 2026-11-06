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
