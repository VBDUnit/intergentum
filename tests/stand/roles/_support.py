# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля ролей (ТЗ 2.5 §7): настоящее ядро с менеджером тулов, настоящий модуль `modules/roles` и
модуль-полка `role_shelf` с папкой `.roles` — их загружают явной дверью из набора (копии папок — одна на процесс
тестов: пакет `modules.roles` живёт в процессе один раз, правило менеджера модулей). Файлы ролей тест пишет в полку и в
рабочую папку сам: поиск ролей читает диск заново при каждом вызове.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from tests._support.frames import as_module
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import A, ToolsAsyncContractCase, as_activity

__all__ = ('RolesStandCase', 'A', 'as_module', 'as_activity', 'MODULE', 'SHELF', 'TESTER', 'role_text')

MODULE = 'roles'
SHELF = 'role_shelf'
TESTER = 'tester'
SOURCE_DIR = os.path.join(ROOT, 'modules', MODULE)
_SET = []

_SHELF_MAIN = '''# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль-полка стенда ролей: ничего не делает, только носит папку `.roles`."""


def init(ctx):
    return None


def unload(ctx):
    return None


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return None
'''


def module_set():
    """Папка набора: копия модуля ролей и модуль-полка — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-roles-')
        atexit.register(shutil.rmtree, folder, True)
        shutil.copytree(SOURCE_DIR, os.path.join(folder, MODULE), ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        shelf = os.path.join(folder, SHELF)
        os.makedirs(os.path.join(shelf, '.roles'))
        with open(os.path.join(shelf, 'main.py'), 'w', encoding='utf-8') as handle:
            handle.write(_SHELF_MAIN)
        _SET.append(folder)
    return _SET[0]


def role_text(name, *, titles=None, description=None, tools=None, deny=None, extra='', prose='You are a test role.\n'):
    """Текст файла роли: шапка строгим YAML между `---` и проза."""
    titles = titles or {'ru': f'Роль {name}', 'en': f'Role {name}'}
    description = description or {'ru': f'Описание {name}', 'en': f'Description of {name}'}
    lines = ['---', f'name: {name}', 'titles:']
    lines += [f'  {language}: {text}' for language, text in titles.items()]
    lines.append('description:')
    lines += [f'  {language}: {text}' for language, text in description.items()]
    if tools is not None:
        lines.append(tools.rstrip('\n'))
    if deny:
        lines.append('deny:')
        lines += [f'  - {name_}' for name_ in deny]
    if extra:
        lines.append(extra.rstrip('\n'))
    lines.append('---')
    return '\n'.join(lines) + '\n' + prose


class RolesStandCase(ToolsAsyncContractCase):
    TABLE = {MODULE: {'critical': True}}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.shelf = os.path.join(module_set(), SHELF, '.roles')
        self.own_shelf = os.path.join(module_set(), MODULE, '.roles')
        for shelf in (self.shelf, self.own_shelf):
            if os.path.isdir(shelf):
                shutil.rmtree(shelf)
            os.makedirs(shelf)
        self.workdir = self.tmp_dir('roles-workdir-')
        self.kernel = self.make_tools_kernel()
        self.acts = self.kernel.activities
        self.tools = self.kernel.tools
        self.kernel.modules.kernel_load_modules_non_atomic(module_set(), self.TABLE)
        with as_module(TESTER):
            self.kernel.globals.kernel_global_set_atomic('working_dir', self.workdir)
        self.room_id, self.root = self.room(self.kernel)

    @staticmethod
    def code(name):
        """Модуль кода ролей из той же копии, что загрузил стенд (`modules.roles.<name>`)."""
        return importlib.import_module(f'modules.{MODULE}.{name}')

    def put_role(self, file_name, text, *, folder=None):
        """Положить файл роли на полку (или в `.roles` рабочей папки) — путь файла."""
        folder = folder or self.shelf
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, file_name)
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write(text)
        return path

    def put_workdir_role(self, file_name, text):
        return self.put_role(file_name, text, folder=os.path.join(self.workdir, '.roles'))

    def call_atomic(self, function, *args):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_atomic(MODULE, function, *args)

    async def call_async(self, function, *args):
        with as_module(TESTER):
            return await self.kernel.modules.kernel_call_module_function_async(MODULE, function, *args)

    def check(self, tree_text, value):
        """Проверить строку деревом утверждений (YAML) — как распознаватель проверяет аргумент."""
        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(tree_text, 'yaml', strict=True)
        return tree.check(value)
