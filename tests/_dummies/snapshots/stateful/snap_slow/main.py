# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Медленный модуль: функции состояния держат замок дольше порога (время — атомарным актом монотонных часов)."""

#: Сколько секунд держать замок — в полтора раза больше порога теста (0,02 с), чтобы предупреждение родилось наверняка,
#: и при двух вызовах за один I-кадр (модуль и тул) далеко от сторожа долгого удержания `KernelLock` (150 мс): пауза
#: сборщика мусора или вытеснение на загруженной машине не должны выталкивать честный тест за порог сторожа. Стенд
#: производительности ставит 0.
HOLD = 0.03


def _busy(ctx):
    clock = ctx.kernel_get_act_atomic('sys.time.monotonic')
    stop = clock.run().value + HOLD
    while clock.run().value < stop:
        pass


def init(ctx):
    return None


def unload(ctx):
    return None


def get_i_state(ctx, capture, tool_activities):
    _busy(ctx)
    return {'slow': True}


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    _busy(ctx)
    return None                      # медленно, но честно: дифа нет


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return None
