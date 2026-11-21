# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд утверждений модуля работы с файлами (арх §11): деревья движка правил ядра над путями и файлами — истина,
провал с причиной, асинхронный вид у тех, что смотрят на файл, синхронные строковые, прозы на двух языках.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import zlib

from kernel.rules import CheckContext
from tests.stand.files.test_tools_reading import ToolsCase


class AssertionsTest(ToolsCase):
    def tree(self, spec):
        return self.kernel.rules.kernel_parse_assertion_tree_non_atomic(spec, format='structure', strict=True)

    async def check(self, spec, argument):
        return await self.tree(spec).check_async(argument, CheckContext(reason_depth=-1, language='en'))

    async def test_paths_inside_and_starts(self):
        base = self.workspace
        inside = {'assert': 'path.inside', 'dir': base}
        self.assertIs(await self.check(inside, self.rel('x.txt')), True)
        self.assertIsNot(await self.check(inside, '/etc/passwd'), True)
        self.assertIn('leaves', str(await self.check(inside, '../../outside')))
        starts = {'assert': 'path.starts_with', 'prefix': base + '/' + self.rel()}
        self.assertIs(await self.check(starts, self.rel('a/b')), True)
        self.assertIsNot(await self.check(starts, 'other/a'), True)

    async def test_existence_kinds(self):
        self.put('f.txt', 'x')
        self.assertIs(await self.check({'assert': 'path.exists'}, self.rel('f.txt')), True)
        self.assertIs(await self.check({'assert': 'path.is_file'}, self.rel('f.txt')), True)
        self.assertIs(await self.check({'assert': 'path.is_dir'}, self.rel()), True)
        self.assertIn('does not exist', str(await self.check({'assert': 'path.exists'}, self.rel('none'))))
        self.assertIsNot(await self.check({'assert': 'path.is_dir'}, self.rel('f.txt')), True)

    async def test_sync_string_assertions(self):
        ext = self.tree({'assert': 'path.ext_in', 'list': 'py; md'})
        self.assertTrue(ext.is_sync_allowed)
        self.assertIs(ext.check('src/a.PY', CheckContext(language='en')), True)
        self.assertIsNot(ext.check('src/a.txt', CheckContext(language='en')), True)
        glob = self.tree({'assert': 'path.matches_glob', 'glob': 'test_*.py', 'case': 'sensitive'})
        self.assertIs(glob.check('tests/test_x.py', CheckContext()), True)
        self.assertIsNot(glob.check('tests/Test_x.py', CheckContext()), True)
        self.assertFalse(self.tree({'assert': 'path.exists'}).is_sync_allowed)

    async def test_virtual_and_real(self):
        self.assertIs(await self.check({'assert': 'path.on_virtual'}, '/mnt/attachments_in_feed_as_files/agent_fixture/temp/x.txt'), True)
        self.assertIs(await self.check({'assert': 'path.on_real'}, self.rel('x.txt')), True)
        self.assertIsNot(await self.check({'assert': 'path.on_real'}, '/mnt/attachments_in_feed_as_files/agent_fixture/x.txt'), True)

    async def test_a_relative_path_is_judged_from_the_working_folder_like_the_tool(self):
        """Право судит фактический путь (арх §11): тул разрешает относительный путь от рабочей папки, значит и
        `path.inside(dir)` канонизирует аргумент от рабочей папки, а не от `dir`. Иначе при `dir` = подпапке путь `x`
        проходит право как `подпапка/x`, а тул пишет `рабочая/x` — мимо подпапки (разбор прав 02.11, дыра Д2)."""
        sub = self.workspace + '/' + self.rel('reports')
        inside = {'assert': 'path.inside', 'dir': sub}
        self.assertIsNot(await self.check(inside, 'x.txt'), True, 'тул запишет x.txt в рабочую папку, не в reports')
        self.assertIs(await self.check(inside, self.rel('reports/x.txt')), True)
        self.assertIs(await self.check(inside, sub + '/x.txt'), True, 'абсолютный — как есть')
        self.assertIsNot(await self.check(inside, self.rel('other/x.txt')), True)

    async def test_a_ram_disk_path_is_virtual(self):
        """Путь на виртуальном диске в ОЗУ — виртуальный: судим по фактическому исполнению (арх §11, таблица
        утверждений: «путь на shading-диске — виртуальный»); не только лентовые точки (разбор прав 02.11, дыра Д1)."""
        self.assertIn('/ramx', await self.call('create_virtual_disk', name='/ramx', size='2MB', children_visible='false'))

        async def judge():          # от имени хозяина диска (приватный том виден только ему), как при проверке права
            return (await self.check({'assert': 'path.on_virtual'}, '/ramx/notes.txt'),
                    await self.check({'assert': 'path.on_real'}, '/ramx/notes.txt'))
        value, error, _feed = await self.in_tool(judge)
        self.assertIsNone(error)
        virtual, real = value
        self.assertIs(virtual, True)
        self.assertIsNot(real, True)
        self.assertIsNot(await self.check({'assert': 'path.on_virtual'}, '/ramx/notes.txt'), True,
                         'не хозяину приватный том не виден — путь уходит на реальный носитель')

    async def test_case_twins(self):
        self.put('Twin/a.txt', 'a')
        self.put('twin/b.txt', 'b')
        reason = await self.check({'assert': 'path.no_case_twins'}, self.rel('Twin/a.txt'))
        self.assertIn('case twin', str(reason))
        self.assertIs(await self.check({'assert': 'path.no_case_twins'}, self.rel('Twin')[:-4] + 'f'), True)

    async def test_binary_and_sizes(self):
        data = b'\x89PNG\r\n\x1a\n' + bytes(100) + b'TAIL'
        self.put('p.bin', data)
        path = self.rel('p.bin')
        self.assertIs(await self.check({'assert': 'binary.signature_matches', 'signature': '89504e47'}, path), True)
        self.assertIsNot(await self.check({'assert': 'binary.signature_matches', 'signature': '25504446'}, path), True)
        self.assertIs(await self.check({'assert': 'binary.contains_signature', 'signature': '5441494c'}, path), True)
        self.assertIsNot(await self.check({'assert': 'binary.head_contains_signature', 'head_bytes': 16,
                                           'signature': '5441494c'}, path), True)
        self.assertIs(await self.check({'assert': 'file.size_le', 'max': len(data)}, path), True)
        self.assertIsNot(await self.check({'assert': 'file.size_le', 'max': 10}, path), True)
        self.assertIs(await self.check({'assert': 'file.crc32_equals', 'crc': f'{zlib.crc32(data):08x}'}, path), True)
        self.assertIs(await self.check({'assert': 'file.is_binary'}, path), True)
        self.put('z.bin', bytes(64))
        self.assertIs(await self.check({'assert': 'binary.filled_with'}, self.rel('z.bin')), True)
        self.put('t.txt', 'просто текст')
        self.assertIs(await self.check({'assert': 'file.is_text'}, self.rel('t.txt')), True)

    async def test_canonical_assert_composite_and_prose(self):
        tree = self.tree({'assert': 'path.canonical_assert',
                          'inner': {'assert': 'str.starts_with', 'prefix': self.workspace}})
        self.assertIs(await tree.check_async(self.rel('a/../b'), CheckContext(language='en')), True)
        self.assertIn('working folder', tree.prose('en'))
        self.assertIn('рабочей папки', tree.prose('ru'))


    async def test_patch_each_target(self):
        """Права на цели патча до запуска: каждая цель (обе стороны переименования) — вложенным деревом."""
        inside = {'assert': 'patch.each_target', 'inner': {'assert': 'path.inside', 'dir': self.workspace},
                  'base': self.rel()}
        two = ('--- a/x.txt\n+++ b/x.txt\n@@ -1 +1 @@\n-a\n+b\n'
               '--- a/sub/y.txt\n+++ b/sub/y.txt\n@@ -1 +1 @@\n-c\n+d\n')
        self.assertIs(await self.check(inside, two), True)
        escape = '--- a/../../../etc/passwd\n+++ b/../../../etc/passwd\n@@ -1 +1 @@\n-a\n+b\n'
        self.assertIsNot(await self.check(inside, escape), True)
        rename = ('diff --git a/x.txt b/../../out.txt\nsimilarity index 100%\nrename from x.txt\n'
                  'rename to ../../out.txt\n')
        self.assertIsNot(await self.check(inside, rename), True, 'вторая сторона переименования — тоже цель')
        self.assertIn('parse', str(await self.check(inside, 'это не патч')))
        named = {'assert': 'patch.each_target', 'base': self.rel(), 'strip': '1',
                 'inner': {'assert': 'path.ext_in', 'list': 'txt'}}
        self.assertIs(await self.check(named, two), True)
        self.assertIn('x.txt', str(await self.check({**named, 'inner': {'assert': 'path.ext_in', 'list': 'md'}},
                                                    two)))

class ConvertersTest(ToolsCase):
    def effector(self, name):
        return self.kernel.multimodal.kernel_get_effector_atomic(name)

    async def test_binary_to_text_and_back(self):
        from tests._support.frames import as_module
        with as_module('tester'):
            chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
                'текст в windows-1251 для распознавания кодировки'.encode('cp1251'), extension='txt')
            text = await self.effector('converter_binary_to_text').invoke_async(chunk, {})
            self.assertEqual(text.text, 'текст в windows-1251 для распознавания кодировки')
            forced = await self.effector('converter_binary_to_text').invoke_async(chunk, {'encoding': 'latin-1'})
            self.assertNotEqual(forced.text, text.text)
            binary = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(bytes(range(256)))
            with self.assertRaises(Exception):
                await self.effector('converter_binary_to_text').invoke_async(binary, {})
            back = await self.effector('converter_text_to_binary').invoke_async(text, {'encoding': 'cp866'})
            self.assertEqual(bytes(await back.read_all_async()), text.text.encode('cp866'))
