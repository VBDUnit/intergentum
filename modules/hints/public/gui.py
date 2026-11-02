# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Договор с GUI (арх GUI §8; арх hints §8 «Вклад в интерфейс»): вкладка «Напоминания» агента. Значение — декларации,
действующие на агента; свои (в его ленте) правятся: новые строки — постановка, изменённые — замена содержимого того
же сообщения, пропавшие — снятие. Унаследованные от предков — только чтение (их правят на предке). Оператору кэпа нет:
публичные функции модуля, не тулы."""
from kernel.entities.activity import AgentActivity
from kernel.entities.identifiers import Identifier
from modules.hints import prose, state
from modules.hints.public import api

TAB = 'hints'
KEY = 'declarations'


def _agent(activity_id):
    found = state.CTX.kernel_find_activity_atomic(
        activity_id if isinstance(activity_id, Identifier) else Identifier.parse(str(activity_id)))
    return found if isinstance(found, AgentActivity) else None


def _rows(agent):
    out = []
    for entry in api.hints_list_declarations(agent.id):
        origin = 'own' if entry['own'] else f'inherited from {entry["feed"]}'
        if entry['own'] and entry['by'] and entry['by'] != agent.id.value:
            origin = f'set by {entry["by"]}'
        out.append({'id': entry['id'], 'text': entry['text'], 'every': entry['every'], 'scope': entry['scope'],
                    'times': entry['times'] or 0, 'origin': origin, 'readonly': not entry['own']})
    return out


async def gui_activity_settings_get(activity_id, tab, context):
    if tab != TAB:
        return {}
    agent = _agent(activity_id)
    if agent is None:
        return {KEY: {'value': [], 'readonly': True, 'note': 'reminders are for agents'}}
    return {KEY: {'value': _rows(agent)}}


async def gui_activity_setting_get(activity_id, tab, key, context):
    return (await gui_activity_settings_get(activity_id, tab, context)).get(key)


def _apply(agent, rows):
    own = {row['id']: row for row in _rows(agent) if not row['readonly']}
    seen = set()
    for row in rows:
        times = int(row.get('times') or 0) or None
        every = str(row.get('every') or '').strip()
        scope = row.get('scope') or prose.SCOPE_ME
        text = str(row.get('text') or '').strip()
        identifier = row.get('id') or ''
        if identifier in own:
            seen.add(identifier)
            old = own[identifier]
            if (old['text'], old['every'], old['scope'], old['times'] or 0) != (text, every, scope, times or 0):
                api.hints_update_declaration(agent.id, identifier, text, every, scope, times)
        elif not identifier:
            api.hints_add_declaration(agent.id, text, every, scope, times)
    for identifier in own:
        if identifier not in seen:
            api.hints_remove_declaration(agent.id, identifier)


async def gui_activity_settings_set(activity_id, tab, changes, reset, context):
    agent = _agent(activity_id)
    out = {}
    for key, value in dict(changes or {}).items():
        if tab != TAB or key != KEY or agent is None:
            out[key] = 'read only'
            continue
        try:
            _apply(agent, list(value or ()))
            out[key] = None
        except api.DeclarationError as error:
            out[key] = str(error)
    for key in reset or ():
        if tab == TAB and key == KEY and agent is not None:
            _apply(agent, [])
            out[key] = None
    return out


FUNCTIONS = (
    ('gui_activity_settings_get', gui_activity_settings_get, 'вкладка «Напоминания»: значения'),
    ('gui_activity_setting_get', gui_activity_setting_get, 'вкладка «Напоминания»: одно значение'),
    ('gui_activity_settings_set', gui_activity_settings_set, 'вкладка «Напоминания»: записать свои декларации'),
)
