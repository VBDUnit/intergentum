# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля `shell_commands` (навык `modules` §13): настоящее ядро, настоящий модуль, настоящий bash контейнера.

Тяжёлых сценариев (снятие по таймауту с деревом процессов) здесь нет — они дольше и оставлены на отдельный прогон;
стенд проверяет регистрации, вывод и код, обрезку, закрытый вход, защиту хешем, утверждения, отсутствие оболочек и
обрыв по снимку."""
import hashlib
import importlib
import unittest

from kernel.rules import CheckContext
from tests._support.frames import as_module
from tests._support.module_packages import load_modules
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase
from tests.stand.shell_commands._support import MODULE, TOOL, ShellStandCase, module_set

ASSERTIONS = {'shell_command.uses_only_listed', 'shell_command.is_plain_chain_of_listed',
              'shell_command.is_single_listed', 'process_arguments.each', 'process_arguments.count_in_range',
              'process_arguments.starts_with'}


class RegistrationsTest(ShellStandCase):
    async def test_registrations_follow_the_canon(self):
        info = self.kernel.tools.kernel_get_tool_info_atomic(TOOL)
        self.assertTrue(info.external and info.required)
        self.assertNotIn('# Input and output', info.help.root.body('en').text)
        for address in ('Input and output', 'Script verification'):
            self.assertTrue(info.help.trace(address)[1], address)
        meta = dict(info.meta)
        self.assertIs(meta.get('only_direct_resolution'), True)
        self.assertEqual(tuple(meta.get('auto_export_mark')), ('external_code', 'filesystem'))
        self.assertEqual(info.group, 'executable')
        self.assertFalse(self.kernel.tools.kernel_tool_exists_atomic('run_shell_command'),
                         'безопасная оболочка — другой модуль')
        assertions = {a.name: a for a in self.kernel.rules.kernel_get_assertions_atomic() if a.owner == MODULE}
        self.assertEqual(set(assertions), ASSERTIONS)
        self.assertTrue(all(a.sync_allowed for a in assertions.values()))
        self.assert_no_warnings(self.kernel)

    async def test_unload_leaves_no_registrations_behind(self):
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())


class RunTest(ShellStandCase):
    async def test_stdout_and_stderr_with_exit_code_and_marks(self):
        messages, answer = await self.call('echo OUT; echo ERR 1>&2')
        feed = self.feed_text(messages)
        self.assertIn('OUT', feed)
        self.assertIn('ERR', feed)
        self.assertIn('[stderr]', feed, 'поток ошибок помечен иначе, чем результат')
        self.assertIn('[exit code: 0]', self.text_of(answer))
        self.assertEqual(self.meta_of(answer, 'shell_commands.exit_code'), 0)
        self.assertEqual(self.meta_of(answer, 'shell_commands.shell'), 'bash')
        self.assertEqual(self.meta_of(answer, 'import'), MODULE)
        # import на каждом сообщении потока вывода (гейт распознавателя их не сканирует); messages[0] — аргументы
        # вызова (их пишет ядро, в тексте есть «OUT»/«ERR» из строки команды) — не из вывода, пропускаем
        streamed = [m for m in messages[1:] if 'OUT' in self.text_of(m) or 'ERR' in self.text_of(m)]
        self.assertTrue(streamed and all(self.meta_of(m, 'import') == MODULE for m in streamed))
        self.assert_no_warnings(self.kernel)

    async def test_nonzero_exit_is_a_plain_answer(self):
        _, answer = await self.call('exit 3')
        self.assertIn('[exit code: 3]', self.text_of(answer))
        self.assertEqual(self.meta_of(answer, 'shell_commands.exit_code'), 3)
        self.assertEqual(self.notifications(self.kernel, code='shell_commands.nonzero_exit')[0].payload['code'], 3)

    async def test_large_output_is_trimmed_in_the_answer(self):
        _, answer = await self.call("yes abcde | head -n 20000")
        text = self.text_of(answer)
        self.assertLess(len(text), 60000, 'ответ обрезан до потолка, а не весь вывод')
        self.assertIn('trimmed', text + ' ')
        self.assertTrue(self.notifications(self.kernel, code='shell_commands.output_truncated'))

    async def test_command_waiting_for_input_does_not_hang(self):
        # вход закрыт сразу (В6): `cat` без ввода читает конец потока и выходит, а не висит до таймаута
        _, answer = await self.call('cat')
        self.assertIn('[exit code: 0]', self.text_of(answer))
        self.assert_no_warnings(self.kernel)

    async def test_working_directory_is_honoured(self):
        _, answer = await self.call('pwd', working_directory=self.work)
        self.assertIn(self.work, self.text_of(answer))


class WindowsPathTest(ShellStandCase):
    """Рабочая папка и `working_directory` с диском Windows — абсолютные (дверь ядра `kernel_is_absolute_path_atomic`;
    было «начинается с /» и `os.path.isabs` по ОС машины: на Windows рабочая папка молча не подхватывалась)."""

    async def test_windows_working_dir_is_taken_and_absolute_working_directory_is_kept(self):
        run = importlib.import_module(f'modules.{MODULE}.tools.run')
        with as_module('tester'):
            self.kernel.globals.kernel_global_set_atomic('working_dir', 'C:\\Users\\user\\Documents')
        self.assertEqual(run._resolve_cwd(None), 'C:\\Users\\user\\Documents')
        self.assertEqual(run._resolve_cwd('D:\\data'), 'D:\\data')
        self.assertTrue(run._resolve_cwd('notes').startswith('C:\\Users\\user\\Documents'))
        self.assertTrue(run._resolve_cwd('notes').endswith('notes'))


class HashTest(ShellStandCase):
    def _script(self, name, body):
        self.put(name, body.encode('utf-8'))
        import os
        return os.path.join(self.work, name)

    async def test_matching_hash_runs_the_script(self):
        body = 'echo HASHED\n'
        path = self._script('ok.sh', body)
        digest = hashlib.sha256(body.encode('utf-8')).hexdigest()
        _, answer = await self.call(path, file_hash=digest)
        self.assertIn('HASHED', self.text_of(answer))
        self.assertIn('[exit code: 0]', self.text_of(answer))

    async def test_mismatching_hash_does_not_run(self):
        path = self._script('tampered.sh', 'echo SHOULD_NOT_RUN\n')
        _, answer = await self.call(path, file_hash='0' * 64)
        text = self.text_of(answer)
        self.assertNotIn('SHOULD_NOT_RUN', text)
        self.assertIn('hash', text.lower())
        self.assertTrue(self.notifications(self.kernel, code='shell_commands.hash_mismatch'))

    async def test_missing_file_for_hash_is_a_refusal(self):
        import os
        _, answer = await self.call(os.path.join(self.work, 'nope.sh'), file_hash='0' * 64)
        self.assertIn('no file', self.text_of(answer).lower().replace('нет файла', 'no file'))


class AssertionsTest(ShellStandCase):
    def check(self, spec, line):
        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(spec, format='structure', strict=True)
        return tree.check(line, CheckContext(reason_depth=-1, language='en'))

    async def test_three_levels_of_strictness(self):
        only = {'assert': 'shell_command.uses_only_listed', 'allowed': ['echo', 'wc']}
        self.assertIs(self.check(only, 'echo a | wc -l'), True)
        self.assertIn('outside the list', str(self.check(only, 'echo a | grep a')))
        self.assertIn('does not parse', str(self.check(only, 'echo "a')))
        plain = {'assert': 'shell_command.is_plain_chain_of_listed', 'allowed': ['echo', 'wc']}
        self.assertIs(self.check(plain, 'echo a | wc'), True)
        self.assertIn('plain chain', str(self.check(plain, 'echo $(whoami)')))
        self.assertIn('plain chain', str(self.check(plain, 'echo a > f')))
        single = {'assert': 'shell_command.is_single_listed', 'allowed': ['echo']}
        self.assertIs(self.check(single, 'echo a'), True)
        self.assertIsNot(self.check(single, 'echo a | echo b'), True)

    async def test_quotes_are_understood(self):
        # вертикальная черта в кавычках — часть шаблона, а не конвейер: отказывать здесь хуже, чем пропускать
        plain = {'assert': 'shell_command.is_plain_chain_of_listed', 'allowed': ['grep']}
        self.assertIs(self.check(plain, 'grep "a|b" file'), True)


class NoShellTest(ToolsAsyncContractCase):
    """Среда без оболочек (арх §4): тул не регистрируется, оповещение ERROR — вместо падения при первом вызове."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self._env = importlib.import_module(f'modules.{MODULE}.environment')
        self._orig = self._env.discover
        self._env.discover = lambda ctx, settings: None
        self.kernel = self.make_tools_kernel()
        load_modules(self.kernel, module_set(), {MODULE: {'critical': True}})

    async def asyncTearDown(self):
        self._env.discover = self._orig
        await super().asyncTearDown()

    async def test_tool_not_registered_and_error(self):
        self.assertFalse(self.kernel.tools.kernel_tool_exists_atomic(TOOL))
        self.assertTrue(self.notifications(self.kernel, code='shell_commands.no_shell_found'))


class SnapshotTest(ShellStandCase):
    async def test_restore_aborts(self):
        from modules.shell_commands import snapshot
        body = snapshot.restore_body(object())
        text = await body()
        self.assertTrue(text)


if __name__ == '__main__':
    unittest.main()
