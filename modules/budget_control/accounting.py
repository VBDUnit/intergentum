# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Этаж 2 — счёт (арх, справочный блок §2–§3; ТЗ фазы 3 §5).

Факт расхода → инкременты натуральных счётчиков и производных величин у активности и у каждой комнаты вверх до
корневой (эскалация безусловна, концепт). Ключи — полулокальные (`*budget_control/…`): читают все, пишет только этот
модуль; поэтому начисление идёт задачей модуля (публичные события инференса зовут обработчик в кадре инференса —
полулокальный ключ записался бы на его имя).

Счётчики меты — целые (атомарный `add`): натуральные — в своих единицах (токены, миллисекунды, штуки), производные —
значение × `scale`. Производная пополняется в момент траты по своему накопителю входа, который не сбрасывается никогда
(`cumul`): прирост = f(накоплено + δ) − f(накоплено); у линейной f — пол от цены, у порционной — потолок порций. Так
сброс любой статьи не трогает другие по построению, а цена фиксируется в момент траты."""
import math

from kernel.entities.activity import RoomActivity
from kernel.entities.meta import AREA_SEMILOCAL
from modules.budget_control import schema, state

SPENT = 'budget_control.spent.'
CUMUL = 'budget_control.cumul.'
RESET_AT = 'budget_control.reset_at.'
_SAFE = frozenset('abcdefghijklmnopqrstuvwxyz0123456789_-')


def safe(name):
    """Имя провайдера в ключе меты: только строчные латиница, цифры, «_», «-» (точка — разделитель статьи)."""
    return ''.join(char if char in _SAFE else '_' for char in str(name).casefold()) or '_'


def spent_key(unit, provider=None):
    return f'{SPENT}{safe(provider)}.{unit}' if provider else f'{SPENT}{unit}'


def chain(ctx, activity_id):
    """Носители факта: активность и все комнаты вверх до корневой."""
    out = []
    current = ctx.kernel_find_activity_atomic(activity_id)
    while current is not None:
        out.append(current)
        parent = current.room_id
        if parent is None or parent == current.id:
            break
        current = ctx.kernel_find_activity_atomic(parent)
    return out


def rooms_up(ctx, activity):
    """Комнаты от комнаты активности вверх (сама комната — если активность и есть комната)."""
    out = []
    current = activity if isinstance(activity, RoomActivity) else ctx.kernel_find_activity_atomic(activity.room_id)
    while current is not None:
        out.append(current)
        if current.room_id is None or current.room_id == current.id:
            break
        current = ctx.kernel_find_activity_atomic(current.room_id)
    return out


def _kind_on(kind):
    kinds = state.SETTINGS.metrics.kinds
    return kinds.get(kind, kind in schema.NATURAL_KINDS and not kind.endswith('_integral'))


def _derived_delta(activity, name, derived, provider, deltas):
    """Прирост производной (в единицах × scale) по накопителям входа на активности-источнике."""
    rates = dict(derived.rates)
    rates.update(derived.providers.get(provider, {}))
    total = 0
    if derived.formula == 'portion':
        inputs = {derived.portion_kind: deltas.get(derived.portion_kind, 0)}
    else:
        inputs = {kind: deltas.get(kind, 0) for kind in rates}
    for kind, delta in inputs.items():
        if delta <= 0:
            continue
        key = f'{CUMUL}{name}.{safe(provider)}.{kind}'
        before = activity.meta.add(AREA_SEMILOCAL, key, delta)
        before = before if isinstance(before, int) else 0
        after = before + delta
        if derived.formula == 'portion':
            if derived.portion_size <= 0:
                continue
            price = derived.portion_price * derived.scale

            def value(x):
                return math.ceil(x / derived.portion_size) * price
        else:
            price = rates.get(kind, 0.0) * derived.scale / max(1, derived.per)

            def value(x):
                return math.floor(x * price)
        total += int(value(after) - value(before))
    return total


def applies(derived, placement):
    return not derived.placement or placement in derived.placement


def record(ctx, activity_id, provider, placement, deltas):
    """Факт расхода агента `activity_id` у провайдера → инкременты по цепочке носителей. `deltas` — вид → число."""
    carriers = chain(ctx, activity_id)
    if not carriers:
        return
    deltas = {kind: int(value) for kind, value in deltas.items() if value and _kind_on(kind)}
    derived_deltas = {}
    for name, derived in state.SETTINGS.derived.items():
        if derived.enabled and applies(derived, placement):
            delta = _derived_delta(carriers[0], name, derived, provider, deltas)
            if delta:
                derived_deltas[name] = (delta, derived.additive)
    for carrier in carriers:
        for kind, delta in deltas.items():
            carrier.meta.add(AREA_SEMILOCAL, spent_key(kind, provider), delta)
            if kind in schema.ADDITIVE_KINDS:
                carrier.meta.add(AREA_SEMILOCAL, spent_key(kind), delta)
        for name, (delta, additive) in derived_deltas.items():
            carrier.meta.add(AREA_SEMILOCAL, spent_key(name, provider), delta)
            if additive:
                carrier.meta.add(AREA_SEMILOCAL, spent_key(name), delta)


def deltas_of(usage, interrupted, estimate):
    """Паспорт генерации → натуральные виды (решения владельца 02.11: всё по финалу; новые входные = input −
    cached_read — смысл строк OpenAI-совместимого семейства; нет точного input — оценка сборки целиком в новые)."""
    def row(name):
        item = usage.get(name) or {}
        value = item.get('value') if isinstance(item, dict) else None
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    input_tokens = row('input')
    cached = row('cached_read') or 0
    full = max(0, int(input_tokens) - int(cached)) if input_tokens is not None else int(estimate or 0)
    out = int(row('output') or 0)
    reasoning = int(row('reasoning') or 0)
    wall = int(row('wall_ms') or 0)
    deltas = {'tokens_full': full, 'tokens_hidden': int(cached), 'tokens_out': out, 'tokens_reasoning': reasoning,
              'tokens': full + out + reasoning, 'time_wall': wall, 'generations': 1}
    if interrupted:
        deltas['interruptions'] = 1
    return deltas


def spent_of(carrier, unit, provider=None):
    """Значение счётчика носителя (целое) — `absent` → 0 только здесь: «нет счёта» = ничего не потрачено."""
    found, value = carrier.meta.try_get(AREA_SEMILOCAL, spent_key(unit, provider))
    return value if found and isinstance(value, int) else 0
