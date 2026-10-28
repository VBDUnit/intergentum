# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Роли модуля архивов (`.roles/viewer.md`, `.roles/operator.md`) настоящим модулем ролей: находится поиском без предупреждений,
собирается в сообщения, заголовок лицензии в прозу не попадает, права — тулы модуля и конвенция «вопросы вверх по лестнице», без предупреждений `roles.convention`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import shutil
import tempfile
import unittest

from tests._support.frames import as_module
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase
from tests.stand.archives.test_module import TOOLS

ROLES = 'roles'
ARCHIVES = 'archives'
_SET = []


def roles_and_archives():
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-archives-roles-')
        atexit.register(shutil.rmtree, folder, True)
        for name in (ROLES, ARCHIVES):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET.append(folder)
    return _SET[0]


class RolesTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.addAsyncCleanup(self._shutdown_pool)
        load_modules(self.kernel, roles_and_archives(), {ROLES: {'critical': True}, ARCHIVES: {'critical': True}})

    async def _shutdown_pool(self):
        await self.kernel.multimodal.shutdown_pool_async(emergency=True)

    async def call(self, function, *args):
        with as_module('tester'):
            return await self.kernel.modules.kernel_call_module_function_async(ROLES, function, *args)

    async def test_roles_are_found_and_build(self):
        found = {entry[0] for entry in await self.call('roles_list', False)}
        self.assertTrue({'archives.viewer', 'archives.operator'} <= found, found)
        self.assertEqual(self.notifications(self.kernel, 'roles.role_file_invalid'), ())
        for role, tools in (('archives.viewer', TOOLS[:3]), ('archives.operator', TOOLS)):
            messages = await self.call('roles_build', role)
            text = '\n'.join(chunk.text for message in messages for chunk in message.chunks_non_atomic()
                             if hasattr(chunk, 'text'))
            self.assertIn('finish_task', text)
            self.assertIn('get_alive_parent_id', text)
            self.assertNotIn('SPDX', text)
            for tool in tools:
                self.assertIn(tool, text, tool)
        self.assertEqual(self.notifications(self.kernel, 'roles.convention'), ())
