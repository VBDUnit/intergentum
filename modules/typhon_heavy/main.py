# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль TyphonHeavy — `typhon_heavy` (арх `architecture_module_typhon_heavy.md`; пачка A).

Руки агента для скриптов: тул `run_python` исполняет код на языке Typhon в процессе-песочнице; скрипт зовёт пакеты —
фасады библиотек контента из подпапок `.facades` загруженных модулей — и видит файлы через ядро файловой системы
песочницы, которое спрашивает нас по каналу (за ним — файловые акты, лентовые точки — у модуля работы с файлами).
Тулы `list_packages` / `describe_package` читают каталог пакетов. Процессы — только актами ядра через подставленный
библиотеке запуск процессов.

`init` (арх §4): состояние → настройки → дверь хоста библиотеке (до любого запуска) → пределы библиотеки (до
первого запуска: `configure` сбрасывает пулы) → каталог ядра ФС → дверь шрифтов ОС (`fonts`, решение владельца
03.11) → банки текстов → публичная функция-резолвер → тулы
→ подписка на «все модули загружены» (там собирается каталог пакетов). Пул закрывается в подготовке к выгрузке.
Состояния модуля в кадре снимка нет («кухни нет»); `run_python` восстанавливается обрывом, тулы каталога — рестартом."""
import os

from modules.typhon_heavy import fonts, host, schema, state, texts
from modules.typhon_heavy.lib import typhon_heavy as lib

#: Папка кода внешней среды модуля — каталог ядра ФС песочницы (белый список библиотеки).
CORE_FOLDER = 'external_environment'
CORE_FILE = 'chunk_core.py'


def _library(ctx):
    """Шаги 1–3 арх §4 в заданном библиотекой порядке: дверь хоста, пределы, каталог ядра ФС. Своих сроков у
    библиотеки нет (метка «без предела»): сроки — таймаут тула, механика ядра (вердикт архитектора 20.10)."""
    state.HOST = host.ActsHost(ctx)
    lib.set_host(state.HOST)
    settings = state.SETTINGS
    lib.configure(max_workers=settings.pool.max_workers, task_timeout=host.NO_LIMIT, core_request_timeout=host.NO_LIMIT,
                  memory_cap_mb=settings.limits.memory_cap_mb,
                  memory_hard_headroom_mb=settings.limits.memory_hard_headroom_mb)
    folder = os.path.join(os.path.dirname(__file__), CORE_FOLDER)
    lib.allow_core_directory(folder)
    state.CORE_PATH = os.path.join(folder, CORE_FILE)
    state.FONTS = fonts.build(ctx)


def _public_functions(ctx):
    from kernel.modules.model import FUNCTION_NON_ATOMIC
    from modules.typhon_heavy.public import api
    for name, function, description in api.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, FUNCTION_NON_ATOMIC)
    state.PUBLIC_FUNCTIONS = tuple(name for name, _, _ in api.FUNCTIONS)


def _tools(ctx):
    from modules.typhon_heavy.tools import packages, run_python, run_python_file
    names = []
    for build, body in run_python.TOOLS + run_python_file.TOOLS + packages.TOOLS:
        descriptor = build()
        ctx.kernel_register_tool_non_atomic(body=body, **descriptor)
        names.append(descriptor['name'])
    state.TOOLS = tuple(names)


def _subscriptions(ctx):
    from kernel.events import FORM_ASYNC_TASK, FORM_SYNC
    from kernel.modules import ALL_MODULES_LOADED, MODULE_SETTINGS_CHANGED
    from kernel.tools import TOOL_FINISHED
    from modules.typhon_heavy import access, providers
    from modules.typhon_heavy.handlers import lifecycle, stopped
    # Добавление приложения будит подписчиков ленты. Другие финалы не получат буфер этой задачи.
    emits = ('before_kernel_add_message_atomic', 'after_kernel_add_message_atomic')
    state.SUBSCRIPTIONS = (ctx.kernel_subscribe_atomic('after_kernel_create_tool_activity_atomic',
                                                       access.bind_working_dir, FORM_SYNC),
                           ctx.kernel_subscribe_atomic(TOOL_FINISHED, stopped.on_tool_finished, FORM_SYNC, emits=emits),
                           ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, lifecycle.on_all_loaded, FORM_ASYNC_TASK),
                           ctx.kernel_subscribe_atomic(MODULE_SETTINGS_CHANGED, providers.on_settings_changed,
                                                       FORM_ASYNC_TASK))


def init(ctx):
    state.reset()
    state.CTX = ctx
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.TyphonHeavySettings)
    _library(ctx)
    state.TEXTS = texts.load(ctx, os.path.dirname(__file__), state.SETTINGS.texts)
    ctx.kernel_register_assertion_atomic(**fonts.FONT_ASSERTION)
    _public_functions(ctx)
    _tools(ctx)
    _subscriptions(ctx)
    return None


async def prepare_unload_async(ctx):
    """Сначала остановить сборку, пока оба читателя труб ещё работают. Иначе при общей отмене
    задача каталога дожидается снятия процесса одновременно с отменой его читателей."""
    handle = state.CATALOG_TASK
    if handle is not None and not handle.is_done():
        handle.cancel()
        await handle.join_async(state.alive)   # отказ задачи докладывает владелец, здесь ждём конца уборки
    await lib.aclose()


def unload(ctx):
    """Снятие в обратном порядке: подписки → тулы (живые исполнения ядро уже остановило) → публичная функция. Запуск
    дверь хоста библиотеке не возвращается: по умолчанию она обошла бы акты."""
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
    ctx.kernel_delete_assertion_atomic(fonts.FONT_ASSERTION['name'])
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None         # кухни нет: пул — процессы, каталог и белые списки пересобираются при старте (арх §4)


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None         # всё для повтора — в ленте: сообщение вызова


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None         # посреди работы состояние не меняется


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    from modules.typhon_heavy import snapshot
    return snapshot.restore_body(tool_activity)
