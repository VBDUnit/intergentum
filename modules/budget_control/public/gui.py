# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Договор с GUI (арх GUI §8): вкладка «Бюджеты» комнаты (`budget` — статьи правятся: воля пишется глобальными
ключами `budget.*` меты комнаты) и вкладка агента (`budget_pressure` — только чтение: что давит, кто держит,
безнадёжность). Бессмысленная статья (деньги без производной, голая на нескладываемой единице, представление) —
текст ошибки в ответе записи, ключи не тронуты."""
from kernel.entities.activity import AgentActivity, RoomActivity
from kernel.entities.identifiers import Identifier
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from modules.budget_control import accounting, articles, state

ROOM_TAB = 'budget'
AGENT_TAB = 'budget_pressure'
BUDGETS = 'budgets'
PRESSURE = 'pressure'


def _activity(activity_id):
    return state.CTX.kernel_find_activity_atomic(
        activity_id if isinstance(activity_id, Identifier) else Identifier.parse(str(activity_id)))


def _rows(room):
    out = []
    for article, budget in sorted(articles.declared(room).items()):
        provider, unit = articles.split(article)
        found, since = room.meta.try_get(AREA_SEMILOCAL, f'{accounting.RESET_AT}{article}')
        reset = articles.option(room, article, '.reset')
        through = articles.option(room, article, '.reset_through')
        out.append({'article': article, 'provider': provider or '', 'unit': unit, 'limit': budget,
                    'reset': reset if isinstance(reset, str) else '', 'through': bool(through),
                    'spent': articles.spent(room, article),
                    'since': since.isoformat() if found and hasattr(since, 'isoformat') else ''})
    return out


def _pressure(agent):
    ctx = state.CTX
    out = []
    for article, (holder, budget) in sorted(articles.ladder(ctx, agent).items()):
        reason = articles.dead_reason(article)
        spent = articles.spent(holder, article)
        out.append({'article': article, 'holder': holder.id.value, 'limit': budget, 'spent': spent,
                    'hopelessness': round(spent / budget, 4) if budget > 0 and reason is None else None,
                    'dead': reason or ''})
    return out


async def gui_activity_settings_get(activity_id, tab, context):
    activity = _activity(activity_id)
    if tab == ROOM_TAB:
        if not isinstance(activity, RoomActivity):
            return {BUDGETS: {'value': [], 'readonly': True, 'note': 'budgets live on rooms'}}
        return {BUDGETS: {'value': _rows(activity)}}
    if tab == AGENT_TAB:
        if not isinstance(activity, AgentActivity):
            return {PRESSURE: {'value': [], 'readonly': True}}
        return {PRESSURE: {'value': _pressure(activity), 'readonly': True}}
    return {}


async def gui_activity_setting_get(activity_id, tab, key, context):
    return (await gui_activity_settings_get(activity_id, tab, context)).get(key)


def _article(row):
    provider = (row.get('provider') or '').strip()
    unit = (row.get('unit') or '').strip()
    return f'{accounting.safe(provider)}.{unit}' if provider else unit


def _write(room, rows):
    """Новый набор статей комнаты → ошибка текстом или `None` (тогда ключи записаны)."""
    wanted = {}
    for row in rows:
        article = _article(row)
        reason = articles.dead_reason(article)
        if reason is not None:
            return f'{article}: {reason}'
        limit = row.get('limit')
        if isinstance(limit, bool) or not isinstance(limit, (int, float)) or limit <= 0:
            return f'{article}: the limit is a number above zero'
        wanted[article] = row
    current = articles.declared(room)
    for article in current:
        if article not in wanted:
            for suffix in ('', '.reset', '.reset_through'):
                room.meta.try_delete(AREA_GLOBAL, f'{articles.PREFIX}{article}{suffix}')
    for article, row in wanted.items():
        room.meta.set(AREA_GLOBAL, f'{articles.PREFIX}{article}', float(row['limit']))
        reset = (row.get('reset') or '').strip()
        if reset:
            room.meta.set(AREA_GLOBAL, f'{articles.PREFIX}{article}.reset', reset)
        else:
            room.meta.try_delete(AREA_GLOBAL, f'{articles.PREFIX}{article}.reset')
        room.meta.set(AREA_GLOBAL, f'{articles.PREFIX}{article}.reset_through', bool(row.get('through')))
    return None


async def gui_activity_settings_set(activity_id, tab, changes, reset, context):
    activity = _activity(activity_id)
    out = {}
    if tab != ROOM_TAB or not isinstance(activity, RoomActivity):
        return {key: 'read only' for key in dict(changes or {})}
    for key, value in dict(changes or {}).items():
        out[key] = _write(activity, list(value or ())) if key == BUDGETS else 'read only'
    for key in reset or ():
        if key == BUDGETS:
            out[key] = _write(activity, [])
    return out


FUNCTIONS = (
    ('gui_activity_settings_get', gui_activity_settings_get, 'вкладки «Бюджеты» комнаты и агента: значения'),
    ('gui_activity_setting_get', gui_activity_setting_get, 'вкладки «Бюджеты»: одно значение'),
    ('gui_activity_settings_set', gui_activity_settings_set, 'вкладка «Бюджеты» комнаты: записать статьи'),
)
