# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль записи, перемотки и отладки — `recorder` (ТЗ `TZ_module_recorder`, урезанная версия канона
`architecture_module_recorder.md`).

Пишет мир кадрами контекста захвата в `<рабочая папка>/recordings/<слово>_<время>/`, показывает запись окнам gui
(«мир модуля в окне»: кадры и тела gui тянет сам), перематывает мир на записанный кадр («Вернуться сюда»), ставит мир
на паузу по точкам останова; подменю «Отладка» в меню ноды — точки на этой ноде; щелчок по папке записи в дереве
файлов открывает вкладку. Тулов, актов, утверждений, эффекторов нет. `init`: состояние → настройки → публичные
функции → подписки (все модули загружены, пауза мира и её снятие). Контекст захвата — только на время записи.
Состояние в кадре — модель вкладки (показ); `restore_state` ничего не восстанавливает: перемотка не откатывает пульт."""
from modules.recorder import model, schema, state

ALL_MODULES_LOADED = 'all_modules_loaded_atomic'
WORLD_PAUSED = 'world_paused_atomic'
WORLD_RESUMED = 'world_resumed_atomic'


def _settings(ctx):
    from modules.recorder.position_cache import PositionCache

    state.SETTINGS = schema.check(ctx.kernel_get_module_settings_atomic(schema.RecorderSettings))
    playback = state.SETTINGS.playback
    state.POSITION_CACHE = PositionCache(playback.position_cache_entries, playback.position_cache_bytes)
    model.set_values(**{model.UI: {'freeze_graph': playback.freeze_graph_while_scrubbing}})


def _public_functions(ctx):
    from kernel.modules import FUNCTION_ASYNC
    from modules.recorder.public import api, menu, playback, tabs, tree
    for name, function, description, function_class in api.registrations():
        ctx.kernel_register_public_function_atomic(name, function, description, function_class)
    for name, function, description in menu.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, FUNCTION_ASYNC)
    ctx.kernel_register_public_function_atomic('gui_custom_tab_call', tabs.gui_custom_tab_call,
                                               'действие на вкладке «Перемотка» в интерфейсе', FUNCTION_ASYNC)
    ctx.kernel_register_public_function_atomic('gui_custom_tab_download', tabs.gui_custom_tab_download,
                                               'байты архива записи окну gui на скачивание', FUNCTION_ASYNC)
    ctx.kernel_register_public_function_atomic('gui_world_view_frames', playback.gui_world_view_frames,
                                               'кадры записи окну gui до цели', FUNCTION_ASYNC)
    ctx.kernel_register_public_function_atomic('gui_world_view_body', playback.gui_world_view_body,
                                               'окно тела бинарного чанка из записи', FUNCTION_ASYNC)
    ctx.kernel_register_public_function_atomic('gui_files_tree_click', tree.gui_files_tree_click,
                                               'щелчок по папке записи в дереве файлов: открыть вкладку', FUNCTION_ASYNC)


def _public_names():
    from modules.recorder.public import api, menu
    return tuple(name for name, *_ in api.registrations()) + tuple(name for name, *_ in menu.FUNCTIONS) + (
        'gui_custom_tab_call', 'gui_custom_tab_download', 'gui_world_view_frames', 'gui_world_view_body', 'gui_files_tree_click')


def _subscriptions(ctx):
    from kernel.events import FORM_ASYNC_TASK, FORM_SYNC
    from modules.recorder.breakpoints import manager
    from modules.recorder.handlers import lifecycle
    state.BREAKPOINTS = manager.Breakpoints()
    state.SUBSCRIPTIONS = (
        ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, lifecycle.on_all_modules_loaded, FORM_ASYNC_TASK, 0,
                                    lifecycle.EMITS),
        ctx.kernel_subscribe_atomic(WORLD_PAUSED, lifecycle.on_world_paused, FORM_SYNC, 0, lifecycle.EMITS),
        ctx.kernel_subscribe_atomic(WORLD_RESUMED, lifecycle.on_world_resumed, FORM_SYNC, 0, lifecycle.EMITS),
    )


def init(ctx):
    state.reset()
    state.CTX = ctx
    _settings(ctx)
    _public_functions(ctx)
    _subscriptions(ctx)
    return None


def unload(ctx):
    """Задачи модуля ядро уже отменило; запись — закрыть контекст (финальный кадр писать некому: задачи нет)."""
    state.STOP.set()
    session = state.RECORDING.exchange(None)
    if session is not None:
        session.stop.set()
        ctx.kernel_release_capture_context_atomic(session.context)
    if state.BREAKPOINTS is not None:
        state.BREAKPOINTS.close()
    for subscription in reversed(state.SUBSCRIPTIONS):
        ctx.kernel_unsubscribe_atomic(subscription)
    for name in reversed(_public_names()):
        ctx.kernel_unregister_public_function_atomic(name)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return model.i_state()


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return model.p_state(prev_i, prev_p_list)


def restore_state(ctx, i_state, p_state_list, load_params):
    return None                     # пульт оператора (точки, записи, окна) перемотка не откатывает


def get_tool_i_state(ctx, capture, tool_activity):
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return None                     # тулов нет — не зовётся
