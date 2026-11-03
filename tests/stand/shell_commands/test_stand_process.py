# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля `shell_commands`: тул `run_process`, вход `stdin` у обоих тулов, метки вывода `script_output` и
утверждения над аргументами программы (письмо сессии графов 02.11). Настоящее ядро, настоящий модуль, настоящие
программы контейнера (`python3` — интерпретатор, которым идут сами тесты; `cat`, `sh`)."""
import os
import shutil
import sys
import unittest

from kernel.rules import CheckContext
from tests.stand.shell_commands._support import PROCESS_TOOL, TOOL, ShellStandCase

#: Программа-зеркало: печатает список своих аргументов `repr`-ом — ровно то, что получил процесс.
ECHO_ARGV = 'import sys; print(repr(sys.argv[1:]))'
#: Текст входа с переводами строк, кавычками и «ёлочками» — должен дойти без порчи.
STDIN_TEXT = 'первая строка «ёлочки»\n"кавычки" и \'апострофы\'; $HOME | & \n\nпоследняя'


class ProcessRegistrationTest(ShellStandCase):
    async def test_flags_are_those_of_the_full_tool(self):
        full = self.kernel.tools.kernel_get_tool_info_atomic(TOOL)
        info = self.kernel.tools.kernel_get_tool_info_atomic(PROCESS_TOOL)
        self.assertTrue(info.external and info.required)
        self.assertEqual(info.group, full.group)
        self.assertEqual(dict(info.meta), dict(full.meta))
        self.assertIs(dict(info.meta).get('only_direct_resolution'), True)
        self.assertEqual(info.default_timeout, full.default_timeout)
        self.assert_no_warnings(self.kernel)


class RunProcessTest(ShellStandCase):
    async def argv_of(self, arguments):
        _, answer = await self.run_process(sys.executable, f'-c\n{ECHO_ARGV}\n{arguments}')
        out = ''.join(self.output_chunks(answer, 'stdout'))
        self.assertIn('[exit code: 0]', self.text_of(answer))
        return out

    async def test_a_line_is_exactly_one_argument(self):
        self.assertEqual(await self.argv_of('a b "c"'), repr(['a b "c"']) + '\n')

    async def test_shell_syntax_is_not_executed(self):
        out = await self.argv_of('; echo hacked')
        self.assertEqual(out, repr(['; echo hacked']) + '\n', 'одна строка — один аргумент, ничего не выполнилось')
        out = await self.argv_of('$(echo hacked) `echo hacked` $HOME *')
        self.assertEqual(out, repr(['$(echo hacked) `echo hacked` $HOME *']) + '\n', 'ни подстановок, ни масок')

    async def test_line_breaks_of_any_os_give_the_same_list(self):
        crlf = await self.argv_of('x y\r\nz\r\n\r\nw')
        lf = await self.argv_of('x y\nz\n\nw')
        cr = await self.argv_of('x y\rz\r\rw')
        self.assertEqual(crlf, repr(['x y', 'z', 'w']) + '\n')
        self.assertEqual(lf, crlf)
        self.assertEqual(cr, crlf)

    async def test_no_arguments(self):
        _, answer = await self.run_process(shutil.which('true') or '/bin/true')
        self.assertIn('[exit code: 0]', self.text_of(answer))
        self.assertEqual(self.output_chunks(answer, 'stdout'), [], 'нет вывода — нет чанка')

    async def test_missing_program_is_a_plain_refusal(self):
        _, answer = await self.run_process(os.path.join(self.work, 'no-such-program'))
        self.assertIn('did not start', self.text_of(answer))
        self.assertTrue(self.notifications(self.kernel, code='shell_commands.process_crashed'))

    async def test_empty_path_is_a_refusal(self):
        _, answer = await self.run_process('  \n')
        self.assertIn('path', self.text_of(answer))

    async def test_working_directory_and_exit_code(self):
        _, answer = await self.run_process(sys.executable, '-c\nimport os, sys; print(os.getcwd()); sys.exit(4)',
                                           working_directory=self.work)
        self.assertEqual(self.output_chunks(answer, 'stdout'), [self.work + '\n'])
        self.assertEqual(self.meta_of(answer, 'shell_commands.exit_code'), 4)
        self.assertIsNone(self.meta_of(answer, 'shell_commands.shell'), 'оболочки нет')


class StdinTest(ShellStandCase):
    async def test_stdin_reaches_the_program(self):
        _, answer = await self.run_process(shutil.which('cat'), stdin=STDIN_TEXT)
        self.assertEqual(self.output_chunks(answer, 'stdout'), [STDIN_TEXT])

    async def test_stdin_reaches_the_shell_command(self):
        _, answer = await self.call('cat', stdin=STDIN_TEXT)
        self.assertEqual(self.output_chunks(answer, 'stdout'), [STDIN_TEXT])
        self.assertIn('[exit code: 0]', self.text_of(answer))

    async def test_large_stdin_does_not_deadlock(self):
        # вход больше трубы ОС, а программа пишет вывод, пока читает: питатель и насосы идут одновременно
        big = ('0123456789abcdef' * 4 + '\n') * 8000          # ~520 КБ
        _, answer = await self.run_process(shutil.which('cat'), stdin=big)
        self.assertIn('[exit code: 0]', self.text_of(answer))
        head, tail = self.output_chunks(answer, 'stdout')
        self.assertTrue(big.startswith(head) and big.endswith(tail), 'голова и хвост — ровно вывод')

    async def test_program_that_does_not_read_stdin(self):
        # программа вышла, не читая вход: «труба закрыта» — обычная семантика, не сбой и не зависание
        big = 'x' * 300000
        _, answer = await self.run_process(shutil.which('true') or '/bin/true', stdin=big)
        self.assertIn('[exit code: 0]', self.text_of(answer))

    async def test_without_stdin_input_is_closed(self):
        _, answer = await self.run_process(shutil.which('cat'))
        self.assertIn('[exit code: 0]', self.text_of(answer))
        self.assertEqual(self.output_chunks(answer, 'stdout'), [])


class ScriptOutputTest(ShellStandCase):
    async def test_stdout_and_stderr_are_separate_labelled_chunks(self):
        _, answer = await self.call('echo OUT; echo ERR 1>&2; exit 2')
        self.assertEqual(self.output_chunks(answer, 'stdout'), ['OUT\n'])
        self.assertEqual(self.output_chunks(answer, 'stderr'), ['ERR\n'])
        unlabelled = self.unlabelled_texts(answer)
        self.assertIn('[exit code: 2]', unlabelled, 'код завершения — своим чанком без метки')
        self.assertIn('[stderr]', unlabelled, 'заголовок потока ошибок — своим чанком без метки')

    async def test_run_process_labels_too(self):
        _, answer = await self.run_process(sys.executable,
                                           '-c\nimport sys; sys.stdout.write("A"); sys.stderr.write("B")')
        self.assertEqual(self.output_chunks(answer, 'stdout'), ['A'])
        self.assertEqual(self.output_chunks(answer, 'stderr'), ['B'])

    async def test_no_output_no_chunk(self):
        _, answer = await self.call('true')
        self.assertEqual(self.output_chunks(answer, 'stdout') + self.output_chunks(answer, 'stderr'), [])

    async def test_trimmed_output_keeps_labels_on_the_text(self):
        _, answer = await self.call('yes abcde | head -n 20000')
        labelled = self.output_chunks(answer, 'stdout')
        self.assertEqual(len(labelled), 2, 'голова и хвост — меченые')
        self.assertTrue(all(set(piece) <= set('abcde\n') for piece in labelled), 'в меченых — только вывод')
        self.assertTrue(any('trimmed' in text for text in self.unlabelled_texts(answer)), 'пометка — без метки')


class ProcessAssertionsTest(ShellStandCase):
    def check(self, spec, value):
        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(spec, format='structure', strict=True)
        return tree.check(value, CheckContext(reason_depth=-1, language='en'))

    async def test_each_argument_sees_the_same_list_as_the_tool(self):
        listed = {'assert': 'process_arguments.each',
                  'inner': {'assert': 'str.value_in', 'values': ['-O2', 'main.cpp', 'a b "c"']}}
        self.assertIs(self.check(listed, '-O2\r\nmain.cpp\n\na b "c"\n'), True)
        self.assertIn('failed', str(self.check(listed, '-O2\n; rm -rf ~')))
        no_options = {'assert': 'process_arguments.each',
                      'inner': {'assert': 'bool.not', 'inner': {'assert': 'str.starts_with', 'prefix': '-'}}}
        self.assertIs(self.check(no_options, 'file.txt\nother'), True)
        self.assertIsNot(self.check(no_options, 'file.txt\n--eval'), True)

    async def test_count_and_prefix(self):
        count = {'assert': 'process_arguments.count_in_range', 'min': 1, 'max': 2}
        self.assertIs(self.check(count, 'a\n\nb\n'), True)
        self.assertIn('3 program arguments', str(self.check(count, 'a\nb\nc')))
        self.assertIn('0 program arguments', str(self.check(count, '')))
        prefix = {'assert': 'process_arguments.starts_with', 'prefix': ['-c', 'build']}
        self.assertIs(self.check(prefix, '-c\r\nbuild\nanything'), True)
        self.assertIsNot(self.check(prefix, 'build\n-c'), True)

    async def test_not_a_text_is_a_reason(self):
        count = {'assert': 'process_arguments.count_in_range', 'max': 2}
        self.assertIn('not a text', str(self.check(count, 5)))


class SplitTest(unittest.TestCase):
    def test_split_rules(self):
        from modules.shell_commands.process_arguments import split
        self.assertEqual(split(None), [])
        self.assertEqual(split(''), [])
        self.assertEqual(split('a b "c"'), ['a b "c"'])
        self.assertEqual(split('x\r\ny\rz\n\n w '), ['x', 'y', 'z', ' w '])


if __name__ == '__main__':
    unittest.main()
