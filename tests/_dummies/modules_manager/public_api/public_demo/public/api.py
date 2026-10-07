# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции фикстуры public_demo."""
from modules.public_demo import state


def add_fast(a, b):
    return a + b


def add_slow(a, b):
    return a + b


async def add_async(a, b):
    return a + b


def fast_with_act(path):
    return state.CTX.kernel_get_act_atomic("fs.file.exists").run(path)


def calls_async_from_atomic(name):
    return state.CTX.kernel_call_module_function_async("public_demo", name, 1, 2)
