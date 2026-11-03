# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Названия ролей для окна (решение владельца 02.11): пачка роли в ленте подписана «Роль: …» — названием роли на языке
окна, а не её внутренним именем.

Роли знает модуль ролей: `roles_list(search_working_dir)` → кортеж (адрес, источник, путь, названия, описание);
адрес роли — её имя из шапки, то самое, что лежит в мете пачки (`role`). Зов — обязательной процедурой (модуль
загружен, функция есть, её класс). Модуля ролей нет — пустой набор, окно подпишет пачку внутренним именем.

    role_titles {} → {titles: {имя роли: {язык: название}}}"""
from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC

from modules.gui.server.commands import FUNCTION

ROLES = 'roles'
LIST = 'roles_list'


class RoleTitlesIntents:
    def __init__(self, ctx):
        self._ctx = ctx

    def register(self, commands):
        commands.add('role_titles', FUNCTION, self.titles)

    async def titles(self, args, command):
        ctx = self._ctx
        if not ctx.kernel_module_exists_atomic(ROLES):
            return {'titles': {}}
        kind = next((info.function_class for info in ctx.kernel_get_module_public_functions_atomic(ROLES)
                     if info.name == LIST), None)
        if kind == FUNCTION_ASYNC:
            found = await ctx.kernel_call_module_function_async(ROLES, LIST, True)
        elif kind == FUNCTION_ATOMIC:
            found = ctx.kernel_call_module_function_atomic(ROLES, LIST, True)
        elif kind == FUNCTION_NON_ATOMIC:
            found = ctx.kernel_call_module_function_non_atomic(ROLES, LIST, True)
        else:
            return {'titles': {}}
        titles = {}
        for row in found or ():
            if isinstance(row, (list, tuple)) and len(row) >= 4 and isinstance(row[0], str) and isinstance(row[3], dict):
                titles[row[0]] = {str(lang): str(text) for lang, text in row[3].items() if isinstance(text, str) and text}
        return {'titles': titles}
