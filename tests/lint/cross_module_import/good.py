# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""К соседу — публичной функцией через ctx, со всеми тремя проверками на месте."""
from modules.demo.state import CACHE


def init(ctx):
    if ctx.kernel_is_module_loaded_atomic('roles'):
        function = ctx.kernel_get_public_function_atomic('roles', 'check_rights')
        if function is not None:
            return function, CACHE
    return None, CACHE
