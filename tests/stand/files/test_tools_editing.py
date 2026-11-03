# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд тулов правки по тексту (арх §7): лестница нечёткого попадания целиком (дословно, отступы, типографика —
движок `patchlib`; подписи номеров, экранирование, Левенштейн — модуль), всё или ничего, кодировка файла,
SEARCH/REPLACE, unified diff на несколько файлов, вставка, строчная форма, dry_run, обрыв после снимка.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os

from kernel.tools.errors import ToolArgumentsError
from tests.stand.files.test_tools_reading import ToolsCase

CODE = '''def greet(name):
    print("Hello, " + name)
    return name


def main():
    greet("world")
'''


class EditCase(ToolsCase):
    def read(self, name, encoding='utf-8'):
        with open(os.path.join(self.workspace, self.rel(name)), 'rb') as handle:
            return handle.read().decode(encoding)


class EditFileTest(EditCase):
    async def test_exact_replace_and_snippet(self):
        self.put('a.py', CODE)
        answer = await self.call('edit_file', path=self.rel('a.py'), old_text='return name', new_text='return name.upper()')
        self.assertIn('return name.upper()', self.read('a.py'))
        self.assertIn('→', answer)

    async def test_indent_and_quotes_forgiven(self):
        self.put('a.py', CODE)
        await self.call('edit_file', path=self.rel('a.py'), old_text='print(“Hello, ” + name)',
                        new_text='print(f"Hello, {name}")')
        self.assertIn('    print(f"Hello, {name}")', self.read('a.py'))

    async def test_number_labels_are_stripped(self):
        self.put('a.py', CODE)
        answer = await self.call('edit_file', path=self.rel('a.py'), old_text='   3→    return name',
                                 new_text='   3→    return None')
        self.assertIn('    return None', self.read('a.py'))
        self.assertIn('line number labels removed', answer, 'отчёт либы (patchlib 0.2) говорит, что подписи сняты')

    async def test_extra_escaping_is_removed(self):
        self.put('a.py', CODE)
        answer = await self.call('edit_file', path=self.rel('a.py'),
                                 old_text='def main():\\n    greet(\\"world\\")', new_text='def main():\n    pass')
        self.assertIn('def main():\n    pass\n', self.read('a.py'))
        self.assertIn('\\n', answer)

    async def test_levenshtein_typo_lands_and_is_announced(self):
        self.put('a.py', CODE)
        answer = await self.call('edit_file', path=self.rel('a.py'), old_text='    print("Helo, " + nme)',
                                 new_text='    print("Hi, " + name)')
        self.assertIn('    print("Hi, " + name)', self.read('a.py'))
        self.assertIn('%', answer)

    async def test_typo_in_part_of_line_keeps_the_rest(self):
        self.put('b.js', 'let total = compute(a);\nreturn value;\n')
        await self.call('edit_file', path=self.rel('b.js'), old_text='retun value', new_text='return result')
        self.assertEqual(self.read('b.js'), 'let total = compute(a);\nreturn result;\n')

    async def test_not_found_leaves_file(self):
        self.put('a.py', CODE)
        answer = await self.call('edit_file', path=self.rel('a.py'), old_text='totally different text here',
                                 new_text='x')
        self.assertEqual(self.read('a.py'), CODE)
        self.assertTrue(answer)

    async def test_ambiguous_and_replace_all(self):
        self.put('d.txt', 'x = 1\ny = 2\nx = 1\n')
        ambiguous = await self.call('edit_file', path=self.rel('d.txt'), old_text='x = 1', new_text='x = 3')
        self.assertEqual(self.read('d.txt'), 'x = 1\ny = 2\nx = 1\n')
        self.assertIn('3', ambiguous)
        await self.call('edit_file', path=self.rel('d.txt'), old_text='x = 1', new_text='x = 3', replace_all='true')
        self.assertEqual(self.read('d.txt'), 'x = 3\ny = 2\nx = 3\n')

    async def test_pair_and_empty_old(self):
        self.put('d.txt', 'a\n')
        with self.assertRaisesRegex(ToolArgumentsError, 'new_text'):   # пара обязательна — отказ ядра до тела
            await self.call('edit_file', path=self.rel('d.txt'), old_text='a')
        empty = await self.call('edit_file', path=self.rel('d.txt'), old_text='', new_text='b')
        self.assertIn('insert_into_file', empty)
        self.assertEqual(self.read('d.txt'), 'a\n')

    async def test_tools_have_few_arguments(self):
        names = {}
        for tool in ('edit_file', 'replace_lines'):
            info, _by_alias = self.kernel.tools.kernel_find_tool_atomic(tool)
            names[tool] = [argument.name for argument in info.arguments]
        self.assertEqual(names['edit_file'], ['path', 'old_text', 'new_text', 'replace_all', 'expected_count',
                                              'dry_run', 'expect', 'encoding'])
        self.assertEqual(names['replace_lines'], ['path', 'from_line', 'to_line', 'text', 'dry_run', 'expect',
                                                  'encoding'])

    async def test_line_form_and_dry_run(self):
        self.put('l.txt', 'one\ntwo\nthree\n')
        diff = await self.call('replace_lines', path=self.rel('l.txt'), from_line='2', to_line='2', text='TWO\n2b',
                               dry_run='true')
        self.assertIn('+TWO', diff)
        self.assertEqual(self.read('l.txt'), 'one\ntwo\nthree\n')
        await self.call('replace_lines', path=self.rel('l.txt'), from_line='2', to_line='2', text='TWO\n2b')
        self.assertEqual(self.read('l.txt'), 'one\nTWO\n2b\nthree\n')
        beyond = await self.call('replace_lines', path=self.rel('l.txt'), from_line='9', to_line='9', text='x')
        self.assertIn('4', beyond)

    async def test_keeps_cp1251_and_crlf(self):
        self.put('w.txt', 'первая строка текста\r\nвторая строка текста\r\n'.encode('cp1251'))
        await self.call('edit_file', path=self.rel('w.txt'), old_text='вторая строка', new_text='новая строка')
        self.assertEqual(self.read('w.txt', 'cp1251'), 'первая строка текста\r\nновая строка текста\r\n')

    async def test_expect_and_restart_abort(self):
        self.put('d.txt', 'a\n')
        stale = await self.call('edit_file', path=self.rel('d.txt'), old_text='a', new_text='b', expect='1:1')
        self.assertIn('1:1', stale)
        self.assertEqual(self.read('d.txt'), 'a\n')
        snapshot = importlib.import_module('modules.files.snapshot')

        class Activity:
            tool_name = 'edit_file'
            arguments = (('path', self.workspace + '/' + self.rel('d.txt')), ('old_text', 'a'), ('new_text', 'b'))

        value, error, _feed = await self.in_tool(snapshot.restore_body(Activity()))
        self.assertIsNone(error)
        self.assertIn('state load', value)
        self.assertEqual(self.read('d.txt'), 'a\n')


