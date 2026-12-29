# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль безопасной оболочки — `safe_shell` (арх `architecture_module_safe_shell.md`; пачка A).

Командная строка, которая выглядит и ведёт себя как настоящая, но за каждым именем — наш класс библиотеки SafeShell,
а не системная программа; запуска программ в ней нет как действия. Строка исполняется в отдельном процессе; процессы,
время и фон — дверью хоста над актами ядра, файлы — актами `fs.*` под правилами доступа прогона. Состав команд — встроенный
набор библиотеки плюс служебные подпапки загруженных модулей.

`init`: состояние → настройки → банки текстов → дверь хоста и доступ к файлам → встроенный состав → хост с пулом
(процессов до первого вызова нет; правила доступа приходят с каждым прогоном) → утверждения → публичные функции → тул → подписка на «все модули загружены»; хост закрывается в подготовке к
выгрузке. Пауза — забота ядра (вердикт 19.10). Состояния модуля в кадре снимка нет; тул восстанавливается обрывом."""
import os

from modules.safe_shell import access, catalog, fonts, host, schema, shell, state, texts



def _assertions(ctx):
    from modules.safe_shell.assertions import line
    descriptors = (*line.ASSERTIONS, fonts.FONT_ASSERTION)
    for descriptor in descriptors:
        ctx.kernel_register_assertion_atomic(**descriptor)
    state.ASSERTIONS = tuple(descriptor['name'] for descriptor in descriptors)


def _public_functions(ctx):
    from kernel.modules.model import FUNCTION_NON_ATOMIC
    from modules.safe_shell.public import api
    for name, function, description in api.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, FUNCTION_NON_ATOMIC)
    state.PUBLIC_FUNCTIONS = tuple(name for name, _, _ in api.FUNCTIONS)


def _tools(ctx):
    from modules.safe_shell.tools import run
    names = []
    for build, body in run.TOOLS:
        descriptor = build()
        ctx.kernel_register_tool_non_atomic(body=body, **descriptor)
        names.append(descriptor['name'])
    state.TOOLS = tuple(names)


def _subscriptions(ctx):
    from kernel.events import FORM_ASYNC_TASK, FORM_SYNC
    from kernel.modules import ALL_MODULES_LOADED, MODULE_SETTINGS_CHANGED
    from modules.safe_shell import providers, shell
    from modules.safe_shell.handlers import lifecycle
    state.SUBSCRIPTIONS = (ctx.kernel_subscribe_atomic('after_kernel_create_tool_activity_atomic',
                                                       shell.bind_working_dir, FORM_SYNC),
                           ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, lifecycle.on_all_loaded, FORM_ASYNC_TASK),
                           ctx.kernel_subscribe_atomic(MODULE_SETTINGS_CHANGED, providers.on_settings_changed,
                                                       FORM_ASYNC_TASK))


def init(ctx):
    state.reset()
    state.CTX = ctx
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.SafeShellSettings)
    state.TEXTS = texts.load(ctx, os.path.dirname(__file__), state.SETTINGS.texts)
    state.DOOR = host.ActsHost(ctx)
    state.FONTS = fonts.build(ctx)
    state.ACCESS = access.FsAccess(ctx, state.SETTINGS.limits.copy_window_bytes, state.FONTS)
    state.COMMAND_PATHS, state.COMMANDS, state.COMMAND_LIBS = catalog.compose()
    state.HOST = shell.open_host()
    _assertions(ctx)
    _public_functions(ctx)
    _tools(ctx)
    _subscriptions(ctx)
    return None


async def prepare_unload_async(ctx):
    """Подготовка к выгрузке: закрыть хост — процессы оболочки снимаются (живые исполнения ядро уже остановило)."""
    await state.HOST.close()
    shell.report_faults(state.HOST)


def unload(ctx):
    """Снятие в обратном порядке: подписки → тул (живые исполнения ядро уже остановило, их хосты закрылись в теле)
    → публичные функции → утверждения."""
    from kernel.tools import ToolInUseError
    for subscription in reversed(state.SUBSCRIPTIONS):
        ctx.kernel_unsubscribe_atomic(subscription)
    for name in reversed(state.TOOLS):
        try:
            ctx.kernel_delete_tool_atomic(name)
        except ToolInUseError:
            pass        # живое исполнение держит имя до своего конца — остаток снимет ядро по журналу
    for name in reversed(state.PUBLIC_FUNCTIONS):
        ctx.kernel_unregister_public_function_atomic(name)
    for name in reversed(state.ASSERTIONS):
        ctx.kernel_delete_assertion_atomic(name)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None         # кухни, переживающей перезапуск, нет: состав и процессы пересобираются при старте (арх §4)


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None         # всё, что видит агент, — в ленте


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    from modules.safe_shell import snapshot
    return snapshot.restore_body(tool_activity)
