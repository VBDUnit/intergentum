# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль видео и звука — `video_audio` (арх `architecture_module_video_audio.md`; решения владельца 29–30.10).

Вносит типы «звук» и «видео»: распознавание по байтам, разворот звука в сырой PCM и сворачивание обратно, обработка
звука, кадры, дорожки и субтитры из видео, подготовка под модель и сжатие ленты — на собственных библиотеках
`microaudio`, `microvideo`, `microimg` (копии модуля в `lib/`).

`init` (арх §4): состояние → настройки → предел процессов декода (ядра машины — глобальная `kernel_local_cpu_count`,
один раз) → двери хоста библиотек в процессе системы → утверждения → эффекторы (распознавание и токены → …) →
публичная функция → тулы. Подписок нет (пауза мира — забота ядра). Состояния модуля в кадре снимка нет."""
from modules.video_audio import host, schema, state
from modules.video_audio.lib import microaudio, microvideo

CPU_COUNT_VARIABLE = 'kernel_local_cpu_count'


def decode_processes(max_processes, cores):
    """Предел процессов декода видео (арх §13): 0 — все ядра; отрицательное — ядра минус столько, не меньше 1;
    положительное — столько, не больше ядер."""
    cores = max(1, int(cores or 1))
    if max_processes == 0:
        return cores
    if max_processes < 0:
        return max(1, cores + max_processes)
    return min(max_processes, cores)


def _decode_limit(ctx):
    found, cores = ctx.kernel_global_try_get_atomic(CPU_COUNT_VARIABLE)
    state.DECODE_PROCESSES = decode_processes(state.SETTINGS.decode.max_processes, cores if found else 1)


def _hosts():
    audio, video = host.AudioSystemHost(), host.VideoSystemHost()
    microaudio.set_host(audio)
    microvideo.set_host(video)
    state.HOSTS = (audio, video)


def _assertions(ctx):
    from modules.video_audio.assertions import audio, moment, recognize, video
    names = []
    for descriptor in recognize.assertions() + audio.assertions() + video.assertions() + moment.assertions():
        ctx.kernel_register_assertion_atomic(**descriptor)
        names.append(descriptor['name'])
    state.ASSERTIONS = tuple(names)


def _effectors(ctx):
    from modules.video_audio.effectors import (analyzers, audio_analysis, audio_codecs, audio_measure,
                                               audio_processing, video)
    settings = state.SETTINGS
    names = []
    for effector in (analyzers.effectors(settings, ctx.kernel_normalize_type_hint_atomic)
                     + audio_analysis.effectors(settings) + audio_measure.effectors(settings)
                     + video.effectors(settings, state.DECODE_PROCESSES)
                     + audio_codecs.effectors(settings) + audio_processing.effectors(settings)):
        ctx.kernel_register_effector_atomic(effector)
        names.append(effector.name)
    state.EFFECTORS = tuple(names)


def _public_functions(ctx):
    from kernel.modules.model import FUNCTION_ASYNC
    from modules.video_audio.public import viewer
    for name, function, description in viewer.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, FUNCTION_ASYNC)
    state.PUBLIC_FUNCTIONS = tuple(name for name, _, _ in viewer.FUNCTIONS)


def _tools(ctx):
    from modules.video_audio import tools
    names = []
    for descriptor, body in tools.all_tools(state.SETTINGS):
        ctx.kernel_register_tool_non_atomic(body=body, **descriptor)
        names.append(descriptor['name'])
    state.TOOLS = tuple(names)


def init(ctx):
    state.reset()
    state.CTX = ctx
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(schema.VideoAudioSettings)
    _decode_limit(ctx)
    _hosts()
    _assertions(ctx)
    _effectors(ctx)
    _public_functions(ctx)
    _tools(ctx)
    return None


def unload(ctx):
    """Снятие в обратном порядке регистраций: тулы (живые исполнения ядро уже остановило) → публичные функции →
    эффекторы → утверждения."""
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
    # Двери хоста библиотек остаются: `microaudio.set_host(None)` вернула бы дверь по умолчанию на stdlib, а без мира
    # в процессе системы либе и надо оставаться.
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None         # всё для повтора — в ленте: аргументы вызова


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None         # посреди работы состояние не меняется


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    from modules.video_audio import snapshot
    return snapshot.restart_body(tool_activity)
