# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Роли модуля изображений (`.roles/`) настоящим модулем ролей: набор из `roles` и `images`; роли `images.viewer` и
`images.operator` находятся поиском без предупреждений о файлах, собираются в сообщения, а заголовок лицензии (YAML-
комментарий шапки) в прозу роли не попадает.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import shutil
import tempfile
import unittest

from tests._support.fixtures import forget_foreign_packages
from tests._support.frames import as_module
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase

ROLES = 'roles'
IMAGES = 'images'
_SET = []


def roles_and_images():
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-images-roles-')
        atexit.register(shutil.rmtree, folder, True)
        for name in (ROLES, IMAGES):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET.append(folder)
    return _SET[0]


class RolesTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.addAsyncCleanup(self._shutdown_pool)
        forget_foreign_packages(roles_and_images())
        self.kernel.modules.kernel_load_modules_non_atomic(
            roles_and_images(), {ROLES: {'critical': True}, IMAGES: {'critical': True}})

    async def _shutdown_pool(self):
        await self.kernel.multimodal.shutdown_pool_async(emergency=True)

    async def call(self, function, *args):
        with as_module('tester'):
            return await self.kernel.modules.kernel_call_module_function_async(ROLES, function, *args)

    async def test_roles_are_found_and_build_without_the_license_header(self):
        found = {entry[0] for entry in await self.call('roles_list', False)}
        self.assertTrue({'images.viewer', 'images.operator'} <= found, found)
        self.assertEqual(self.notifications(self.kernel, 'roles.role_file_invalid'), ())
        for role in ('images.viewer', 'images.operator'):
            with self.subTest(role=role):
                messages = await self.call('roles_build', role)
                text = '\n'.join(chunk.text for message in messages for chunk in message.chunks_non_atomic()
                                 if hasattr(chunk, 'text'))
                self.assertIn('finish_task', text)
                self.assertNotIn('SPDX', text)
                self.assertIn('write only png, apng, jpeg and gif', text)      # общая инструкция семейства тулов


if __name__ == '__main__':
    unittest.main()
