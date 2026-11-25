# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ограничения значений аргументов тула и скиллов."""
import os

from kernel.modules import FUNCTION_ATOMIC
from modules.hardware import selection, state

_SKILLS = frozenset(('system-info-hardware-basics', 'system-info-displays-and-vram', 'system-info-storage-and-memory'))


def fields_allowed(argument, ctx):
    try:
        selection.parse(argument)
    except ValueError:
        return ctx.text('нужны уникальные имена полей из списка', 'use unique field names from the catalog')
    return True


def skill_allowed(argument, ctx):
    name = argument.strip().casefold() if isinstance(argument, str) else ''
    if name in _SKILLS and state.CTX.kernel_module_exists_atomic('skills'):
        functions = {item.name: item.function_class for item in state.CTX.kernel_get_module_public_functions_atomic('skills')}
        if functions.get('skills_get_path') == FUNCTION_ATOMIC:
            path = state.CTX.kernel_call_module_function_atomic('skills', 'skills_get_path', name)
            expected_path = os.path.join(state.SKILL_ROOT, name)
            if path and os.path.normpath(path) == os.path.normpath(expected_path):
                return True
    return ctx.text('нужен скилл железного модуля', 'use a skill from the hardware module')


ASSERTIONS = (
    dict(name='hardware.fields_allowed', body=fields_allowed, schema=(), sync_allowed=True,
         description='Выбор уникальных характеристик из каталога.',
         prose={'ru': lambda params: 'уникальные имена характеристик через запятую',
                'en': lambda params: 'unique field names from the catalog, separated by commas'}),
    dict(name='hardware.skill_allowed', body=skill_allowed, schema=(), sync_allowed=True,
         description='Скилл из полки железного модуля.',
         prose={'ru': lambda params: 'скилл из полки железного модуля',
                'en': lambda params: 'a skill from the hardware module'}),
)
