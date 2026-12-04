# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль инференса — `inference` (арх `architecture_module_inference.md`, канон v26.55; ТЗ 2.2).

Лента — сцена, запрос провайдеру — её рендер; ответ — в ленту единым внутренним видом. `init`: состояние → настройки →
таблица диалектов и провайдеры → акты генерации → тулы → подписки последними. Состояния модуля в кадре снимка нет:
всё о беседе — в лентах (арх §4); функции состояния — `None`; пер-туловая тройка — рестарт (тулы идемпотентны).
"""
import os

from modules.inference import schema, state

FOLDER = os.path.dirname(__file__)                   # путь пакета абсолютный: папку модуля ядро импортирует по абсолютному пути
BEFORE_ACTIVITY_DELETED = 'before_kernel_delete_activity_atomic'
ALL_MODULES_LOADED = 'all_modules_loaded_atomic'
SNAPSHOT_LOADING = 'snapshot_loading_atomic'
SNAPSHOT_LOADED = 'snapshot_loaded_atomic'
AGENT_CREATED = ('after_kernel_create_agent_activity_atomic', 'after_kernel_create_agent_room_atomic')


def _settings(ctx):
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.InferenceSettings)


def _providers(ctx):
    from modules.inference.providers import knowledge
    from modules.inference.providers.manager import ProviderManager
    state.DIALECTS = knowledge.load_dialects(ctx, FOLDER)
    state.SAMPLING = knowledge.load_sampling(ctx, FOLDER)
    knowledge.check_sampling('[sampling] (локальные умолчания)', state.SETTINGS.sampling.local_defaults, state.SAMPLING)
    state.CARDS = knowledge.load_cards(ctx, FOLDER, state.SETTINGS, state.SAMPLING)
    from modules.inference.conversion import levels
    state.POLICY_GLOBAL, state.POLICY_PROVIDERS = levels.load_operator(ctx, state.SETTINGS)
    from modules.inference.public import gui
    state.GUI_TEMPLATE, state.GUI_TEXTS = gui.load(ctx, FOLDER)
    state.PROVIDERS = ProviderManager(state.SETTINGS, ctx)


def _acts(ctx):
    from modules.inference import acts
    for name, body, arguments, description in acts.ACTS:
        ctx.kernel_register_act_atomic(name, body, acts.CATEGORIES, arguments, acts.SYNC_CLASS, description)
    for name, body, arguments, description in acts.PRIVATE_ACTS:
        ctx.kernel_register_act_atomic(name, body, acts.RELEASE_CATEGORIES, arguments, acts.SYNC_CLASS, description,
                                       visibility='private')
    state.ACTS = tuple(name for name, *_ in acts.ACTS + acts.PRIVATE_ACTS)


def _public_functions(ctx):
    from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC
    from modules.inference.public import adjust, api, events, gui
    state.EVENTS = events.EventHub()
    names = []
    for name, function, description, function_class in api.FUNCTIONS + adjust.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, function_class)
        names.append(name)
    for name, function, description in events.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, FUNCTION_ATOMIC)
        names.append(name)
    for name, function, description in gui.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, FUNCTION_ASYNC)
        names.append(name)
    state.FUNCTIONS = tuple(names)


def _tools(ctx):
    from modules.inference.tools import diagnostics, finish_task, open_attachment
    names = []
    for descriptor, body in finish_task.TOOLS + open_attachment.TOOLS + diagnostics.TOOLS:
        ctx.kernel_register_tool_atomic(body=body, **descriptor)
        names.append(descriptor['name'])
    state.TOOLS = tuple(names)


def _subscriptions(ctx):
    from kernel.activities import MESSAGE_ADDED_EVENTS, MESSAGE_CHANGED_EVENTS
    from kernel.events import FORM_ASYNC_TASK, FORM_SYNC
    from kernel.globals import WORLD_RESUMED
    from modules.inference.handlers import feed, lifecycle, settings
    # Решение — синхронно, работа — задачей (кадр задачи рвёт стек): прямых рёбер к событиям у обработчиков нет.
    subscriptions = [ctx.kernel_subscribe_atomic(BEFORE_ACTIVITY_DELETED, lifecycle.on_activity_deleting, FORM_SYNC, 0)]
    for event in MESSAGE_ADDED_EVENTS:
        subscriptions.append(ctx.kernel_subscribe_atomic(event, feed.on_message_added, FORM_SYNC, 0))
    for event in MESSAGE_CHANGED_EVENTS:
        if event in MESSAGE_ADDED_EVENTS:
            continue                                     # «заменить или добавить» — в обоих перечнях; подписка одна
        subscriptions.append(ctx.kernel_subscribe_atomic(event, feed.on_message_changed, FORM_SYNC, 0))
    for event in AGENT_CREATED:
        subscriptions.append(ctx.kernel_subscribe_atomic(event, feed.on_agent_created, FORM_SYNC, 0))
        subscriptions.append(ctx.kernel_subscribe_atomic(event, lifecycle.on_agent_restored, FORM_SYNC, 0))
    subscriptions.append(ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, lifecycle.on_all_modules_loaded, FORM_SYNC, 0))
    subscriptions.append(ctx.kernel_subscribe_atomic(SNAPSHOT_LOADING, lifecycle.on_snapshot_loading, FORM_SYNC, 0))
    subscriptions.append(ctx.kernel_subscribe_atomic(SNAPSHOT_LOADED, lifecycle.on_snapshot_loaded, FORM_SYNC, 0))
    subscriptions.append(ctx.kernel_subscribe_atomic(WORLD_RESUMED, lifecycle.on_world_resumed, FORM_SYNC, 0))
    from kernel.modules import MODULE_SETTINGS_CHANGED
    subscriptions.append(ctx.kernel_subscribe_atomic(MODULE_SETTINGS_CHANGED, settings.on_settings_changed, FORM_SYNC, 0))
    subscriptions.append(ctx.kernel_subscribe_atomic(MODULE_SETTINGS_CHANGED, settings.activate_providers, FORM_ASYNC_TASK, 0))
    state.SUBSCRIPTIONS = tuple(subscriptions)


def init(ctx):
    state.reset()
    state.CTX = ctx
    _settings(ctx)
    _providers(ctx)
    _acts(ctx)
    _public_functions(ctx)
    _tools(ctx)
    _subscriptions(ctx)
    return None


async def prepare_unload_async(ctx):
    """Подготовка к выгрузке (арх 060): акты модуля ещё живы — идущие генерации отменяются и дожидаются, их `finally`
    закрывает поток завершающим актом (навык `acts` §3: завершающие акты при выгрузке гарантирует модуль). Новых
    генераций гейт уже не ставит; затем закрывается пул соединений. Срок подготовки держит ядро; не уложились — `unload`
    ставит М-5 оставшимся."""
    import asyncio
    state.CLOSING.set(1)
    entries = state.TASKS.snapshot()
    handles = [handle for _agent, (_control, handle) in entries]
    for _agent, (control, handle) in entries:
        control.request_stop(handle)
    failure = None
    for handle in handles:
        try:
            await handle.result_async(lambda: state.CTX is ctx)
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise                                    # отменили саму подготовку (срок ядра) — не глотать
        except Exception as error:                       # упавшая генерация — не повод бросить закрытие остальных
            failure = failure or error
    from modules.inference.acts import RELEASE_ACT
    await ctx.kernel_get_act_atomic(RELEASE_ACT).run_async()   # пул соединений — после генераций, они его пополняют
    if failure is not None:
        raise failure
    return None


def unload(ctx):
    """Снятие в обратном порядке: подписки → идущие генерации (М-5 у открытых ответов, отмена задач и сторожа) → тулы →
    публичные функции → акты."""
    from kernel.entities.meta import AREA_SEMILOCAL
    from modules.inference.pipeline.answer import INTERRUPTED_KEY, TOKEN_RECEIVING_KEY, USAGE_KEY
    for subscription in reversed(state.SUBSCRIPTIONS):
        ctx.kernel_unsubscribe_atomic(subscription)
    for agent_id, record in state.STREAMS.snapshot():
        if record.message_id is None or not ctx.kernel_activity_exists_atomic(agent_id):
            continue
        message = ctx.kernel_get_message_atomic(agent_id, record.message_id)
        if not message.chunk_count_non_atomic():
            ctx.kernel_remove_message_atomic(agent_id, record.message_id)   # ни одной порции — следов нет
            continue
        message.meta.set_many(AREA_SEMILOCAL, [(TOKEN_RECEIVING_KEY, False), (USAGE_KEY, {'interrupted_by': 'unload'}),
                                               (INTERRUPTED_KEY, True)])
    for _agent, (control, handle) in state.TASKS.snapshot():
        control.request_stop(handle)
    if state.WATCHDOG is not None:
        state.WATCHDOG.cancel()
    for name in reversed(state.TOOLS):
        ctx.kernel_delete_tool_atomic(name)
    for name in reversed(state.FUNCTIONS):
        ctx.kernel_unregister_public_function_atomic(name)
    for name in reversed(state.ACTS):
        ctx.kernel_delete_act_atomic(name)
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
    """Все пять тулов — рестарт: тело заново с теми же аргументами (идемпотентны, арх §7)."""
    from modules.inference.tools import diagnostics, finish_task, open_attachment
    bodies = {descriptor['name']: body for descriptor, body in
              finish_task.TOOLS + open_attachment.TOOLS + diagnostics.TOOLS}
    body = bodies[tool_activity.tool_name]
    arguments = dict(tool_activity.arguments)

    async def restarted():
        return await body(**arguments)
    return restarted
