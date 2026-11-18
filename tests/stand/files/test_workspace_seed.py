# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стартовые файлы из `.workspace_seed` двух загруженных модулей на настоящих файловых актах."""
import dataclasses
import importlib
import os
from unittest.mock import patch

from kernel.modules.model import ModulesPayload
from tests._support import world
from tests._support.frames import as_module
from tests.base import ROOT
from tests.stand.files._support import FilesStandCase, MODULE, module_set


class _WorkspaceSeedCase(FilesStandCase):
    async def asyncSetUp(self):
        folder, _ = module_set()
        companion = os.path.join(folder, 'dummy')
        world.copy_tree(os.path.join(ROOT, 'tests', '_dummies', 'dummy_module'), companion)
        self.addCleanup(world.remove_tree, companion)
        source = os.path.join(companion, '.workspace_seed')
        for relative, content in {
                'nested/file.xls': 'sheet',
                'nested/other.txt': 'more',
                'sample.csv': 'same name as in files',
                'readme.md/child.txt': 'folder against file',
                'welcome.txt': 'common',
                '.ru/welcome.txt': 'русский',
                '.ru/only-ru.txt': 'только по-русски',
                '.en/welcome.txt': 'English',
                '.en/only-en.txt': 'English only',
                '.de/only-de.txt': 'Deutsch',
        }.items():
            path = os.path.join(source, relative)
            world.makedirs(os.path.dirname(path), exist_ok=True)
            world.write_text(path, content)
        await super().asyncSetUp()
        self.seed = importlib.import_module(f'modules.{MODULE}.workspace_seed')
        self.main = importlib.import_module(f'modules.{MODULE}.main')
        self.api = importlib.import_module(f'modules.{MODULE}.public.api')
        self.base = self.tmp_dir('files-seed-')
        self.target = os.path.join(self.base, 'Intergentum')

    def start(self, *, seed=True, override=''):
        state = self.module_state
        with as_module(MODULE):
            state.CTX.kernel_global_delete_atomic('working_dir')
            settings = state.SETTINGS
            state.SETTINGS = dataclasses.replace(settings, working_dir=dataclasses.replace(
                settings.working_dir, override=override, seed=seed))
            try:
                # Подмена только определения «Документов». Создание, копирование и каталог модулей — настоящие.
                with patch.object(self.api, 'get_known_dir', return_value=self.base):
                    self.main._working_dir(state.CTX)
            finally:
                state.SETTINGS = settings

    async def populate(self):
        with as_module(MODULE):
            modules = self.module_state.CTX.kernel_get_module_names_atomic()
            self.assertEqual(modules, ('files', 'dummy'))
            await self.seed.on_modules_loaded(ModulesPayload(modules=modules))

    def names(self):
        return sorted(os.listdir(self.target))


class WorkspaceSeedTest(_WorkspaceSeedCase):
    KERNEL_OVERRIDES = {'kernel_language': 'ru'}

    async def test_new_folder_gets_two_modules_and_only_matching_language(self):
        self.start()
        self.assertEqual(self.names(), [])
        await self.populate()
        self.assertEqual(self.names(), ['nested', 'only-ru.txt', 'poems.md', 'readme.md', 'sample.csv', 'welcome.txt'])
        self.assertIn('Тютчев', world.read_text(os.path.join(self.target, 'poems.md')))
        self.assertEqual('русский', world.read_text(os.path.join(self.target, 'welcome.txt')))
        self.assertEqual('sheet', world.read_text(os.path.join(self.target, 'nested', 'file.xls')))
        self.assertIn('month,orders', world.read_text(os.path.join(self.target, 'sample.csv')))
        self.assert_no_warnings(self.kernel)

    async def test_existing_default_folder_is_left_alone(self):
        world.makedirs(self.target)
        world.write_text(os.path.join(self.target, 'mine.txt'), 'mine')
        self.start()
        await self.populate()
        self.assertEqual(self.names(), ['mine.txt'])

    async def test_seeding_can_be_switched_off(self):
        self.start(seed=False)
        await self.populate()
        self.assertEqual(self.names(), [])

    async def test_override_is_used_without_creating_or_populating_it(self):
        self.start(override=self.target)
        await self.populate()
        self.assertFalse(os.path.exists(self.target))


class EnglishWorkspaceSeedTest(_WorkspaceSeedCase):
    KERNEL_OVERRIDES = {'kernel_language': 'en'}

    async def test_english_and_existing_entries(self):
        self.start()
        path = os.path.join(self.target, 'nested')
        world.makedirs(path)
        world.write_text(os.path.join(path, 'file.xls'), 'mine')
        world.write_text(os.path.join(self.target, 'sample.csv'), 'my data')
        await self.populate()
        self.assertIn('only-en.txt', self.names())
        self.assertNotIn('only-ru.txt', self.names())
        self.assertEqual('mine', world.read_text(os.path.join(path, 'file.xls')))
        self.assertEqual('more', world.read_text(os.path.join(path, 'other.txt')))
        self.assertEqual('my data', world.read_text(os.path.join(self.target, 'sample.csv')))
        self.assertIn('Shakespeare', world.read_text(os.path.join(self.target, 'poems.md')))
        world.remove(os.path.join(self.target, 'poems.md'))
        await self.populate()
        self.assertNotIn('poems.md', self.names())
        self.assert_no_warnings(self.kernel)
