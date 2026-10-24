# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «поиск» (ТЗ 2.5 §2.5): `.roles` каждого загруженного модуля; рабочая папка — только по
настройке и по просьбе вызывающего; поиск заново при каждом вызове; коллизии — модуль сильнее рабочей папки, два модуля —
обе роли адресуются `модуль:имя`; битый файл пропускается с WARNING один раз на пару «путь, время изменения»."""
import os

from tests.stand.roles._support import MODULE, SHELF, RolesStandCase, role_text

INVALID = 'roles.role_file_invalid'
DUPLICATE = 'roles.duplicate_role_name'


class CatalogTest(RolesStandCase):
    async def scan(self, include_working_dir=False):
        catalog = self.code('catalog')
        return await catalog.scan_async(self.code('state').CTX, include_working_dir)

    def scan_sync(self, include_working_dir=False):
        return self.code('catalog').scan(self.code('state').CTX, include_working_dir)

    def warnings(self):
        return self.notifications(self.kernel, code=INVALID)

    async def test_module_shelf_role_by_bare_name(self):
        path = self.put_role('coding.md', role_text('coding.python'))
        found = (await self.scan()).find('coding.python')
        self.assertEqual((found.name, found.address, found.source, found.path), ('coding.python', 'coding.python',
                                                                                  SHELF, path))
        self.assertEqual(found.titles['ru'], 'Роль coding.python')
        self.assertEqual(found.description['en'], 'Description of coding.python')

    async def test_find_ignores_case(self):
        self.put_role('coding.md', role_text('Coding.Python'))
        catalog = await self.scan()
        self.assertEqual(catalog.find('coding.python').name, 'Coding.Python')
        self.assertEqual(catalog.find('CODING.PYTHON').name, 'Coding.Python')
        self.assertIsNone(catalog.find('coding'))

    async def test_sync_and_async_scans_agree(self):
        self.put_role('a.md', role_text('a'))
        self.put_role('b.md', role_text('b'))
        self.assertEqual(self.scan_sync().roles, (await self.scan()).roles)

    async def test_only_md_files_count(self):
        self.put_role('notes.txt', role_text('notes'))
        os.makedirs(os.path.join(self.shelf, 'nested.md'))
        self.assertEqual((await self.scan()).roles, ())
        self.assertEqual(self.warnings(), ())

    async def test_working_dir_is_off_by_default(self):
        self.put_workdir_role('local.md', role_text('local'))
        self.assertIsNone((await self.scan(include_working_dir=True)).find('local'), 'настройка выключена')

    async def test_scan_is_fresh_on_every_call(self):
        self.assertIsNone((await self.scan()).find('late'))
        self.put_role('late.md', role_text('late'))
        self.assertIsNotNone((await self.scan()).find('late'))

    async def test_two_modules_with_one_name_are_qualified(self):
        self.put_role('coding.md', role_text('coding'))
        self.put_role('coding.md', role_text('coding'), folder=self.own_shelf)
        catalog = await self.scan()
        self.assertIsNone(catalog.find('coding'), 'голое имя при коллизии ничего не выбирает')
        self.assertEqual(sorted(catalog.ambiguous('coding')), sorted((f'{MODULE}:coding', f'{SHELF}:coding')))
        self.assertEqual(catalog.find(f'{SHELF}:coding').source, SHELF)
        self.assertEqual(catalog.find(f'{MODULE}: CODING').source, MODULE)
        self.assertEqual(sorted(entry.address for entry in catalog.roles), sorted(catalog.ambiguous('coding')))

    async def test_invalid_file_is_skipped_and_warned_once(self):
        self.allow_loud('roles.role_file_invalid')
        path = self.put_role('broken.md', role_text('bro..ken'))
        self.put_role('good.md', role_text('good'))
        for _ in range(3):
            catalog = await self.scan()
            self.assertIsNotNone(catalog.find('good'))
            self.assertEqual(len(catalog.roles), 1)
        self.assertEqual(len(self.warnings()), 1)
        stamp = os.stat(path).st_mtime + 9
        os.utime(path, (stamp, stamp))
        await self.scan()
        self.assertEqual(len(self.warnings()), 2, 'файл изменился — новое предупреждение')

    async def test_duplicate_name_in_one_folder_keeps_the_first_file(self):
        self.allow_loud('roles.duplicate_role_name')
        first = self.put_role('a.md', role_text('coding'))
        second = self.put_role('b.md', role_text('CODING'))
        for _ in range(2):
            catalog = await self.scan()
            self.assertEqual(catalog.find('coding').path, first)
            self.assertEqual(len(catalog.roles), 1)
        self.assertEqual(self.warnings(), (), 'дубль — не «битый файл»')
        duplicates = self.notifications(self.kernel, code=DUPLICATE)
        self.assertEqual(len(duplicates), 1, 'один раз на файл и время изменения')
        text = duplicates[0].payload['text']
        self.assertEqual((duplicates[0].payload['kept'], duplicates[0].payload['skipped']), (first, second))
        for part in ('дубль', 'CODING', first, second):
            self.assertIn(part, text)

    async def test_roles_list_public_function(self):
        path = self.put_role('coding.md', role_text('coding'))
        listed = await self.call_async('roles_list', False)
        self.assertEqual(listed, (('coding', SHELF, path, {'ru': 'Роль coding', 'en': 'Role coding'},
                                   {'ru': 'Описание coding', 'en': 'Description of coding'}),))


class WorkingDirCatalogTest(RolesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        settings = self.code('state').SETTINGS
        self.addCleanup(setattr, settings.scan, 'include_working_dir', settings.scan.include_working_dir)
        settings.scan.include_working_dir = True

    async def scan(self, include_working_dir):
        return await self.code('catalog').scan_async(self.code('state').CTX, include_working_dir)

    async def test_working_dir_when_enabled_and_asked(self):
        path = self.put_workdir_role('local.md', role_text('local'))
        found = (await self.scan(True)).find('local')
        self.assertEqual((found.source, found.path), (self.code('catalog').WORKING_DIR, path))
        self.assertIsNone((await self.scan(False)).find('local'), 'вызывающий не просил')

    async def test_module_beats_working_dir(self):
        shelf = self.put_role('coding.md', role_text('coding'))
        self.put_workdir_role('coding.md', role_text('coding'))
        catalog = await self.scan(True)
        self.assertEqual(catalog.find('coding').path, shelf)
        self.assertEqual(len(catalog.roles), 1, 'роль рабочей папки недоступна')
        self.assertEqual(catalog.ambiguous('coding'), ())

    async def test_missing_working_dir_folder_is_empty(self):
        self.assertEqual((await self.scan(True)).roles, ())
