# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль защиты агентов от зацикливаний — `loop_guard` (арх `architecture_module_loop_guard.md`; ТЗ
`TZ_loop_guard_12_11`, этап 1).

Детекторы смотрят поток генерации и ленты агентов, поймав точный повтор — политика выбирает такт лестницы, задача
лечит: обрыв, сверло повтора, сдвиг выборки, пломба, остановка. `init`: состояние → настройки → тексты и политики →
публичные функции → подписки последними. Тулов, актов, эффекторов, утверждений нет (арх §7–§11). Состояния в снимке
нет (арх §4): функции состояния — `None`, `restore_state` — ничего (память надзора строится заново, лениво)."""
import os

from modules.loop_guard import schema, state

FOLDER = os.path.dirname(__file__)
BEFORE_ACTIVITY_DELETED = 'before_kernel_delete_activity_atomic'
SNAPSHOT_LOADING = 'snapshot_loading_atomic'
SETTINGS_CHANGED = 'module_settings_changed_atomic'
#: Политика сжатия «против петель» для пересборки ленты (передаётся модулю сжатия структурой).
ANTI_LOOP_FILE = os.path.join('rebuild', 'anti_loop.yaml')


def _settings(ctx):
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.LoopGuardSettings)


def _texts_and_policies(ctx):
    from kernel.acts import names as act_names
    from modules.loop_guard import markers, policy, texts
    from modules.loop_guard.treatments import fill
    state.TEXTS = texts.load(ctx, FOLDER)
    state.MARKERS = markers.load(ctx, FOLDER)
    state.CATS, state.CATS_WITH_WORKSPACE_SEED = fill.cats(ctx, FOLDER)
    read = ctx.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME)
    state.ANTI_LOOP = ctx.kernel_load_yaml_non_atomic(read.run(os.path.join(FOLDER, ANTI_LOOP_FILE)).value
                                                      .decode('utf-8'))
    state.POLICIES = policy.load(ctx, FOLDER, state.SETTINGS.policies.default)


def _public_functions(ctx):
    from kernel.modules.model import FUNCTION_ASYNC
    from modules.loop_guard.public import api
    for name, function, description in api.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, FUNCTION_ASYNC)


def _subscriptions(ctx):
    from kernel.activities.manager import MESSAGE_ADDED_EVENTS, MESSAGE_CHANGED_EVENTS
    from kernel.events import FORM_SYNC
    from modules.loop_guard.handlers import feed, lifecycle
    subscriptions = [ctx.kernel_subscribe_atomic(event, feed.on_message_added, FORM_SYNC, 0)
                     for event in MESSAGE_ADDED_EVENTS]
    subscriptions += [ctx.kernel_subscribe_atomic(event, feed.on_message_changed, FORM_SYNC, 0)
                      for event in MESSAGE_CHANGED_EVENTS]
    subscriptions.append(ctx.kernel_subscribe_atomic(BEFORE_ACTIVITY_DELETED, lifecycle.on_activity_deleting,
                                                     FORM_SYNC, 0))
    subscriptions.append(ctx.kernel_subscribe_atomic(SNAPSHOT_LOADING, lifecycle.on_snapshot_loading, FORM_SYNC, 0))
    subscriptions.append(ctx.kernel_subscribe_atomic(SETTINGS_CHANGED, lifecycle.on_settings_changed, FORM_SYNC, 0))
    state.SUBSCRIPTIONS = tuple(subscriptions)


def init(ctx):
    state.reset()
    state.CTX = ctx
    _settings(ctx)
    _texts_and_policies(ctx)
    _public_functions(ctx)
    _subscriptions(ctx)
    return None


def unload(ctx):
    from modules.loop_guard.public import api
    for subscription in reversed(state.SUBSCRIPTIONS):
        ctx.kernel_unsubscribe_atomic(subscription)
    for name, _function, _description in reversed(api.FUNCTIONS):
        ctx.kernel_unregister_public_function_atomic(name)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return None                                          # тулов нет (арх §7): тройка не зовётся
