# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Конвенция имени роли (ТЗ 2.5 §2.4; решения архитектора 22.10) — единственное место, где разбирается имя.

Имя — сегменты через точку; сегмент — латиница, цифры и `_`, первый символ не цифра; пустых сегментов нет; сравнение
без учёта регистра. Суброль — не сущность, а обычай: роль, которую запускает другая роль (или тул), автор называет
продолжением её имени (`coding` → `coding.python`), и уровень вложенности — число точек. Нигде больше в модуле точки в
имени роли не считаются и не режутся — только этими функциями."""
SEPARATOR = '.'
_FIRST = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_')
_REST = _FIRST | frozenset('0123456789')


def _segment_is_valid(segment):
    return bool(segment) and segment[0] in _FIRST and all(char in _REST for char in segment)


def is_valid(name):
    """Имя роли по конвенции; не строка — нет."""
    return isinstance(name, str) and all(_segment_is_valid(segment) for segment in name.split(SEPARATOR))


def _segments(name):
    if not is_valid(name):
        raise ValueError(f'{name!r} — не имя роли: сегменты через точку, сегмент — латиница, цифры и «_», первый символ '
                         f'не цифра, пустых сегментов нет')
    return name.split(SEPARATOR)


def key(name):
    """Ключ сравнения имени — без учёта регистра."""
    return SEPARATOR.join(_segments(name)).casefold()


def depth(name):
    """Уровень вложенности: `coding` — 0, `coding.python.messengers` — 2."""
    return len(_segments(name)) - 1


def chain(name):
    """Полные имена предков и самого имени, от верхнего: `a.b.c` → (`a`, `a.b`, `a.b.c`)."""
    segments = _segments(name)
    return tuple(SEPARATOR.join(segments[:index + 1]) for index in range(len(segments)))


def is_descendant(name, ancestor, min_levels, max_levels):
    """`name` — потомок `ancestor` на уровнях `min_levels..max_levels` ниже него (0 — сама роль); граница — сегмент,
    регистр не важен. Не имя у любого из двух — нет."""
    if not (is_valid(name) and is_valid(ancestor)):
        return False
    own = key(name).split(SEPARATOR)
    root = key(ancestor).split(SEPARATOR)
    levels = len(own) - len(root)
    return min_levels <= levels <= max_levels and own[:len(root)] == root
