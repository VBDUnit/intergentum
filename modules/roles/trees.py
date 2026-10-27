# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Канонические формы деревьев ограничений, которые строит и снимает умное расширение Grant-API (арх модуля §8:
«Умное расширение», «Отзыв», «Сборщик мусора туннелей»; решения архитектора 27.10).

Деревья здесь — структуры движка 042 (`format='structure'`, канонический вид — после круга «разобрать → напечатать»,
с параметрами по умолчанию): словарь `{'assert': имя, …параметры}`. Формы:
- значение — `any.value_in` (`values`): лесенка «X → X или Y → множество» — одно множество, без матрёшек;
- «ИЛИ» — плоский верхнеуровневый список `bool.at_least_n` с `n: 1`; оборачивается один раз;
- туннель — `bool.all` из ровно двух: наше (значение или условие) и `roles.activity_id_is` (`ids`); туннели с одним и
  тем же «нашим» уплотняются множеством `ids`.

Функции чистые: получают каноническое дерево, отдают новое (вход не меняется) либо `UNCHANGED`; `None` — ветвей не
осталось. Код выкидывания и ужимания ветвей — один на отзыв и сборщик (⚠ ошибка здесь — урон защите: всё, что не в
нашей форме, не трогается никогда)."""
import copy

VALUE_IN = 'any.value_in'
OR = 'bool.at_least_n'
AND = 'bool.all'
TUNNEL = 'roles.activity_id_is'
FALSE = {'assert': 'const.false'}


class _Unchanged:
    __slots__ = ()

    def __repr__(self):
        return 'UNCHANGED'


UNCHANGED = _Unchanged()


def is_or(tree):
    return tree.get('assert') == OR and tree.get('n') == 1 and isinstance(tree.get('inners'), list)


def is_value_in(tree):
    return tree.get('assert') == VALUE_IN and isinstance(tree.get('values'), list)


def is_tunnel(tree):
    inners = tree.get('inners')
    return (tree.get('assert') == AND and isinstance(inners, list) and len(inners) == 2
            and isinstance(inners[1], dict) and inners[1].get('assert') == TUNNEL
            and isinstance(inners[1].get('ids'), list))


def branches(tree):
    """Ветви плоского «ИЛИ» (копии); не «ИЛИ» — само дерево одной ветвью."""
    return copy.deepcopy(tree['inners'] if is_or(tree) else [tree])


def rebuild(parts):
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    return {'assert': OR, 'n': 1, 'inners': parts}


def tunnel(ours, ids):
    return {'assert': AND, 'inners': [copy.deepcopy(ours), {'assert': TUNNEL, 'ids': list(ids)}]}


# --- расширение ---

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


def add_tunnel(tree, ours, activity_id):
    """У предка: туннель с тем же «нашим» есть — дописать id (уплотнение); нет — новая ветка-туннель."""
    parts = branches(tree)
    for part in parts:
        if is_tunnel(part) and part['inners'][0] == ours:
            ids = part['inners'][1]['ids']
            if activity_id in ids:
                return UNCHANGED
            ids.append(activity_id)
            return rebuild(parts)
    return rebuild(parts + [tunnel(ours, (activity_id,))])


# --- отзыв и чистка ---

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


def remove_tunnel_ids(tree, dead, ours=None):
    """Вынуть id из наших туннелей (только с этим «нашим», если задано); туннель без id уходит. Ничего не нашли —
    `UNCHANGED`; ветвей не осталось — запрет `const.false`: право предка не должно расшириться от чистки."""
    dead = set(dead)
    parts = branches(tree)
    changed = False
    kept = []
    for part in parts:
        if is_tunnel(part) and (ours is None or part['inners'][0] == ours):
            ids = part['inners'][1]['ids']
            left = [item for item in ids if item not in dead]
            if len(left) != len(ids):
                changed = True
                if not left:
                    continue
                part['inners'][1]['ids'] = left
        kept.append(part)
    if not changed:
        return UNCHANGED
    return rebuild(kept) or dict(FALSE)


def tunnel_ids(tree):
    """Все id наших туннелей дерева."""
    out = set()
    for part in branches(tree):
        if is_tunnel(part):
            out.update(str(item) for item in part['inners'][1]['ids'])
    return out
