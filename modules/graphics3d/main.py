# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль трёхмерной графики — `graphics3d` (арх `architecture_module_graphics3d.md`; решения владельца 03–04.11).

Вносит тип «трёхмерная сцена»: распознавание по байтам, разворот файлов в рабочую форму `.m3d` и сворачивание обратно,
цена в контексте модели, «первый взгляд» для модели (виды и ASCII-виды), новая сцена и тестовый рендер; кодеки картинок
с плавающей точкой (EXR, HDR) — до их переезда в модуль картинок. Всё — на собственной библиотеке `micro3d` (копия
модуля в `lib/`). Правка сцены, CAD, финальный рендер — следующими заходами (ТЗ модуля §1).

`init` (арх §4): состояние → настройки → предел процессов рендера (ядра машины — глобальная
`kernel_local_cpu_count`, один раз) → дверь хоста либы в процессе системы (до любой работы с ней) → утверждения →
эффекторы (распознавание и токены → декодеры → кодеры → конвертеры видов → генератор сцены и тестовый рендер →
снимок просмотрщика) → публичная функция просмотрщика → тулы. Подписок нет (пауза мира — забота ядра). Состояния
модуля в кадре снимка нет: сцена живёт в чанках ленты."""
from modules.graphics3d import host, schema, snapshot, state
from modules.graphics3d.lib.micro3d.core import host as micro3d_host

CPU_COUNT_VARIABLE = 'kernel_local_cpu_count'


def render_processes(max_processes, cores):
    """Предел процессов рендера (арх §13): 0 — все ядра; отрицательное — ядра минус столько, не меньше 1;
    положительное — столько, не больше ядер."""
    cores = max(1, int(cores or 1))
    if max_processes == 0:
        return cores
    if max_processes < 0:
        return max(1, cores + max_processes)
    return min(max_processes, cores)


def _render_limit(ctx):
    found, cores = ctx.kernel_global_try_get_atomic(CPU_COUNT_VARIABLE)
    state.RENDER_PROCESSES = render_processes(state.SETTINGS.render.max_processes, cores if found else 1)


def _host(ctx):
    state.HOST = host.door(ctx)
    micro3d_host.set_host(state.HOST)


def _assertions(ctx):
    from modules.graphics3d.assertions import scene
    names = []
    for descriptor in scene.assertions():
        ctx.kernel_register_assertion_atomic(**descriptor)
        names.append(descriptor['name'])
    state.ASSERTIONS = tuple(names)


def _effectors(ctx):
    from modules.graphics3d.effectors import analyzers, apply, codecs, live, references, scene, viewer, views
    names = []
    for effector in (analyzers.effectors(state.SETTINGS, ctx.kernel_normalize_type_hint_atomic)
                     + codecs.effectors(state.SETTINGS) + views.effectors(state.SETTINGS)
                     + scene.effectors(state.SETTINGS) + references.effectors(state.SETTINGS)
                     + viewer.effectors(state.SETTINGS) + apply.effectors(state.SETTINGS)
                     + live.effectors(state.SETTINGS)):
        ctx.kernel_register_effector_atomic(effector)
        names.append(effector.name)
    state.EFFECTORS = tuple(names)


def _public(ctx):
    from modules.graphics3d.public import viewer
    names = []
    for name, function, description, function_class in viewer.registrations():
        ctx.kernel_register_public_function_atomic(name, function, description, function_class)
        names.append(name)
    state.PUBLIC_FUNCTIONS = tuple(names)


def _tools(ctx):
    names = []
    for group in snapshot.TOOL_GROUPS:
        for descriptor, body in group.tools(state.SETTINGS):
            ctx.kernel_register_tool_atomic(body=body, **descriptor)
            names.append(descriptor['name'])
    state.TOOLS = tuple(names)


def init(ctx):
    state.reset()
    state.CTX = ctx
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.Graphics3dSettings)
    _render_limit(ctx)
    _host(ctx)
    _assertions(ctx)
    _effectors(ctx)
    _public(ctx)
    _tools(ctx)
    return None


def unload(ctx):
    """Снятие в обратном порядке регистраций: тулы (живые исполнения ядро уже остановило) → эффекторы → утверждения.
    Эффекторы снимаются атомарно: к выгрузке ядро уже запретило новые запуски и дождалось идущих."""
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
    return None         # кухни нет: сцена живёт в чанках ленты (версии файла)


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None         # всё для повтора — в ленте: аргументы вызова и входная версия сцены


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return snapshot.restart_body(tool_activity)
