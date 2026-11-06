# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль смоук-прогонов — `diag_smoke` (до 06.11 — `smoke`; концепт `concept_module_smoke.md`, арх `architecture_module_smoke.md`; ТЗ
`TZ_module_smoke`).

Запускает отдельную копию системы внешней программой — со своей папкой настроек, своим табелем и рабочей папкой
внутри папки прогона; реплики агентам копии даёт сценарий (сценарный провайдер модуля инференса), реплики человека —
тот же скрипт здесь (TyphonLight). Один тул `run_smoke_scenario`. Подписок нет; кухни нет: внешний процесс в снимок
не входит, тело тула после загрузки снимка — рестарт с нуля в новой папке прогона."""
from modules.diag_smoke import schema, state


def init(ctx):
    from modules.diag_smoke.tools import run
    state.reset()
    state.CTX = ctx
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.SmokeSettings)
    names = []
    for descriptor, body in run.TOOLS:
        ctx.kernel_register_tool_atomic(body=body, **descriptor)
        names.append(descriptor['name'])
    state.TOOLS = tuple(names)
    return None


def unload(ctx):
    """Тулы снимаются; живые прогоны ядро уже отменило — каждое тело снесло свою копию в `finally`."""
    from kernel.tools import ToolInUseError
    for name in reversed(state.TOOLS):
        try:
            ctx.kernel_delete_tool_atomic(name)
        except ToolInUseError:
            pass        # живое исполнение держит имя до своего конца — остаток снимет ядро по журналу
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None         # кухни нет: копия системы — внешний процесс, в снимок не входит (арх §4)


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None         # всё для повтора — в ленте: аргументы вызова; папка прогона — на диске


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    """Рестарт с нуля (арх §7): копия умерла вместе со старым миром, продолжать нечего; новый прогон — в новой папке,
    старая остаётся как была — повтор безопасен, прогон ничего не меняет вне своей папки."""
    from modules.diag_smoke.tools import run
    arguments = {key: value for key, value in tool_activity.arguments}

    async def restart():
        return await run.run_smoke_scenario(**arguments)
    return restart
