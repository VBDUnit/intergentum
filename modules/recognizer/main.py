# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль распознавания вызовов тулов — `recognizer` (арх `architecture_module_recognizer.md`; ТЗ 2.3).

Первая половина эмерджентного вызова тула: нашёл вызов в тексте → под тем же замком поставил ответ (слот или
заполненный отказ) → права → инструментальная активность. `init`: состояние → настройки → детектор и алгоритм
оценки → утверждения → публичные функции → тулы каталога → подписки последними; `unload` — обратно.
В снимке сохраняются сведения для исторического подбора адресатов. Тулы каталога — контракт РЕСТАРТ."""
from modules.recognizer import schema, state

#: Приоритет обработчиков ленты (ТЗ §2.3, вердикт Р7): первым из синхронных — напечатанный вызов приходит в ленту с
#: настоящими секретами, и заглушить их надо раньше, чем кто-либо (проекция ленты в stdout) скопирует текст.
PRIORITY = 1992
META_CHANGED = 'after_kernel_change_message_meta_atomic'
RESTORING = 'tool_activity_restoring_atomic'
BEFORE_ACTIVITY_DELETED = 'before_kernel_delete_activity_atomic'
TOOL_CREATED = 'after_kernel_create_tool_activity_atomic'
#: Что порождают обработчики ленты (выписанная цепочка — докстринг `handlers/feed.py`).
EMITS = ('before_kernel_insert_message_after_atomic', 'after_kernel_insert_message_after_atomic',
         'before_kernel_replace_message_content_atomic', 'after_kernel_replace_message_content_atomic',
         'before_kernel_create_tool_activity_atomic', 'after_kernel_create_tool_activity_atomic',
         'before_kernel_append_chunk_atomic', 'after_kernel_append_chunk_atomic',
         'before_kernel_change_message_meta_atomic', 'after_kernel_change_message_meta_atomic',
         'before_kernel_add_message_atomic', 'after_kernel_add_message_atomic')


def _settings(ctx):
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.RecognizerSettings)


def _texts(ctx):
    from modules.recognizer import texts
    texts.load(ctx)


def _detector():
    from modules.recognizer.detector.core import Detector
    detector = state.SETTINGS.detector
    state.DETECTOR = Detector(detector.localizers, state.SETTINGS.zones.thinking, detector.normalizations,
                              max_steps_per_region=detector.max_steps_per_region,
                              max_steps_per_message=detector.max_steps_per_message, max_nesting=detector.max_nesting)


def _scoring():
    from modules.recognizer.scoring.algorithm import FastCallScorer
    from modules.recognizer.scoring.outcome import SILENCE_LETTER, Plane, PlaneError
    state.SCORER = FastCallScorer(state.SETTINGS.detector.penalties)
    outcome = state.SETTINGS.outcome
    if any(SILENCE_LETTER in row for row in outcome.named):
        raise PlaneError(f'[outcome].named: буква «{SILENCE_LETTER}» не допускается — вызов по строке «tool: имя» '
                         f'не молчит (ТЗ контракта вызова §2.1)')
    state.PLANES = (Plane(outcome.marked, '[outcome].marked'), Plane(outcome.unmarked, '[outcome].unmarked'),
                    Plane(outcome.named, '[outcome].named'))


def _assertions(ctx):
    from modules.recognizer.assertions import message, text
    entries = message.ASSERTIONS + text.ASSERTIONS
    state.ASSERTIONS = tuple(name for name, *_ in entries)
    for name, body, schema_, sync_allowed, description, prose in entries:
        ctx.kernel_register_assertion_atomic(name, body, schema_, sync_allowed, description, prose=prose)


def _public_functions(ctx):
    from modules.recognizer.public import api
    state.PUBLIC = tuple(name for name, *_ in api.FUNCTIONS)
    for name, function, function_class, description in api.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, function_class)


def _tools(ctx):
    from modules.recognizer.tools import catalog, reference
    names = []
    for descriptor, body in catalog.descriptors() + reference.descriptors():
        info = ctx.kernel_register_tool_atomic(body=body, **descriptor)
        names.append(info.name)
    state.TOOLS = tuple(names)


def _subscriptions(ctx):
    from kernel.activities import MESSAGE_ADDED_EVENTS, MESSAGE_CHANGED_EVENTS
    from kernel.events import FORM_SYNC
    from kernel.modules.model import MODULE_UNLOADING
    from kernel.snapshots import SNAPSHOT_LOADED, SNAPSHOT_LOADING
    from modules.recognizer.handlers import feed, interrupt, restore, paths
    subscriptions = [ctx.kernel_subscribe_atomic(event, feed.on_message_added, FORM_SYNC, PRIORITY, emits=EMITS)
                     for event in MESSAGE_ADDED_EVENTS]
    subscriptions.append(ctx.kernel_subscribe_atomic(META_CHANGED, feed.on_message_meta_changed, FORM_SYNC, PRIORITY,
                                                     emits=EMITS))
    subscriptions.append(ctx.kernel_subscribe_atomic(RESTORING, restore.on_tool_restoring, FORM_SYNC))
    # Прерывание тула чужим сообщением (канон v26.100): записи — за жизнью активностей и вливанием снимка.
    subscriptions.append(ctx.kernel_subscribe_atomic(BEFORE_ACTIVITY_DELETED, interrupt.on_activity_deleting, FORM_SYNC))
    subscriptions.append(ctx.kernel_subscribe_atomic(TOOL_CREATED, interrupt.on_tool_created, FORM_SYNC))
    subscriptions.append(ctx.kernel_subscribe_atomic(SNAPSHOT_LOADING, interrupt.on_snapshot_loading, FORM_SYNC))
    subscriptions.append(ctx.kernel_subscribe_atomic(SNAPSHOT_LOADED, interrupt.on_snapshot_loaded, FORM_SYNC))
    subscriptions.extend(ctx.kernel_subscribe_atomic(event, paths.on_feed_changed, FORM_SYNC, PRIORITY, emits=EMITS)
                         for event in MESSAGE_CHANGED_EVENTS if event not in MESSAGE_ADDED_EVENTS and event != META_CHANGED)
    subscriptions.append(ctx.kernel_subscribe_atomic(TOOL_CREATED, paths.on_tool_created, FORM_SYNC))
    subscriptions.append(ctx.kernel_subscribe_atomic(BEFORE_ACTIVITY_DELETED, paths.on_activity_deleting, FORM_SYNC))
    subscriptions.append(ctx.kernel_subscribe_atomic(SNAPSHOT_LOADING, paths.on_snapshot_loading, FORM_SYNC))
    subscriptions.append(ctx.kernel_subscribe_atomic(SNAPSHOT_LOADED, paths.on_snapshot_loaded, FORM_SYNC, emits=EMITS))
    subscriptions.append(ctx.kernel_subscribe_atomic(MODULE_UNLOADING, paths.on_module_unloading, FORM_SYNC, emits=EMITS))
    state.SUBSCRIPTIONS = tuple(subscriptions)


def init(ctx):
    state.reset()
    state.CTX = ctx
    _settings(ctx)
    _texts(ctx)
    _detector()
    _scoring()
    _assertions(ctx)
    _public_functions(ctx)
    _tools(ctx)
    _subscriptions(ctx)
    return None


def unload(ctx):
    from kernel.tools import ToolInUseError
    for subscription in state.SUBSCRIPTIONS:
        ctx.kernel_unsubscribe_atomic(subscription)
    for name in state.TOOLS:
        try:
            ctx.kernel_delete_tool_atomic(name)
        except ToolInUseError:
            pass                                         # живая порождённая активность: остаток снимет ядро по журналу
    for name in state.PUBLIC:
        ctx.kernel_unregister_public_function_atomic(name)
    for name in state.ASSERTIONS:
        ctx.kernel_delete_assertion_atomic(name)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    from modules.recognizer.rights import history

    return history.capture(ctx)


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    from modules.recognizer.rights import history

    current = history.capture(ctx)
    previous = prev_p_list[-1] if prev_p_list else prev_i
    return None if current == previous else current


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    from modules.recognizer.tools import catalog
    return catalog.restart_body(tool_activity)
