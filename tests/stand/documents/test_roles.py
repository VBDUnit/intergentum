# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Роль модуля документов (`.roles/operator.md`) настоящим модулем ролей: находится поиском без предупреждений,
собирается в сообщения, заголовок лицензии в прозу не попадает, права — ровно на тулы модуля.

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
from tests.stand.documents.test_module import TOOLS

ROLES = 'roles'
DOCUMENTS = 'documents'
_SET = []


def roles_and_documents():
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-documents-roles-')
        atexit.register(shutil.rmtree, folder, True)
        for name in (ROLES, DOCUMENTS):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET.append(folder)
    return _SET[0]


class RolesTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.addAsyncCleanup(self._shutdown_pool)
        load_modules(self.kernel, roles_and_documents(), {ROLES: {'critical': True}, DOCUMENTS: {'critical': True}})

    async def _shutdown_pool(self):
        await self.kernel.multimodal.shutdown_pool_async(emergency=True)

    async def call(self, function, *args):
        with as_module('tester'):
            return await self.kernel.modules.kernel_call_module_function_async(ROLES, function, *args)

    async def test_operator_role_is_found_and_builds(self):
        found = {entry[0] for entry in await self.call('roles_list', False)}
        self.assertIn('documents.operator', found)
        self.assertEqual(self.notifications(self.kernel, 'roles.role_file_invalid'), ())
        messages = await self.call('roles_build', 'documents.operator')
        text = '\n'.join(chunk.text for message in messages for chunk in message.chunks_non_atomic()
                         if hasattr(chunk, 'text'))
        self.assertIn('finish_task', text)
        self.assertNotIn('SPDX', text)
        for tool in TOOLS:
            self.assertIn(tool, text, tool)


if __name__ == '__main__':
    unittest.main()
