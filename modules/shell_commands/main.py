# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль запуска команд оболочки — `shell_commands` (арх `architecture_module_shell_commands.md`; пачка A).

Два тула: `run_shell_command_full` — выполнить команду настоящей системной оболочки в отдельном процессе, самый
опасный тул системы; `run_process` — запустить программу напрямую, без оболочки, аргументами по одному на строку
(письмо сессии графов 02.11; исполнение и ответ — общие). Синхронные утверждения над строкой команды (свой
распознающий разбор) и над аргументами программы — чтобы роли сужали права, а не раздавали их целиком. Актов не
регистрирует и не затеняет — потребляет чужие (`proc.*`, `stdio.*`, `fs.*`, `sys.*`). Аварийную блокировку запусков не заводит: это штатная блокировка актов ядра, модуль лишь получает
отказ акта. Паузу не отслеживает — забота ядра (вердикт 19.10).

`init`: состояние → настройки → банки текстов → среда (платформа и оболочки) → семафор числа команд → утверждения →
тулы (только если оболочка нашлась) → подписка на «снимок загружен». Состояния модуля в кадре снимка нет; тул
восстанавливается обрывом."""
import os

from kernel.notifications import SEVERITY_ERROR
from modules.shell_commands import environment, schema, state, texts
from sync.async_floor import AsyncSemaphore


def _assertions(ctx):
    from modules.shell_commands.assertions import command_shape, process_shape
    descriptors = command_shape.ASSERTIONS + process_shape.ASSERTIONS
    for descriptor in descriptors:
        ctx.kernel_register_assertion_atomic(**descriptor)
    state.ASSERTIONS = tuple(descriptor['name'] for descriptor in descriptors)


def _tools(ctx):
    from modules.shell_commands.tools import process, run
    names = []
    for build, body in run.TOOLS + process.TOOLS:
        descriptor = build()
        ctx.kernel_register_tool_non_atomic(body=body, **descriptor)
        names.append(descriptor['name'])
    state.TOOLS = tuple(names)


def _subscriptions(ctx):
    from kernel.events import FORM_ASYNC_TASK
    from kernel.snapshots import SNAPSHOT_LOADED
    from modules.shell_commands.handlers import lifecycle
    state.SUBSCRIPTIONS = (ctx.kernel_subscribe_atomic(SNAPSHOT_LOADED, lifecycle.on_snapshot_loaded, FORM_ASYNC_TASK),)


def init(ctx):
    state.reset()
    state.CTX = ctx
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.ShellCommandsSettings)
    state.TEXTS = texts.load(ctx, os.path.dirname(__file__), state.SETTINGS.texts)
    state.ENVIRONMENT = environment.discover(ctx, state.SETTINGS)
    state.GATE = AsyncSemaphore(state.SETTINGS.pool.max_concurrent, name='shell_commands.pool')
    _assertions(ctx)
    if state.ENVIRONMENT is None:
        # случай теоретический (оболочка есть всегда), но отказ должен быть внятным, а не падением при первом вызове
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'shell_commands.no_shell_found', {})
    else:
        _tools(ctx)
    _subscriptions(ctx)
    return None


def unload(ctx):
    """Снятие в обратном порядке регистраций: подписки → тул (живые исполнения ядро уже остановило) → утверждения."""
    from kernel.tools import ToolInUseError
    for subscription in reversed(state.SUBSCRIPTIONS):
        ctx.kernel_unsubscribe_atomic(subscription)
    for name in reversed(state.TOOLS):
        try:
            ctx.kernel_delete_tool_atomic(name)
        except ToolInUseError:
            pass        # живое исполнение держит имя до своего конца — остаток снимет ядро по журналу
    for name in reversed(state.ASSERTIONS):
        ctx.kernel_delete_assertion_atomic(name)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None         # кухни, переживающей перезапуск, нет: среда пересобирается при старте, процессы — не переживают

def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None

def restore_state(ctx, i_state, p_state_list, load_params):
    return None         # среду пересобирает обработчик «снимок загружен» (вне замка — там законны дисковые акты)

def get_tool_i_state(ctx, capture, tool_activity):
    return None         # всё для повтора — в ленте: аргументы вызова

def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None

def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    from modules.shell_commands import snapshot
    return snapshot.restore_body(tool_activity)