class ApplyDiffTest(EditCase):
    async def test_blocks_in_order_all_or_nothing(self):
        self.put('a.py', CODE)
        good = ('<<<<<<< SEARCH\n    return name\n=======\n    return None\n>>>>>>> REPLACE\n'
                '<<<<<<< SEARCH\n:start_line:7\n-------\n    greet("world")\n=======\n    greet("you")\n'
                '>>>>>>> REPLACE\n')
        await self.call('apply_diff', path=self.rel('a.py'), diff=good)
        text = self.read('a.py')
        self.assertIn('return None', text)
        self.assertIn('greet("you")', text)
        bad = ('<<<<<<< SEARCH\n    return None\n=======\n    return 0\n>>>>>>> REPLACE\n'
               '<<<<<<< SEARCH\nno such line at all in this file\n=======\nx\n>>>>>>> REPLACE\n')
        answer = await self.call('apply_diff', path=self.rel('a.py'), diff=bad)
        self.assertEqual(self.read('a.py'), text)
        self.assertIn('2', answer)

    async def test_fuzzy_block(self):
        self.put('a.py', CODE)
        await self.call('apply_diff', path=self.rel('a.py'),
                        diff='<<<<<<< SEARCH\ndef greet(nmae):\n=======\ndef greet(who):\n>>>>>>> REPLACE\n')
        self.assertIn('def greet(who):', self.read('a.py'))


class ApplyPatchTest(EditCase):
    async def test_two_files_create_and_delete(self):
        self.put('p/a.txt', 'one\ntwo\nthree\n')
        self.put('p/gone.txt', 'bye\n')
        patch = ('--- a/a.txt\n+++ b/a.txt\n@@ -1,3 +1,3 @@\n one\n-two\n+TWO\n three\n'
                 '--- /dev/null\n+++ b/new.txt\n@@ -0,0 +1,1 @@\n+fresh\n'
                 '--- a/gone.txt\n+++ /dev/null\n@@ -1 +0,0 @@\n-bye\n')
        answer = await self.call('apply_patch', patch=patch, base=self.rel('p'))
        self.assertEqual(self.read('p/a.txt'), 'one\nTWO\nthree\n', answer)
        self.assertEqual(self.read('p/new.txt'), 'fresh\n')
        self.assertFalse(os.path.exists(os.path.join(self.workspace, self.rel('p/gone.txt'))))

    async def test_failed_hunk_writes_nothing(self):
        self.put('p/a.txt', 'one\ntwo\n')
        self.put('p/b.txt', 'alpha\nbeta\n')
        patch = ('--- a/a.txt\n+++ b/a.txt\n@@ -1,2 +1,2 @@\n one\n-two\n+2\n'
                 '--- a/b.txt\n+++ b/b.txt\n@@ -1,2 +1,2 @@\n gamma\n-delta\n+x\n')
        await self.call('apply_patch', patch=patch, base=self.rel('p'))
        self.assertEqual(self.read('p/a.txt'), 'one\ntwo\n')
        self.assertEqual(self.read('p/b.txt'), 'alpha\nbeta\n')

    async def test_codex_envelope(self):
        self.put('p/c.txt', 'keep\nold\n')
        patch = '*** Begin Patch\n*** Update File: c.txt\n@@\n keep\n-old\n+new\n*** End Patch\n'
        await self.call('apply_patch', patch=patch, base=self.rel('p'))
        self.assertEqual(self.read('p/c.txt'), 'keep\nnew\n')

    async def test_escape_from_base_is_refused(self):
        self.put('p/a.txt', 'x\n')
        patch = '--- a/../../../etc/passwd\n+++ b/../../../etc/passwd\n@@ -1 +1 @@\n-root\n+evil\n'
        answer = await self.call('apply_patch', patch=patch, base=self.rel('p'))
        self.assertTrue(answer)
        self.assertNotIn('evil', answer.replace('-root\n+evil', ''))


class InsertTest(EditCase):
    async def test_insert_at_top_and_after_line(self):
        self.put('i.txt', 'a\nb\n')
        await self.call('insert_into_file', path=self.rel('i.txt'), after_line='0', text='top')
        self.assertEqual(self.read('i.txt'), 'top\na\nb\n')
        await self.call('insert_into_file', path=self.rel('i.txt'), after_line='2', text='mid')
        self.assertEqual(self.read('i.txt'), 'top\na\nmid\nb\n')
        beyond = await self.call('insert_into_file', path=self.rel('i.txt'), after_line='99', text='x')
        self.assertIn('99', beyond)
