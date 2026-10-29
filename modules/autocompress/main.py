# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль автоматического сжатия контекста — `autocompress` (арх `architecture_module_autocompress.md`).

Чистый триггер: тикер меряет ленты агентов двухуровневой поколенческой инвалидацией и за порогом зовёт `compress_feed`
модуля сжатия. Тулов, актов, эффекторов, публичных функций нет. `init`: состояние → настройки → подписки (рождение
агентов и корневых комнат — свой перечень агентов; загрузка снимка — сброс кеша; «все модули загружены» — проверка
модуля сжатия и запуск тикера).
Состояния в кадре снимка нет (§4): кеш производный, агенты из снимка приходят событиями рождения."""
from modules.autocompress import schema, state

ALL_MODULES_LOADED = 'all_modules_loaded_atomic'
AGENT_CREATED = 'after_kernel_create_agent_activity_atomic'
SNAPSHOT_LOADING = 'snapshot_loading_atomic'
ROOM_EVENTS = ('after_kernel_create_agent_room_atomic', 'after_kernel_create_launched_room_atomic')


def _settings(ctx):
    state.SETTINGS = schema.check(ctx.kernel_get_module_settings_atomic(schema.AutocompressSettings))


def _subscriptions(ctx):
    from kernel.events import FORM_SYNC
    from modules.autocompress.handlers import agents, lifecycle
    subscriptions = [ctx.kernel_subscribe_atomic(AGENT_CREATED, agents.on_agent_created, FORM_SYNC, 0, agents.EMITS)]
    for event in ROOM_EVENTS:
        subscriptions.append(ctx.kernel_subscribe_atomic(event, agents.on_room_created, FORM_SYNC, 0, agents.EMITS))
    subscriptions.append(ctx.kernel_subscribe_atomic(SNAPSHOT_LOADING, agents.on_snapshot_loading, FORM_SYNC, 0,
                                                     agents.EMITS))
    subscriptions.append(ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, lifecycle.on_all_modules_loaded, FORM_SYNC,
                                                     0, lifecycle.EMITS))
    state.SUBSCRIPTIONS = tuple(subscriptions)


def init(ctx):
    state.reset()
    state.CTX = ctx
    _settings(ctx)
    _subscriptions(ctx)
    return None


def unload(ctx):
    """Тикер и задачи сжатия ядро уже отменило; `STOP` — на случай ожидания, начатого после отмены."""
    state.STOP.set()
    for subscription in reversed(state.SUBSCRIPTIONS):
        ctx.kernel_unsubscribe_atomic(subscription)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None                     # кеш производный, греется лениво


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None                     # влитые агенты приходят событиями рождения с restored=True


def get_tool_i_state(ctx, capture, tool_activity):
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return None                     # тулов нет — не зовётся
