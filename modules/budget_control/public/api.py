# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции модуля контроля бюджетов (арх §8). Атомарно-быстрые — чтение меты носителей и настроек;
`budget_reset` — долгая синхронная (обход поддерева); `budget_snapshot` — асинхронная (пишет файл)."""
from kernel.entities.identifiers import Identifier
from kernel.entities.meta import AREA_SEMILOCAL
from modules.budget_control import accounting, articles, state

MODULE = 'budget_control'


def _id(value):
    return value if isinstance(value, Identifier) else Identifier.parse(str(value))


def _carrier(target_id):
    return state.CTX.kernel_get_activity_atomic(_id(target_id))


def _scale(unit):
    derived = state.SETTINGS.derived.get(unit)
    return max(1, derived.scale) if derived is not None and derived.enabled else 1


def budget_get_spent(target_id):
    """Счёт носителя: `{'providers': {провайдер: {вид: число}}, 'total': {вид: число}, 'reset_at': {статья: ts}}`;
    производные — в своих единицах (делённые на scale)."""
    carrier = _carrier(target_id)
    providers, total, reset_at = {}, {}, {}
    for key, value in carrier.meta.pairs():
        if key.area != AREA_SEMILOCAL or key.owner != MODULE:
            continue
        name = key.name
        if name.startswith(accounting.RESET_AT):
            reset_at[name[len(accounting.RESET_AT):]] = value
            continue
        if not name.startswith(accounting.SPENT) or not isinstance(value, int):
            continue
        provider, unit = articles.split(name[len(accounting.SPENT):])
        shown = value / _scale(unit) if _scale(unit) != 1 else value
        if provider is None:
            total[unit] = shown
        else:
            providers.setdefault(provider, {})[unit] = shown
    return {'providers': providers, 'total': total, 'reset_at': reset_at}


def budget_get_derived_info():
    """Реестры производных и представлений (для GUI и диагностики)."""
    derived = {name: {'enabled': item.enabled, 'unit': item.unit, 'additive': item.additive,
                      'placement': list(item.placement), 'formula': item.formula, 'rates': dict(item.rates),
                      'per': item.per, 'portion_size': item.portion_size, 'portion_price': item.portion_price,
                      'providers': {k: dict(v) for k, v in item.providers.items()}}
               for name, item in state.SETTINGS.derived.items()}
    views = {name: {'enabled': item.enabled, 'unit': item.unit, 'inputs': dict(item.inputs)}
             for name, item in state.SETTINGS.views.items()}
    return {'derived': derived, 'views': views}


def budget_get_view_value(target_id, view):
    """Представление для носителя: Σ множитель × величина по голым счётчикам; не определено — `None`."""
    item = state.SETTINGS.views.get(view)
    if item is None or not item.enabled or not item.inputs:
        return None
    total = budget_get_spent(target_id)['total']
    value = 0.0
    for source, factor in item.inputs.items():
        if source not in total:
            return None
        value += factor * total[source]
    return value


def budget_get_hopelessness(activity_id):
    """`{'articles': {статья: безнадёжность}, 'max': число | None}` — та же функция, что у машины напоминаний."""
    found = articles.hopelessness(state.CTX, _carrier(activity_id))
    return {'articles': found, 'max': max(found.values()) if found else None}


def budget_get_declarations(room_id):
    """Воля комнаты: статья → бюджет, условие сброса, глубина, мёртвая ли (почему)."""
    room = _carrier(room_id)
    out = {}
    for article, budget in articles.declared(room).items():
        out[article] = {'budget': budget, 'reset': articles.option(room, article, '.reset'),
                        'reset_through': articles.option(room, article, '.reset_through'),
                        'dead': articles.dead_reason(article)}
    return out


FUNCTIONS = (
    ('budget_get_spent', budget_get_spent, 'счёт носителя: провайдер → вид → число, голые, таймстампы сбросов'),
    ('budget_get_derived_info', budget_get_derived_info, 'реестры производных величин и представлений'),
    ('budget_get_view_value', budget_get_view_value, 'значение представления для носителя или None'),
    ('budget_get_hopelessness', budget_get_hopelessness, 'безнадёжности статей агента и максимум'),
    ('budget_get_declarations', budget_get_declarations, 'бюджеты, условия сброса и глубина комнаты'),
)
