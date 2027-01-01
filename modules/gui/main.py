# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль пользовательского интерфейса — `gui` (арх `architecture_module_gui.md`, канон v26.70).

Протокол восьми функций, настройки, акты GUI, тул `launch_gui` (бекенд — класс сервера в
`server/`, тело тула — тонкая обвязка в `tools/`). Публичные функции, скан `.gui` всех модулей и подписки придут
следующими этапами — каждый своей функцией-шагом в порядке `init` навыка `modules` §5.

`init`: состояние → транспорт есть (модуль `net`) → настройки → акты → публичные функции (свой договор вкладок и
меню) → тулы → подписки (скан `.gui` всех модулей по «все модули загружены»; свои настройки на ходу). Состояния модуля в кадре пока нет: реестр
просмотрщиков (единственная кухня модуля для снимка, арх §4) появится с ними; пер-туловая тройка — `snapshot.py`.
"""
from modules.gui import schema, state

#: Модуль-поставщик транспорта — жёсткая зависимость (арх gui §3): акты `net.http_server.*`.
NET = 'net'


class GuiTransportMissingError(RuntimeError):
    """Модуля `net` нет — интерфейсу не на чем слушать сеть (арх gui §4: нет net → `init` отказывает)."""


def _transport(ctx):
    if not ctx.kernel_module_exists_atomic(NET):
        raise GuiTransportMissingError('модуль gui: нет модуля «net» — транспорт интерфейса (акты net.http_server.*) '
                                       'взять не у кого; загрузите модуль net')


def _settings(ctx):
    state.SETTINGS = schema.check(ctx.kernel_get_module_settings_atomic(schema.GuiSettings))


def _acts(ctx):
    from modules.gui import acts
    for name, body, categories, arguments, sync, description, visibility in acts.ACTS:
        ctx.kernel_register_act_atomic(name, body, categories, arguments, sync, description, visibility=visibility)
    state.ACTS = tuple(name for name, *_ in acts.ACTS)


def _public_functions(ctx):
    from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
    from modules.gui.public import descriptions, own, viewers
    for name, function, description in own.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, FUNCTION_ASYNC)
    for name, function, description in viewers.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, FUNCTION_ATOMIC)
    for name, function, description in descriptions.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, FUNCTION_NON_ATOMIC)
    state.FUNCTIONS = tuple(name for name, *_ in own.FUNCTIONS + viewers.FUNCTIONS + descriptions.FUNCTIONS)


def _assertions(ctx):
    """Утверждения GUI регистрируются до тулов: ограничения аргументов в правах ссылаются на них."""
    from modules.gui.assertions import ask_variants, user_confirmed
    descriptors = (*user_confirmed.ASSERTIONS, ask_variants.DESCRIPTOR)
    for descriptor in descriptors:
        ctx.kernel_register_assertion_atomic(**descriptor)
    state.ASSERTIONS = tuple(descriptor['name'] for descriptor in descriptors)


def _tools(ctx):
    from modules.gui.tools import ask_user, launch_gui, set_attention, set_my_name
    tools = launch_gui.TOOLS + ask_user.TOOLS + set_attention.TOOLS + set_my_name.TOOLS
    for name, descriptor, body in tools:
        ctx.kernel_register_tool_non_atomic(body=body, **descriptor(state.SETTINGS))
    state.TOOLS = tuple(name for name, *_ in tools)


#: События ядра для связей (производные операций — арх gui, «Подписки»).
TOOL_ACTIVITY_CREATED = 'after_kernel_create_tool_activity_atomic'
ACTIVITY_DELETED = 'after_kernel_delete_activity_atomic'
ROOM_DELETED = 'after_kernel_delete_room_long_atomic'
AGENT_CREATED = 'after_kernel_create_agent_activity_atomic'
#: Рождение комнаты (своей, из снимка, по заказу) — кеш жителей зоны собирается заново (`server/zone.py`).
ROOM_CREATED = ('after_kernel_create_agent_room_atomic', 'after_kernel_create_tool_room_atomic',
                'after_kernel_create_launched_room_atomic')


def _subscriptions(ctx):
    from kernel.activities import MESSAGE_ADDED_EVENTS, MESSAGE_CHANGED_EVENTS
    from kernel.events import FORM_ASYNC_TASK, FORM_SYNC
    from kernel.modules import ALL_MODULES_LOADED, MODULE_SETTINGS_CHANGED
    from kernel.snapshots import SNAPSHOT_LOADED, SNAPSHOT_LOADING
    from modules.gui.handlers import ask, attachments, caption, confirm, content, contributions, links, reseat, settings
    state.SUBSCRIPTIONS = (
        *(ctx.kernel_subscribe_atomic(event, content.on_effectors_changed, FORM_SYNC) for event in
          ('after_kernel_register_effector_atomic', 'after_kernel_delete_effector_atomic',
           'after_kernel_delete_effector_async')),
        ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, contributions.on_all_modules_loaded, FORM_ASYNC_TASK),
        ctx.kernel_subscribe_atomic(MODULE_SETTINGS_CHANGED, settings.on_settings_changed, FORM_ASYNC_TASK),
        ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, settings.subscribe_catalogs, FORM_ASYNC_TASK),
        ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, links.on_all_modules_loaded, FORM_ASYNC_TASK),
        ctx.kernel_subscribe_atomic(SNAPSHOT_LOADED, links.on_rebuild, FORM_ASYNC_TASK),
        ctx.kernel_subscribe_atomic(SNAPSHOT_LOADING, reseat.on_snapshot_loading, FORM_SYNC),
        ctx.kernel_subscribe_atomic(SNAPSHOT_LOADED, reseat.on_snapshot_loaded, FORM_SYNC),
        ctx.kernel_subscribe_atomic(SNAPSHOT_LOADED, confirm.on_snapshot_loaded, FORM_SYNC),
        ctx.kernel_subscribe_atomic(TOOL_ACTIVITY_CREATED, links.on_tool_activity_created, FORM_ASYNC_TASK),
        ctx.kernel_subscribe_atomic(ACTIVITY_DELETED, links.on_activity_deleted, FORM_ASYNC_TASK),
        ctx.kernel_subscribe_atomic(ROOM_DELETED, links.on_room_deleted, FORM_ASYNC_TASK),
        ctx.kernel_subscribe_atomic(AGENT_CREATED, links.on_agent_created, FORM_ASYNC_TASK),
        *(ctx.kernel_subscribe_atomic(event, links.on_room_created, FORM_ASYNC_TASK) for event in ROOM_CREATED),
        ctx.kernel_subscribe_atomic(caption.EVENT, caption.on_activity_meta_changed, FORM_SYNC),
        *(ctx.kernel_subscribe_atomic(event, ask.on_message_added, FORM_SYNC, 0) for event in MESSAGE_ADDED_EVENTS),
        *(ctx.kernel_subscribe_atomic(event, attachments.on_feed_event, FORM_SYNC, 0)
          for event in dict.fromkeys(MESSAGE_ADDED_EVENTS + MESSAGE_CHANGED_EVENTS)))


def init(ctx):
    state.reset()
    state.CTX = ctx
    _transport(ctx)
    _settings(ctx)
    _acts(ctx)
    _public_functions(ctx)
    _assertions(ctx)
    _tools(ctx)
    _subscriptions(ctx)
    return None


def unload(ctx):
    """Снятие в обратном порядке регистрации: подписки → тулы (живые исполнения ядро остановило до `unload`) →
    утверждения → публичные функции → акты."""
    from modules.gui.handlers import contributions, links, settings
    links.unsubscribe_grants(ctx)
    contributions.unsubscribe_palettes(ctx)
    settings.unsubscribe_catalogs(ctx)
    for subscription in reversed(state.SUBSCRIPTIONS):
        ctx.kernel_unsubscribe_atomic(subscription)
    for name in reversed(state.TOOLS):
        ctx.kernel_delete_tool_atomic(name)
    for name in reversed(state.ASSERTIONS):
        ctx.kernel_delete_assertion_atomic(name)
    for name in reversed(state.FUNCTIONS):
        ctx.kernel_unregister_public_function_atomic(name)
    for name in reversed(state.ACTS):
        ctx.kernel_delete_act_atomic(name)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    """Реестр просмотрщиков — кухня модуля, невосстановимая наблюдением (арх gui §4); журнал действий человека в окне
    (`journal.py`) — последние нажатия, чтобы трасса их видела."""
    from modules.gui import journal
    from modules.gui.public import viewers
    value = viewers.i_state()
    clicks = journal.entries()
    if clicks:
        value[journal.KEY] = clicks
    return value if value['viewers'] or clicks else None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    """Новые нажатия после последнего кадра этого контекста захвата; реестр просмотрщиков по ходу не меняется."""
    from modules.gui import journal
    clicks = journal.entries(journal.last_seq(prev_i, prev_p_list))
    return {journal.KEY: clicks} if clicks else None


def restore_state(ctx, i_state, p_state_list, load_params):
    """Реестр просмотрщиков — из I, если он там был; журнал действий не восстанавливается: это след, не состояние."""
    from modules.gui.public import viewers
    viewers.restore(i_state if isinstance(i_state, dict) and i_state.get('viewers') else None)
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    from modules.gui import snapshot
    return snapshot.tool_i_state(ctx, capture, tool_activity)


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    from modules.gui import snapshot
    return snapshot.tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list)


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    from modules.gui import snapshot
    return snapshot.tool_restore_body(ctx, tool_activity, i_state, p_states, load_params)
