# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль запуска Python — `python_scripts` (арх `architecture_module_python_scripts.md`; пачка A).

Тул `run_python_full` исполняет скрипт на настоящем CPython в отдельном процессе. Скрипт получает тот же
`sfs` и те же пакеты под теми же именами, что скрипт TyphonHeavy (арх II.1.3), но защиты языка нет — `sfs`
предпочтительная дверь, а не единственная. Разговор с процессом — рамками 078 по его трём проводам (решение
архитектора 21.10): задание, вывод скрипта, запросы `sfs` и итог; всё, что пересекает границу процесса, — актами
ядра (`proc.*`, `stdio.*`, `fs.*`, `sys.*`), своих актов модуль не регистрирует (арх §10).

`init` (арх §4): состояние → настройки → среда (интерпретатор, платформа, изоляция; интерпретатора нет — ERROR, тул не
регистрируется) → банки текстов → публичная функция-резолвер → тул → подписка на «все модули загружены» (там
собирается каталог пакетов). Состояния модуля в кадре снимка нет («кухни нет»); тул восстанавливается обрывом."""
import asyncio
import os

from modules.python_scripts import access, runtime, schema, state, texts
from sync.async_floor import AsyncSemaphore


def _public_functions(ctx):
    from kernel.modules.model import FUNCTION_NON_ATOMIC
    from modules.python_scripts.public import api
    for name, function, description in api.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, FUNCTION_NON_ATOMIC)
    state.PUBLIC_FUNCTIONS = tuple(name for name, _, _ in api.FUNCTIONS)


def _tools(ctx):
    if state.RUNTIME is None:
        return                                  # интерпретатора нет — тул не регистрируется (арх §14а)
    from modules.python_scripts.tools import run, run_python_file_full
    names = []
    for build, body in run.TOOLS + run_python_file_full.TOOLS:
        descriptor = build()
        ctx.kernel_register_tool_non_atomic(body=body, **descriptor)
        names.append(descriptor['name'])
    state.TOOLS = tuple(names)


def _subscriptions(ctx):
    if state.RUNTIME is None:
        return                                  # без интерпретатора каталог собирать нечем
    from kernel.events import FORM_ASYNC_TASK
    from kernel.modules import ALL_MODULES_LOADED
    from modules.python_scripts.handlers import lifecycle
    state.SUBSCRIPTIONS = (ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, lifecycle.on_all_loaded, FORM_ASYNC_TASK),)


def init(ctx):
    state.reset()
    state.CTX = ctx
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.PythonScriptsSettings)
    state.RUNTIME = runtime.discover(ctx, state.SETTINGS)
    state.FONT_ROOT = access.font_root(ctx)
    state.GATE = AsyncSemaphore(state.SETTINGS.pool.max_workers, name='python_scripts.pool')
    state.TEXTS = texts.load(ctx, os.path.dirname(__file__), state.SETTINGS.texts)
    _public_functions(ctx)
    _tools(ctx)
    _subscriptions(ctx)
    return None


async def prepare_unload_async(ctx):
    """Подготовка к выгрузке (арх §4 `unload`): отменить сборку каталога и дождаться её уборки — процесс Python,
    описывающий фасады, снимается, пока акты модуля живы. Живые исполнения тула ядро останавливает само."""
    state.UNLOADING = True                      # запоздавший обработчик «все модули загружены» сборку не начнёт
    handle = state.CATALOG_TASK
    if handle is None or handle.is_done():
        return
    handle.cancel()
    try:
        await handle.result_async(state.alive)
    except asyncio.CancelledError:
        if not handle.is_done():
            raise                               # отменяют саму подготовку, а не нашу задачу
        # исход отменённой нами задачи: она отменена — этого и ждали


def unload(ctx):
    """Снятие в обратном порядке: подписки → тулы (живые исполнения ядро уже остановило: их `finally` сняли
    процессы) → публичная функция."""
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
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None         # кухни нет: процессы рестарт не переживают, каталог и среда пересобираются при старте (арх §4)


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None         # всё для повтора — в ленте: сообщение вызова


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None         # прогресса скрипт не публикует


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    from modules.python_scripts import snapshot
    return snapshot.restore_body(tool_activity)
