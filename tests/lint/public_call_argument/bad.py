# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""В публичную функцию — лямбда, своя функция, экземпляр своего класса без @remote_control."""


class Helper:
    pass


def callback(value):
    return value


def call(ctx):
    ctx.kernel_call_module_function_atomic('other', 'take', lambda value: value)  # НАРУШЕНИЕ
    ctx.kernel_call_module_function_non_atomic('other', 'take', callback)  # НАРУШЕНИЕ
    return ctx.kernel_call_module_function_atomic('other', 'take', item=Helper())  # НАРУШЕНИЕ
