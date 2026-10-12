# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля-счётчика и журнал вызовов функций состояния (что пришло аргументами, под каким замком)."""

CTX = None
COUNT = 0
#: Вызовы `get_i_state`: (под замком ли, имя операции замка, кортеж id тул-активностей из лямбды, описание захвата).
I_CALLS = []
#: Вызовы `get_p_state`: (prev_i, кортеж prev_p_list, результат, описание захвата).
P_CALLS = []
#: Вызовы пер-туловой пары: id активности; описания захвата этих вызовов — отдельно, по порядку.
TOOL_I_CALLS = []
TOOL_P_CALLS = []
TOOL_CAPTURES = []
#: Что отдавать из `get_tool_p_state` (None — «не менялось»).
TOOL_P_VALUE = None


def reset():
    global COUNT, TOOL_P_VALUE
    COUNT = 0
    TOOL_P_VALUE = None
    I_CALLS.clear()
    P_CALLS.clear()
    TOOL_I_CALLS.clear()
    TOOL_P_CALLS.clear()
    TOOL_CAPTURES.clear()
