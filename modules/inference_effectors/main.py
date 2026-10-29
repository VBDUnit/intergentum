# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль универсальных инференсных эффекторов — `inference_effectors` (арх `architecture_module_inference_effectors.md`).

Два эффектора отдают контент живой модели: `converter_any_llm` (чанки + системный промпт → текст) и
`analyzer_any_llm_judge` (то же → число). На вызов — служебная корневая комната с одним агентом без роли и прав.
`init`: состояние → настройки → банки переспросов → процедура вызова модуля инференса (наличие функций) → эффекторы →
подписки. Подписка на публичные события инференса — по «все модули загружены». Состояния в кадре снимка нет (§4).
"""
import os

from modules.inference_effectors import schema, state

FOLDER = os.path.dirname(__file__)
INFERENCE = 'inference'
ALL_MODULES_LOADED = 'all_modules_loaded_atomic'
ROOM_CREATED = 'after_kernel_create_agent_room_atomic'
SNAPSHOT_LOADED = 'snapshot_loaded_atomic'


def _settings(ctx):
    state.SETTINGS = schema.check(ctx.kernel_get_module_settings_atomic(schema.EffectorsSettings))


def _banks(ctx):
    from modules.inference_effectors import judge
    state.BANKS = judge.load_banks(ctx, FOLDER)


def _inference(ctx):
    """Обязательная процедура вызова (арх §3; навык `modules` §9): модуль инференса загружен, функции есть с этими
    классами; чего-то нет — `init` отказывает с именем функции."""
    from kernel.modules import FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
    from modules.inference_effectors.handlers import inference_events
    if not ctx.kernel_module_exists_atomic(INFERENCE):
        raise RuntimeError('модуль инференса не загружен: без него эффекторам некому отвечать')
    needed = {'inference_adjust': FUNCTION_ATOMIC, 'inference_get_provider_for': FUNCTION_NON_ATOMIC,
              'inference_can_serve': FUNCTION_NON_ATOMIC}
    for event in inference_events.EVENTS:
        needed[f'subscribe_{event}_event_sync'] = FUNCTION_ATOMIC
        needed[f'unsubscribe_{event}_event_sync'] = FUNCTION_ATOMIC
    known = {info.name: info.function_class for info in ctx.kernel_get_module_public_functions_atomic(INFERENCE)}
    for name, function_class in needed.items():
        if known.get(name) != function_class:
            raise RuntimeError(f'у модуля инференса нет функции {name} класса {function_class}')


def _effectors(ctx):
    from modules.inference_effectors.effectors import llm
    names = []
    for effector in llm.effectors(state.SETTINGS):
        ctx.kernel_register_effector_atomic(effector)
        names.append(effector.name)
    state.EFFECTORS = tuple(names)


def _subscriptions(ctx):
    from kernel.events import FORM_SYNC
    from modules.inference_effectors.handlers import lifecycle, snapshots
    state.SUBSCRIPTIONS = (
        ctx.kernel_subscribe_atomic(ROOM_CREATED, snapshots.on_room_created, FORM_SYNC, 0, snapshots.EMITS),
        ctx.kernel_subscribe_atomic(SNAPSHOT_LOADED, snapshots.on_snapshot_loaded, FORM_SYNC, 0, snapshots.EMITS),
        ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, lifecycle.on_all_modules_loaded, FORM_SYNC, 0,
                                    lifecycle.EMITS),
    )


def init(ctx):
    state.reset()
    state.CTX = ctx
    _settings(ctx)
    _banks(ctx)
    _inference(ctx)
    _effectors(ctx)
    _subscriptions(ctx)
    return None


async def prepare_unload_async(ctx):
    """Эффекторы — удалением с ожиданием (арх §4): новые вызовы отвергаются сразу, идущие доигрывают, их комнаты
    сносит их же `finally`."""
    for name in reversed(state.EFFECTORS):
        if ctx.kernel_effector_exists_atomic(name):
            await ctx.kernel_delete_effector_async(name)
    return None


def unload(ctx):
    from kernel.multimodal import EffectorInUseError
    from modules.inference_effectors.handlers import inference_events
    for subscription in reversed(state.SUBSCRIPTIONS):
        ctx.kernel_unsubscribe_atomic(subscription)
    inference_events.unsubscribe(ctx)
    for name in reversed(state.EFFECTORS):
        if ctx.kernel_effector_exists_atomic(name):
            try:
                ctx.kernel_delete_effector_atomic(name)
            except EffectorInUseError:
                pass        # идущий вызов держит эффектор до своего конца — остаток снимет ядро по журналу
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None                     # грузить нечего; сироты — по событиям (handlers/snapshots.py)


def get_tool_i_state(ctx, capture, tool_activity):
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return None                     # тулов нет — не зовётся
