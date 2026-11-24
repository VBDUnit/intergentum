# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль архивов — `archives` (арх `architecture_module_archives.md`, v26.136; решения владельца 28.10, В1–В6).

Вносит тип «архив» (zip, tar, 7z, rar, gzip, bzip2, xz, cpio, ar): распознаёт по байтам, показывает содержимое без
распаковки, извлекает целиком и выборочно — чанками в ленту или файлами на диск, проверяет целостность, создаёт.
Архив — чистый контейнер: вынутое выходит отдельными чанками, дальше их открывают модули их типов. Библиотека —
своя копия `lib/archivelib`; разбор, извлечение и сборка — в процессах-воркерах пула (эффекторы `pool_only`), в
процессе системы — только распознавание по шапке. Двери к либе для агента — `.facades/` и `.safe_shell/`.

`init`: состояние → настройки → утверждения → эффекторы (распознавание и токены → анализаторы → извлечение и сборка)
→ публичные функции → тулы. Подписок нет (арх §4, v26.136: пауза — дверью ядра). Состояния модуля в кадре снимка
нет. Извлечение в ленту продолжается по её записям; прочие тулы — рестарт или обрыв при записи по dest."""
from modules.archives import schema, state


def _assertions(ctx):
    from modules.archives.assertions import archive
    names = []
    for descriptor in archive.assertions():
        ctx.kernel_register_assertion_atomic(**descriptor)
        names.append(descriptor['name'])
    state.ASSERTIONS = tuple(names)


def _effectors(ctx):
    from modules.archives.effectors import inspect, pack, recognize
    normalize = ctx.kernel_normalize_type_hint_atomic
    names = []
    for effector in (recognize.effectors(state.SETTINGS, normalize) + inspect.effectors(state.SETTINGS, normalize)
                     + pack.effectors(state.SETTINGS, normalize)):
        ctx.kernel_register_effector_atomic(effector)
        names.append(effector.name)
    state.EFFECTORS = tuple(names)


def _public_functions(ctx):
    from kernel.modules.model import FUNCTION_ASYNC
    from modules.archives.public import viewer, zip_stream
    functions = viewer.FUNCTIONS + ((zip_stream.FUNCTION, zip_stream.archives_write_zip_async, 'Записать ZIP потоком'),)
    for name, function, description in functions:
        ctx.kernel_register_public_function_atomic(name, function, description, FUNCTION_ASYNC)
    state.PUBLIC_FUNCTIONS = tuple(name for name, _, _ in functions)


def _tools(ctx):
    from modules.archives import snapshot
    names = []
    for group in snapshot.GROUPS:
        for descriptor, body in group.tools(state.SETTINGS):
            ctx.kernel_register_tool_atomic(body=body, **descriptor)
            names.append(descriptor['name'])
    state.TOOLS = tuple(names)


def init(ctx):
    state.reset()
    state.CTX = ctx
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.ArchivesSettings)
    _assertions(ctx)
    _effectors(ctx)
    _public_functions(ctx)
    _tools(ctx)
    return None


def unload(ctx):
    """Снятие в обратном порядке регистраций (арх §4, v26.136): тулы (живые исполнения ядро уже остановило) →
    публичные функции → эффекторы → утверждения."""
    from kernel.tools import ToolInUseError
    for name in reversed(state.TOOLS):
        try:
            ctx.kernel_delete_tool_atomic(name)
        except ToolInUseError:
            pass        # живое исполнение держит имя до своего конца — остаток снимет ядро по журналу
    for name in reversed(state.PUBLIC_FUNCTIONS):
        ctx.kernel_unregister_public_function_atomic(name)
    for name in reversed(state.EFFECTORS):
        ctx.kernel_delete_effector_atomic(name)
    for name in reversed(state.ASSERTIONS):
        ctx.kernel_delete_assertion_atomic(name)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None         # состояние извлечения сохраняется вместе с лентой


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None         # P-кадр фиксирует новые сообщения ленты


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    from modules.archives import snapshot
    return snapshot.restore_body(tool_activity)
