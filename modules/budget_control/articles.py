# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Статьи бюджета и безнадёжность (арх, справочный блок §2, §8; концепт «Этаж 3»).

Воля — глобальные ключи меты комнат: `budget.<провайдер>.<единица>` или голая `budget.<единица>` (суммарный предел по
всем провайдерам, только для складываемых), при них `….reset` (условие сброса — дерево 042) и `….reset_through`.
Единица — натуральный вид или включённая производная. Представление бюджетом быть не может (вердикт).

Безнадёжность статьи = затраты держателя / бюджет, [0; ∞), >1 легально; держатель — ближайшая комната вверх от комнаты
агента с ключом статьи (затенение: кто ближе, тот истина). Нет ключа или статья мертва — absent (не 0!), в словаре
статьи нет. Нигде не хранится — чистая функция."""
from kernel.entities.meta import AREA_GLOBAL
from kernel.notifications import SEVERITY_WARNING
from modules.budget_control import accounting, schema, state

PREFIX = 'budget.'
OPTION_SUFFIXES = ('.reset', '.reset_through')


def _units():
    """Единица → (scale, складываемая ли, производная ли) для живых единиц."""
    units = {kind: (1, kind in schema.ADDITIVE_KINDS, False) for kind in schema.NATURAL_KINDS}
    for name, derived in state.SETTINGS.derived.items():
        if derived.enabled:
            units[name] = (max(1, derived.scale), derived.additive, True)
    return units


def split(article):
    """`provider.unit` | `unit` → `(provider | None, unit)`."""
    parts = article.split('.')
    return (None, parts[0]) if len(parts) == 1 else ('.'.join(parts[:-1]), parts[-1])


def declared(room):
    """Статьи, объявленные у комнаты: статья → бюджет (число)."""
    out = {}
    for key, value in room.meta.pairs():
        name = key.name
        if key.area != AREA_GLOBAL or not name.startswith(PREFIX) or name.endswith(OPTION_SUFFIXES):
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        out[name[len(PREFIX):]] = float(value)
    return out


def option(room, article, suffix):
    found, value = room.meta.try_get(AREA_GLOBAL, f'{PREFIX}{article}{suffix}')
    return value if found else None


def dead_reason(article):
    """Почему статья мертва (`None` — живая): неизвестная или выключенная единица, представление, голая статья на
    нескладываемой единице."""
    provider, unit = split(article)
    units = _units()
    if unit in state.SETTINGS.views:
        return 'a budget on a view is forbidden: a view has no memory and no period'
    if unit not in units:
        if unit in state.SETTINGS.derived:
            return f'the derived quantity {unit!r} is off: turn it on'
        return f'unknown unit {unit!r}'
    if provider is None and not units[unit][1]:
        return f'a bare article needs an additive unit; {unit!r} of different providers does not add up'
    return None


def _warn_dead(article, reason):
    if state.WARNED.try_add(article, True):
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'budget_control.dead_article', f'article {article!r} is dead: {reason}')


def ladder(ctx, activity):
    """Статья → (комната-держатель, бюджет) по лестнице затенения от комнаты активности вверх."""
    out = {}
    for room in accounting.rooms_up(ctx, activity):
        for article, budget in declared(room).items():
            if article not in out:
                out[article] = (room, budget)
    return out


def spent(holder, article):
    """Затраты статьи у держателя в её единицах."""
    provider, unit = split(article)
    scale = _units().get(unit, (1, False, False))[0]
    return accounting.spent_of(holder, unit, provider) / scale


def hopelessness(ctx, activity):
    """`{статья: безнадёжность}` для активности; absent-статьи отсутствуют."""
    out = {}
    for article, (holder, budget) in ladder(ctx, activity).items():
        reason = dead_reason(article)
        if reason is not None:
            _warn_dead(article, reason)
            continue
        if budget <= 0:
            continue
        out[article] = spent(holder, article) / budget
    return out
