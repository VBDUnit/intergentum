# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Первое наполнение рабочей папки (решение владельца 30.10): папку по умолчанию `<Документы>/Intergentum` модуль
создаёт и, только если её не было, кладёт в неё стартовые файлы из `data/workspace_seed/`: всё из `root/`, затем
поверх — подпапку языка системы (одноимённые файлы заменяются); языка нет среди подпапок — язык по умолчанию
`[working_dir].seed_default_language` (`en`). Существующую папку модуль не трогает."""
import dataclasses
import importlib
import os

from tests._support import world
from tests.stand.files._support import FilesStandCase, MODULE


class WorkspaceSeedTest(FilesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.seed = importlib.import_module(f'modules.{MODULE}.workspace_seed')
        self.base = self.tmp_dir('files-seed-')

    def names(self, folder):
        return sorted(os.listdir(folder))

    def text(self, *parts):
        return world.read_text(os.path.join(*parts))

    async def test_default_name_is_intergentum(self):
        self.assertEqual(self.module_state.SETTINGS.working_dir.default_name, 'Intergentum')

    async def test_a_new_folder_gets_root_then_its_language(self):
        target = os.path.join(self.base, 'Intergentum')
        self.assertTrue(self.seed.ensure(target, 'ru'))
        self.assertEqual(self.names(target), ['poems.md', 'readme.md', 'sample.csv'])
        self.assertIn('рабочая папка', self.text(target, 'readme.md'))
        self.assertIn('Тютчев', self.text(target, 'poems.md'))
        self.assertIn('month,orders', self.text(target, 'sample.csv'), 'общее для всех языков — из root')

    async def test_an_unknown_language_takes_the_default(self):
        target = os.path.join(self.base, 'Intergentum')
        self.seed.ensure(target, 'de')
        self.assertIn('working folder', self.text(target, 'readme.md'))
        self.assertIn('Shakespeare', self.text(target, 'poems.md'))

    async def test_the_language_replaces_a_root_file_of_the_same_name(self):
        source = os.path.join(self.base, 'seed')
        for folder, name, body in (('root', 'readme.md', 'common'), ('root', 'only_root.txt', 'r'),
                                   ('fr', 'readme.md', 'français')):
            world.makedirs(os.path.join(source, folder), exist_ok=True)
            world.write_text(os.path.join(source, folder, name), body)
        target = os.path.join(self.base, 'Intergentum')
        self.seed.ensure(target, 'fr', source=source)
        self.assertEqual(self.text(target, 'readme.md'), 'français', 'одноимённый файл языка заменяет общий')
        self.assertEqual(self.text(target, 'only_root.txt'), 'r')

    async def test_an_existing_folder_is_left_alone(self):
        target = os.path.join(self.base, 'Intergentum')
        world.makedirs(target)
        world.write_text(os.path.join(target, 'mine.txt'), 'моё')
        self.assertFalse(self.seed.ensure(target, 'ru'), 'папка была — не наполняется')
        self.assertEqual(self.names(target), ['mine.txt'])

    async def test_seeding_can_be_switched_off(self):
        settings = self.module_state.SETTINGS
        self.module_state.SETTINGS = dataclasses.replace(
            settings, working_dir=dataclasses.replace(settings.working_dir, seed=False))
        try:
            target = os.path.join(self.base, 'Intergentum')
            self.assertFalse(self.seed.ensure(target, 'ru'))
            self.assertEqual(self.names(target), [], 'папка создана, но пустая')
        finally:
            self.module_state.SETTINGS = settings
