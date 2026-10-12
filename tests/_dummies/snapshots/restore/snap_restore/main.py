# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль-восстановитель (ТЗ 1.15 §3 «1.15в»): состояние — счётчик в I и добавки в P, `restore_state` складывает их;
пер-туловая тройка — состояние тула в I, восстановление тела по паттернам: `snap_hold` и `snap_timed` (таймаут
60 с — для счётчиков) — продолжение, `snap_secret`
— обрыв (секрет в записи заглушкой — рестарт невозможен), `snap_checked` — функция-проверка заново через подмену
нагрузки события «восстанавливается инструментальная активность». Подписки на события загрузки — в журнал."""


def init(ctx):
    from kernel.events import FORM_SYNC
    from modules.snap_restore import state
    from modules.snap_restore.tools import bodies
    state.CTX = ctx
    state.reset()
    ctx.kernel_register_tool_atomic('snap_hold', bodies.hold, bodies.HOLD_DESCRIPTION, (), default_timeout=0)
    ctx.kernel_register_tool_atomic('snap_secret', bodies.secret, bodies.SECRET_DESCRIPTION, bodies.SECRET_ARGUMENTS,
                                    default_timeout=0)
    ctx.kernel_register_tool_atomic('snap_checked', bodies.checked, bodies.CHECKED_DESCRIPTION, (), default_timeout=0)
    ctx.kernel_register_tool_atomic('snap_timed', bodies.hold, bodies.HOLD_DESCRIPTION, (), default_timeout=60)
    ctx.kernel_subscribe_atomic('tool_activity_restoring_atomic', on_restoring, FORM_SYNC)
    ctx.kernel_subscribe_atomic('snapshot_loading_atomic', on_loading, FORM_SYNC)
    ctx.kernel_subscribe_atomic('snapshot_loaded_atomic', on_loaded, FORM_SYNC)
    for name in ('kernel_create_agent_activity_atomic', 'kernel_create_tool_activity_atomic',
                 'kernel_create_tool_room_atomic', 'kernel_create_agent_room_atomic'):
        ctx.kernel_subscribe_atomic('after_' + name, on_created, FORM_SYNC)
    return None


def unload(ctx):
    return None


def get_i_state(ctx, capture, tool_activities):
    from modules.snap_restore import state
    return {'count': state.COUNT, 'log': tuple(state.LOG)}


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    from modules.snap_restore import state
    seen = (prev_i or {}).get('count', 0) + sum(p['delta'] for p in prev_p_list)
    delta = state.COUNT - seen
    return None if delta == 0 else {'delta': delta}


def restore_state(ctx, i_state, p_state_list, load_params):
    from kernel.atomic import in_atomic_operation
    from modules.snap_restore import state
    state.RESTORE_CALLS.append((i_state, tuple(p_state_list), load_params, in_atomic_operation(),
                                ctx.kernel_is_snapshot_loading_atomic()))
    if i_state is not None:
        state.COUNT = i_state['count'] + sum(p['delta'] for p in p_state_list)
        state.LOG[:] = list(i_state['log'])
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    from modules.snap_restore import state
    return state.TOOL_I_VALUE


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    from kernel.atomic import in_atomic_operation
    from modules.snap_restore import state
    from modules.snap_restore.tools import bodies
    state.TOOL_RESTORE_CALLS.append((tool_activity.id, tool_activity.tool_name, i_state, tuple(p_states),
                                     in_atomic_operation(), ctx.kernel_is_snapshot_loading_atomic()))
    if state.BODY_OVERRIDE is not None:
        return state.BODY_OVERRIDE
    if tool_activity.tool_name == 'snap_secret':
        return bodies.abort
    if tool_activity.tool_name == 'snap_checked':
        return bodies.restart_checked
    return bodies.continue_hold


# --- обработчики событий ---

def on_restoring(payload):
    from kernel.events import HandlerResult
    from modules.snap_restore import state
    from modules.snap_restore.tools import bodies
    if state.GIVE_CHECK and payload.tool_name == 'snap_checked':
        return HandlerResult.substitute(launch_check=bodies.allow_launch)
    return None


def on_loading(payload):
    from modules.snap_restore import state
    state.LOADING.append((payload, state.CTX.kernel_is_snapshot_loading_atomic()))
    return None


def on_loaded(payload):
    from modules.snap_restore import state
    state.LOADED.append((payload, state.CTX.kernel_is_snapshot_loading_atomic()))
    return None


def on_created(payload):
    """Корневая рождается в событии своей комнаты (поле `root_activity_id`), отдельного события у неё нет."""
    from modules.snap_restore import state
    loading = state.CTX.kernel_is_snapshot_loading_atomic()
    state.CREATED.append((payload.activity_id, payload.restored, loading))
    if payload.root_activity_id is not None:
        state.CREATED.append((payload.root_activity_id, payload.restored, loading))
    return None
