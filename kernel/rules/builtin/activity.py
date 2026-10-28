# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Встроенные `activity.*` (каталог 042_builtin §11а; канон v26.128–v26.129; решения архитектора 27.10 и 28.10).

Аргумент — id активности (идентификатор либо видимая форма строкой); «вызывающий» — активность, чей вызов
проверяется (`CheckContext.caller`); нет его — ошибка проверки, не ложь (как у `dt.now_asserts`). Сам вызывающий — ни
предок, ни потомок.

Предки активности — карточки её родословной и комната, в которой она живёт (комната — эмиттер корня; родословная корня
пуста). По умолчанию — только в пределах комнаты: карточки с той же комнатой и сама комната. `across_rooms` — сквозь
границы комнат этого мира: комната активности — тоже активность со своей родословной и своей комнатой, подъём идёт до
верхней комнаты мира. Мёртвый предок остаётся предком: карточка родословной переживает его. Мёртвого потомка проверить
нельзя — его записи нет: провал «активности нет в этом мире». Мир — свой: предок в другом мире не доказывается (миры
изолированы, v26.129). Синхронные: родословная — в памяти, обход — атомарными чтениями менеджера активностей.
"""
from kernel.entities.identifiers import Identifier, IdentifierError
from kernel.rules.builtin._base import P, Why, leaf
from kernel.rules.errors import AssertionContextError
from kernel.rules.model import ACTIVITY_ID_KINDS

ACROSS_ROOMS = P('across_rooms', 'bool', False)


def _activity_id(argument):
    if isinstance(argument, ACTIVITY_ID_KINDS):
        return argument
    if not isinstance(argument, str) or not argument:
        return None
    try:
        return Identifier.parse(argument, expected=ACTIVITY_ID_KINDS)
    except IdentifierError:
        return None


def _caller(ctx):
    caller = ctx.caller
    if caller is None:
        raise AssertionContextError(f'дерево «{ctx.tree_name}»: утверждению о родословной нужен вызывающий, а в контексте '
                                    f'проверки его нет — проверяющий обязан положить CheckContext(caller=…)')
    return caller


def _ancestors(activities, activity, across_rooms):
    """Id предков активности (её самой — нет)."""
    out = set()
    room_id = activity.room_id
    for card in activity.lineage:
        if across_rooms or card.room_id == room_id:
            out.add(card.activity_id)
    if room_id is not None:
        out.add(room_id)
        if across_rooms:
            room = activities.kernel_find_activity_atomic(room_id)
            if room is not None:
                out |= _ancestors(activities, room, True)
    return out


def _absent(ctx, activity_id):
    return Why(f'активности {activity_id.value} нет в этом мире', f'activity {activity_id.value} is not in this world')


_NOT_AN_ID = Why('аргумент — не id активности', 'the argument is not an activity id')


@leaf('activity.is_ancestor_of_caller', (ACROSS_ROOMS,), 'активность — предок вызывающего',
      'the activity is an ancestor of the caller')
def activity_is_ancestor_of_caller(argument, ctx, across_rooms):
    caller = _caller(ctx)
    candidate = _activity_id(argument)
    if candidate is None:
        return _NOT_AN_ID
    activities = ctx.activities
    me = activities.kernel_find_activity_atomic(caller)
    if me is None:
        return _absent(ctx, caller)
    return candidate in _ancestors(activities, me, across_rooms)


@leaf('activity.is_descendant_of_caller', (ACROSS_ROOMS,), 'активность — потомок вызывающего',
      'the activity is a descendant of the caller')
def activity_is_descendant_of_caller(argument, ctx, across_rooms):
    caller = _caller(ctx)
    candidate = _activity_id(argument)
    if candidate is None:
        return _NOT_AN_ID
    activities = ctx.activities
    target = activities.kernel_find_activity_atomic(candidate)
    if target is None:
        return _absent(ctx, candidate)
    return caller in _ancestors(activities, target, across_rooms)


SPECS = (activity_is_ancestor_of_caller, activity_is_descendant_of_caller)
