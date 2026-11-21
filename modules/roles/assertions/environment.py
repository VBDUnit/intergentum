# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Синхронное условие для прозы роли и ограничений её прав."""
from kernel.rules import AssertionParameter
from modules.roles import state


def module_loaded(argument, module, ctx):
    if state.CTX.kernel_module_exists_atomic(module):
        return True
    return ctx.text(f'модуль «{module}» не загружен', f'module {module} is not loaded')


def _prose_ru(params):
    return f'загружен модуль «{params["module"]}»'


def _prose_en(params):
    return f'module {params["module"]} is loaded'


ASSERTIONS = (
    ('roles.module_loaded', module_loaded, (AssertionParameter('module', 'str'),),
     'Указанный модуль загружен в текущем процессе.',
     {'ru': _prose_ru, 'en': _prose_en}),
)
