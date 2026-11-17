# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Замкнутая гостевая иерархия: данные, не классы исключений хостового Python."""
PARENTS = {
    'BaseException': None,
    'Exception': 'BaseException',
    'ArithmeticError': 'Exception',
    'ZeroDivisionError': 'ArithmeticError',
    'OverflowError': 'ArithmeticError',
    'LookupError': 'Exception',
    'IndexError': 'LookupError',
    'KeyError': 'LookupError',
    'TypeError': 'Exception',
    'ValueError': 'Exception',
    'ImportError': 'Exception',
    'ModuleNotFoundError': 'ImportError',
    'NameError': 'Exception',
    'UnboundLocalError': 'NameError',
    'AttributeError': 'Exception',
    'RuntimeError': 'Exception',
    'AssertionError': 'Exception',
    'SyntaxError': 'Exception',
    'OSError': 'Exception',
    'FileNotFoundError': 'OSError',
    'FileExistsError': 'OSError',
    'PermissionError': 'OSError',
    'IsADirectoryError': 'OSError',
    'NotADirectoryError': 'OSError',
}

# Вид внешней ошибки не задаёт перехватываемость: её разрешает только guest_type
# конкретного источника. Этот набор запрещает ошибочно пометить останов как гостевой.
GUEST_ERROR_KINDS = frozenset(('type', 'value', 'name', 'index', 'key',
                             'zero_division', 'syntax', 'file'))
