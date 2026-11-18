# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки надзора конкретного агента в GUI."""
from kernel.entities.activity import AgentActivity
from kernel.entities.identifiers import AgentActivityId, Identifier
from kernel.entities.meta import AREA_GLOBAL
from modules.idle_guard import policy, state

TAB = 'guard'
KEYS = {'policy': state.POLICY, 'inactivity_expected': state.EXPECTED}


def _agent(activity_id):
    if not isinstance(activity_id, Identifier):
        activity_id = Identifier.parse(activity_id, expected=AgentActivityId)
    activity = state.CTX.kernel_find_activity_atomic(activity_id)
    return activity if isinstance(activity, AgentActivity) else None


async def gui_activity_settings_get(activity_id, tab, context):
    activity = _agent(activity_id) if tab == TAB else None
    if activity is None:
        return {}
    own = activity.meta.find_visible(state.POLICY)[1]
    active = next((name for name, value in state.POLICIES.items() if value is policy.for_activity(activity)),
                  state.SETTINGS.policies.default)
    expected = activity.meta.find_visible(state.EXPECTED)[1] is True
    return {
        'policy': {'value': active, 'options': sorted(state.POLICIES), 'source': 'own' if isinstance(own, str)
                   and own in state.POLICIES else 'base',
                   'base': state.SETTINGS.policies.default},
        'inactivity_expected': {'value': expected},
    }


async def gui_activity_setting_get(activity_id, tab, key, context):
    return (await gui_activity_settings_get(activity_id, tab, context)).get(key)


async def gui_activity_settings_set(activity_id, tab, changes, reset, context):
    activity = _agent(activity_id) if tab == TAB else None
    out = {}
    for name, value in (changes or {}).items():
        if activity is None or name not in KEYS:
            out[name] = 'Unknown activity setting'
        elif name == 'policy' and (not isinstance(value, str) or value not in state.POLICIES):
            out[name] = 'Unknown idle guard policy'
        elif name == 'inactivity_expected' and type(value) is not bool:
            out[name] = 'Expected true or false'
        else:
            activity.meta.set(AREA_GLOBAL, KEYS[name], value)
            out[name] = None
    for name in reset or ():
        if activity is not None and name in KEYS:
            activity.meta.try_delete(AREA_GLOBAL, KEYS[name])
            out[name] = None
    return out


FUNCTIONS = (
    ('gui_activity_settings_get', gui_activity_settings_get, 'читает настройки стража агента'),
    ('gui_activity_setting_get', gui_activity_setting_get, 'читает одно поле настроек стража агента'),
    ('gui_activity_settings_set', gui_activity_settings_set, 'изменяет настройки стража агента'),
)
