# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль менеджмента процессов — `process_manager` (арх `architecture_module_process_manager.md`; пачка A).

Даёт агенту посмотреть, что запущено на машине, и повлиять на это: снять процесс или ветку, поменять приоритет,
привязать к ядрам. Сам ничего не запускает. Свои и чужие — по дереву процессов ОС. Восемь тулов, одно утверждение и
один свой акт `sys.process.parent` (родитель процесса — для синхронного подъёма по дереву). Снятие, приоритет и
привязка — актами ядра по ручке «pid + жетон старта» (`proc.terminate`, `proc.priority`, `proc.affinity`), перечень и
командные строки — `sys.process.list`.

`init`: состояние → настройки → банки текстов → акт (до утверждения и тулов: они его зовут) → утверждение → тулы. Подписок нет
(пауза — забота ядра, вердикт 19.10). Состояния модуля в кадре снимка нет; перечни восстанавливаются рестартом,
воздействия — обрывом."""
import os

from kernel.acts.model import KIND_ATOMIC, PUBLIC, SYNC
from modules.process_manager import schema, state, texts


def _acts(ctx):
    from modules.process_manager.acts import process
    for name, body, categories, arguments, description in process.ACTS:
        ctx.kernel_register_act_atomic(name, body, categories, arguments, SYNC, description, kind=KIND_ATOMIC,
                                       visibility=PUBLIC)
    state.ACTS = tuple(name for name, *_ in process.ACTS)


def _assertions(ctx):
    from modules.process_manager.assertions import own_tree
    for descriptor in own_tree.ASSERTIONS:
        ctx.kernel_register_assertion_atomic(**descriptor)
    state.ASSERTIONS = tuple(descriptor['name'] for descriptor in own_tree.ASSERTIONS)


def _tools(ctx):
    from modules.process_manager.tools import killing, listing, tuning
    names = []
    for descriptor, body in listing.TOOLS + killing.TOOLS + tuning.TOOLS:
        ctx.kernel_register_tool_non_atomic(body=body, **descriptor)
        names.append(descriptor['name'])
    state.TOOLS = tuple(names)


def init(ctx):
    state.reset()
    state.CTX = ctx
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.ProcessManagerSettings)
    state.TEXTS = texts.load(ctx, os.path.dirname(__file__), state.SETTINGS.texts)
    _acts(ctx)
    _assertions(ctx)
    _tools(ctx)
    return None


def unload(ctx):
    """Снятие в обратном порядке регистраций: тулы (живые исполнения ядро уже остановило) → утверждение → акты."""
    from kernel.tools import ToolInUseError
    for name in reversed(state.TOOLS):
        try:
            ctx.kernel_delete_tool_atomic(name)
        except ToolInUseError:
            pass        # живое исполнение держит имя до своего конца — остаток снимет ядро по журналу
    for name in reversed(state.ASSERTIONS):
        ctx.kernel_delete_assertion_atomic(name)
    for name in reversed(state.ACTS):
        ctx.kernel_delete_act_atomic(name)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None         # восстановимо наблюдением: всё о процессах узнаётся у ОС в момент запроса (арх §4)


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None         # всё для повтора — в ленте: аргументы вызова


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    from modules.process_manager import snapshot
    return snapshot.restore_body(tool_activity)
