# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подстановки в описания тулов GUI при сборке ролей."""
from modules.gui import state
from modules.gui.tools import set_my_function


def get_tool_description_variable_value(keys, tool_name, argument_name, argument_constraints):
    if tool_name == set_my_function.NAME and 'max_char_count' in keys:
        return {'max_char_count': state.SETTINGS.nodes.function_max_chars}
    return {}


FUNCTIONS = (
    ('get_tool_description_variable_value', get_tool_description_variable_value,
     'текущий лимит символов в описании set_my_function (max_char_count)'),
)
