# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Необязательный пароль: без него рестарт допустим, утраченный секрет не передаётся библиотеке."""
import importlib
from types import SimpleNamespace

from kernel.tools.texts import SECRET_PLACEHOLDER
from tests._support.frames import as_module
from tests.stand.archives._support import ArchivesStandCase


class RestoreSecretsTest(ArchivesStandCase):
    async def restored_tree(self, password=()):
        snapshot = importlib.import_module('modules.archives.snapshot')
        activity = SimpleNamespace(tool_name='archive_tree', arguments=(('archive_path', (self.zip(),)),) + password)
        with as_module('archives'):
            body = snapshot.restore_body(activity)
        self.register(self.kernel, 'restore_probe', body, external=True)
        return await self.text('restore_probe')

    async def test_omitted_optional_password_allows_restart(self):
        text = await self.restored_tree()
        self.assertIn('readme.txt', text)
        self.assertNotIn('interrupted', text)
        self.assert_no_warnings(self.kernel)

    async def test_used_secret_aborts_instead_of_calling_archive_body(self):
        text = await self.restored_tree((('password', SECRET_PLACEHOLDER['en']),))
        self.assertIn('intentionally not saved', text)
        self.assertNotIn('readme.txt', text)
        self.assert_no_warnings(self.kernel)
