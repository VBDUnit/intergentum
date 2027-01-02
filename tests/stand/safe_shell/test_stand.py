# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля безопасной оболочки: регистрации по канону, прогон строк, файлы под объявленными путями и мимо них,
отказы, утверждения, публичные функции, резолвер описания, состав команд, снимок, всё — актами."""
import asyncio
import importlib
import os
import types
import unittest

from kernel.acts.model import ACT_RUN_AFTER, ACT_RUN_BEFORE, ASYNC_ACT_RUN_AFTER
from kernel.modules.model import FUNCTION_NON_ATOMIC
from kernel.rules import CheckContext
from tests._support.frames import as_module
from tests._support.settings import write_settings_async
from tests._support.waiting import wait_until_async
from tests.stand.safe_shell._support import MODULE, ShellStandCase

ASSERTIONS = {'safe_shell.system_font_read', 'safe_shell.command_is_baseline', 'safe_shell.line_uses_only_listed', 'safe_shell.line_is_single_listed', 'safe_shell.line_has_no_constructs'}
PUBLIC = {'safe_shell_parse_line', 'get_tool_description_variable_value'}
BUILTIN = {'echo', 'wc', 'head', 'tail', 'sort', 'uniq', 'grep', 'sed', 'cat', 'ls', 'find', 'mkdir', 'mv', 'cp', 'rm',
           'cut', 'dir', 'pwd', 'cd'}


class RegistrationsTest(ShellStandCase):
    async def test_registrations_follow_the_canon(self):
        tool = self.kernel.tools.kernel_get_tool_info_atomic('run_shell_command')
        meta = dict(tool.meta)
        self.assertEqual((tool.owner, tool.group, tool.external, tool.required, tool.default_timeout),
                         (MODULE, 'shell', True, True, 600))
        self.assertEqual(meta['auto_export_mark'], ('external_code', 'filesystem'))
        self.assertEqual(meta['auto_import_mark'], ('external_code', 'filesystem'))
        self.assertEqual([a.name for a in tool.arguments], ['line', 'commands', 'paths', 'context', 'attachments'])
        self.assertEqual(tool.arguments[-1].kind, 'chunks')
        self.assertIn('$FEED_ATTACHMENTS_DIR', tool.description['en'].split('{{#lod}}')[-1])
        assertions = {a.name: a for a in self.kernel.rules.kernel_get_assertions_atomic() if a.owner == MODULE}
        self.assertEqual(set(assertions), ASSERTIONS)
        self.assertTrue(all(a.sync_allowed for a in assertions.values()))
        functions = self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)
        self.assertEqual({f.name for f in functions}, PUBLIC)
        self.assertTrue(all(f.function_class == FUNCTION_NON_ATOMIC for f in functions))
        self.assertIsNotNone(self.kernel.acts.kernel_get_act_atomic('fs.file.link_info'))
        self.assertTrue(BUILTIN <= set(self.module_state.COMMANDS))
        self.assert_no_warnings(self.kernel)

    async def test_unload_leaves_no_registrations_behind(self):
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())

    async def test_shutdown_with_a_live_worker_closes_it_quietly(self):
        """Настоящее завершение системы при живом процессе оболочки: подготовка к выгрузке закрывает хост и снимает
        процесс с пределом ожидания — без новой задачи (выгружающемуся модулю ядро задач не даёт), без шума."""
        self.assertIn('[exit code: 0]', self.text_of(await self.call('echo hi', 'echo')))
        await self.kernel.kernel_shutdown_async(0)
        self.assert_no_warnings(self.kernel)


class DoorWaitTest(ShellStandCase):
    """Ожидание с пределом двери хоста — в задаче вызывающего, срок стережёт сторож хоста."""

    async def test_deadline_raises_timeout_and_the_task_lives_on(self):
        door = self.module_state.DOOR
        with self.assertRaises(TimeoutError):
            await door.wait_for(door.sleep(30), 1)
        await asyncio.sleep(0)                      # отмена снята: следующая точка ожидания не падает
        self.assertEqual(asyncio.current_task().cancelling(), 0)
        self.assertEqual(await door.wait_for(asyncio.sleep(0, result='done'), 5), 'done')

    async def test_parallel_waits_keep_their_own_deadlines(self):
        door = self.module_state.DOOR

        async def short():
            with self.assertRaises(TimeoutError):
                await door.wait_for(door.sleep(30), 1)
            return 'short'

        async def long():
            return await door.wait_for(door.sleep(2), 20)

        self.assertEqual(await asyncio.gather(short(), long()), ['short', None])
        self.assert_no_warnings(self.kernel)


class RunTest(ShellStandCase):
    async def test_pipeline_output_exit_code_and_marks(self):
        answer = await self.call('echo hello | wc -c', 'echo, wc')
        text = self.text_of(answer)
        self.assertEqual(text.splitlines()[0].strip(), '6')
        self.assertIn('[exit code: 0]', text)
        self.assertEqual(self.meta_of(answer, 'import'), MODULE)
        self.assertEqual(self.meta_of(answer, 'safe_shell.exit_code'), 0)
        self.assertEqual(self.meta_of(answer, 'safe_shell.commands_used'), ['echo', 'wc'])
        self.assert_no_warnings(self.kernel)

    async def test_mixed_command_list_keeps_baseline_and_shell_syntax(self):
        for names in ('echo; wc, head', ';wc,head;wc,,'):
            reply = await self.call('echo "a;b,c" | head -n 1 | wc -c', names)
            self.assertEqual(self.text_of(reply).splitlines()[0].strip(), '6', self.text_of(reply))
            self.assertEqual('echo — ' in self.text_of(reply), 'echo' not in names)
        for names in (None, '', ' , ; ;', 'WC;head'):
            reply = await self.call('echo hello | wc -c', names)
            self.assertNotIn('[exit code: 0]', self.text_of(reply))

    async def test_script_output_stdout_and_stderr_chunks(self):
        # Письмо сессии графов 02.11: вывод — чанком `script_output = stdout`, диагностика — `stderr`, ровно содержимое;
        # заголовок диагностики и код завершения — в чанках без метки; текст агенту (через перевод строки) — прежний.
        work = self.work
        answer = await self.call(f"echo 'a b' «ёлочки» \"q\" && wc -l < {work}/nope.txt", 'echo, wc',
                                 paths=f'{work} rw')
        self.assertEqual(self.local_stdout(), ['a b «ёлочки» q\n'])
        self.assertEqual(self.script_output(answer, 'stdout'), [])
        stderr = self.script_output(answer, 'stderr')
        self.assertEqual(len(stderr), 1)
        self.assertIn('No such file or directory', stderr[0])
        self.assertEqual(self.text_of(answer),
                         f'[stderr]\n{stderr[0]}\n[exit code: 1]')
        for chunk in answer.chunks:
            if chunk.text not in ('a b «ёлочки» q\n', stderr[0]):
                self.assertFalse(chunk.meta.pairs(), f'у оформления метки нет: {chunk.text!r}')
        answer = await self.call('echo hidden > /dev/null', 'echo')
        self.assertEqual(self.script_output(answer, 'stdout'), [], 'нет вывода — нет чанка')
        self.assertEqual(self.script_output(answer, 'stderr'), [])

    async def test_baseline_navigation_and_runtime_reminder(self):
        os.mkdir(os.path.join(self.work, 'folder with space'))
        self.put('folder with space/note', b'hello')
        line = f'cd "{self.work}/folder with space" && cat note && cat "$(pwd)/note" && dir -1'
        result = await self.call(line, 'cat', paths=f'{self.work} r')
        self.assertIn('hellohellonote', ''.join(self.script_output(result, 'stdout')))
        self.assertIn('cd, dir, pwd — ', self.text_of(result))
        skipped = await self.call('echo done || ls', 'echo')
        self.assertNotIn(' — ', self.text_of(skipped))
        self.assertEqual(self.local_stdout(), ['done\n'])
        self.assertEqual(self.script_output(skipped, 'stdout'), [])

    async def test_baseline_mkdir_obeys_access(self):
        allowed = await self.call(f'cd "{self.work}" && mkdir -p a/b && ls a', '', paths=f'{self.work} rw')
        self.assertEqual(self.script_output(allowed, 'stdout'), ['b\n'])
        denied = await self.call(f'mkdir "{self.work}/c"', '', paths=f'{self.work} r')
        self.assertNotIn('[exit code: 0]', self.text_of(denied))
        self.assertFalse(os.path.exists(os.path.join(self.work, 'c')))

    async def test_chain_gives_the_output_of_every_link(self):
        """SafeShell 0.3.1: вывод каждого выполненного конвейера цепочки — по порядку, как в bash; код — последнего."""
        text = self.text_of(await self.call('echo a && echo b; echo c', 'echo'))
        self.assertEqual(self.local_stdout(), ['a\n', 'b\n', 'c\n'])
        self.assertIn('[exit code: 0]', text)

    async def test_baseline_echo_with_only_patch_requested(self):
        message = await self.call('echo hello', 'patch')
        self.assertEqual(self.local_stdout(), ['hello\n'])
        self.assertEqual(self.script_output(message, 'stdout'), [])
        blocked = await self.call('echo hello | wc -c', 'patch')
        self.assertNotIn('[exit code: 0]', self.text_of(blocked))

    async def test_command_outside_the_list_is_refused(self):
        text = self.text_of(await self.call('echo hello | wc -c', 'echo'))
        self.assertNotIn('[exit code: 0]', text)
        self.assertIn('wc', text)

    async def test_patch_is_a_command_file_of_the_module_over_its_patchlib_copy(self):
        """SafeShell 0.4.0: `patch` — не встроенная, а файл команд самого модуля (`.safe_shell/patch.py`) над копией
        patchlib в `lib/` модуля (одна версия с модулем файлов)."""
        self.assertIn('patch', set(self.module_state.COMMANDS))
        self.put('x.txt', b'one\ntwo\nthree\n')
        self.put('x.diff', b'--- a/x.txt\n+++ b/x.txt\n@@ -1,3 +1,3 @@\n one\n-two\n+TWO\n three\n')
        text = self.text_of(await self.call(f'cd {self.work} && patch -p1 < x.diff', 'cd, patch',
                                            paths=f'{self.work} rw'))
        self.assertIn('[exit code: 0]', text, text)
        self.assertEqual(self.read('x.txt'), b'one\nTWO\nthree\n')

    async def test_redirections_from_a_missing_file_after_cd_and_dev_null(self):
        """SafeShell 0.4.2: `<` из несуществующего файла — сразу «No such file or directory», код 1; `<` после `cd` —
        путь от текущей папки; `/dev/null` в перенаправлениях — запись поглощается, чтение пусто."""
        self.put('x.txt', b'one\ntwo\n')
        work = self.work
        text = self.text_of(await self.call(f'wc -l < {work}/nope.txt', 'wc', paths=f'{work} rw'))
        self.assertIn('No such file or directory', text, text)
        self.assertNotIn('[exit code: 0]', text, text)
        text = self.text_of(await self.call(f'cd {work} && wc -l < x.txt', 'cd, wc', paths=f'{work} rw'))
        self.assertIn('[exit code: 0]', text, text)
        self.assertIn('2', text, text)
        text = self.text_of(await self.call('echo hidden > /dev/null && wc -l < /dev/null', 'echo, wc'))
        self.assertIn('[exit code: 0]', text, text)
        self.assertNotIn('hidden', text, text)

    async def test_provider_settings_reach_the_worker_at_start(self):
        """v26.113: воркер при подъёме получает настройки модулей-поставщиков состава модулем `provider_settings`
        (сам safe_shell — поставщик: его `.safe_shell/patch.py` в составе); секция ядра `[module]` не едет."""
        import importlib
        import subprocess
        import sys
        await self.call('echo hi', 'echo')                      # мир собран, состав и настройки поставщиков — готовы
        self.assertIn(MODULE, self.module_state.COMMAND_PROVIDERS)
        settings = self.module_state.PROVIDER_SETTINGS[MODULE]
        self.assertNotIn('module', settings)
        self.assertEqual(settings['pool']['size'], self.module_state.SETTINGS.pool.size)
        host = importlib.import_module(f'modules.{MODULE}.host')
        root = os.path.dirname(os.path.dirname(importlib.import_module(f'modules.{MODULE}.lib.safeshell').__file__))
        command, _env = self.module_state.DOOR.worker_launch({'package_root': root, 'module': 'safeshell'})
        prelude = command[2].split('runpy.run_module')[0]
        probe = prelude + ('import provider_settings as p\n'
                           'mine = p.get("safe_shell"); mine["pool"]["size"] = -1\n'
                           'try:\n    p.SETTINGS["safe_shell"]["x"] = 1; frozen = False\n'
                           'except TypeError:\n    frozen = True\n'
                           'print(p.get("safe_shell")["pool"]["size"], p.get("nobody"), frozen)')
        result = subprocess.run([sys.executable, '-I', '-c', probe], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.stdout.split(), [str(self.module_state.SETTINGS.pool.size), '{}', 'True'],
                         result.stderr)
        self.assertIn('provider_settings', host.PROVIDER_PRELUDE)

    async def test_changed_provider_settings_start_a_new_worker_generation(self):
        """v26.113 и SafeShell 0.4.1: смена настроек поставщика — новое поколение воркеров (`Host.renew`) при том же
        составе; новые значения — в блоке для воркеров."""
        await self.call('echo hi', 'echo')
        state = self.module_state
        before, size = state.HOST.generation, state.SETTINGS.pool.size
        await write_settings_async(self.kernel, MODULE, {('pool', 'size'): size + 1})
        try:
            await wait_until_async(lambda: state.HOST.generation > before, seconds=30)
            self.assertEqual(state.PROVIDER_SETTINGS[MODULE]['pool']['size'], size + 1)
            self.assertEqual(state.HOST.paths, list(state.COMMAND_PATHS))
            self.assertIn('[exit code: 0]', self.text_of(await self.call('echo again', 'echo')))
        finally:
            await write_settings_async(self.kernel, MODULE, {('pool', 'size'): None})
            await wait_until_async(lambda: state.PROVIDER_SETTINGS[MODULE]['pool']['size'] == size, seconds=30)

    async def test_files_under_declared_paths_through_acts(self):
        self.put('a.txt', b'one\ntwo\nthree\n')
        seen = []
        for event in (ACT_RUN_AFTER, ASYNC_ACT_RUN_AFTER):
            self.subscribe(self.kernel, event, lambda payload: seen.append(payload.act), module='act-watcher')
        text = self.text_of(await self.call(f'cat {self.work}/a.txt | grep t > {self.work}/b.txt && ls {self.work}',
                                            'cat, grep, ls', paths=f'{self.work} rw'))
        self.assertIn('b.txt', text)
        self.assertEqual(self.read('b.txt'), b'two\nthree\n')
        for name in ('proc.spawn', 'fs.binary.read', 'fs.file.write', 'fs.dir.list', 'fs.file.link_info'):
            self.assertIn(name, seen)

    async def test_cp_copies_in_windows_not_whole(self):
        """`cp` большого файла не поднимает его в память целиком: читает и пишет окнами `[limits].copy_window_bytes`."""
        data = bytes(range(256)) * (3 * 4096 + 7)
        self.put('big.bin', data)
        reads = []

        def keep(payload):
            if payload.act in ('fs.file.read', 'fs.binary.read'):
                reads.append((payload.act, payload.arguments[1:], payload.arguments[0]))
            return None

        self.subscribe(self.kernel, ACT_RUN_BEFORE, keep, module='act-watcher')
        await self.call(f'cp {self.work}/big.bin {self.work}/copy.bin', 'cp', paths=f'{self.work} rw')
        self.assertEqual(self.read('copy.bin'), data)
        window = self.module_state.SETTINGS.limits.copy_window_bytes
        self.assertTrue(reads, 'копия читает актами')
        mine = [(act, arguments) for act, arguments, path in reads if path.endswith('big.bin')]
        self.assertNotIn('fs.file.read', [act for act, _ in mine], f'файл целиком не читается: {mine[:2]}')
        self.assertTrue(all(arguments[1] <= window for _, arguments in mine), mine[:5])

    async def test_undeclared_path_does_not_exist_for_commands(self):
        self.put('secret.txt', b'secret')
        text = self.text_of(await self.call(f'cat {self.work}/secret.txt', 'cat'))
        self.assertNotIn('secret\n', text.replace('secret.txt', ''))
        self.assertIn('There is no', text, 'скрытое неотличимо от несуществующего')

    async def test_read_only_path_refuses_writing(self):
        text = self.text_of(await self.call(f'echo x > {self.work}/new.txt', 'echo', paths=f'{self.work} r'))
        self.assertNotIn('[exit code: 0]', text)

    async def test_bad_paths_argument_is_a_refusal(self):
        self.assertIn('mode r, w or rw', self.text_of(await self.call('echo x', 'echo', paths='/tmp sideways')))

    async def test_conflicting_modes_are_refused_in_plain_words(self):
        text = self.text_of(await self.call('echo x', 'echo', paths=f'{self.work} r\n{self.work} rw'))
        self.assertIn(f'path {self.work} has conflicting access modes', text)
        self.assertNotIn('[exit code: 0]', text)

    async def test_corrected_paths_preserve_output_and_exit_status(self):
        self.put('input.txt', b'payload\n')
        source = f'{self.work}/input.txt'
        output = f'{self.work}/not-allowed.txt'
        for paths, count in [(f'{source} r', 0), (f'{source}:r\n{source}\tr', 1), (f'{source}\nr', 1)]:
            answer = await self.call(f'cat "{source}"', 'cat', paths=paths)
            text = self.text_of(answer)
            self.assertEqual(self.script_output(answer, 'stdout'), ['payload\n'], text)
            self.assertIn('[exit code: 0]', text)
            self.assertEqual(text.count('In paths, interpreted'), count, text)
        refused = self.text_of(await self.call(f'echo no > "{output}"', 'echo', paths=f'{output}:r'))
        self.assertNotIn('[exit code: 0]', refused)
        self.assertEqual(refused.count('In paths, interpreted'), 1, refused)
        self.assertFalse(os.path.exists(output))

    async def test_repeated_path_with_the_same_mode_can_be_read(self):
        self.put('example.txt', b'repeated access rule\n')
        root = self.work.replace('\\', '/')
        paths = '\n'.join((f'{root} r', f'{root}/ r', f'{root} r', f'{root} r'))
        answer = await self.call(f'cat "{root}/example.txt"', 'cat', paths=paths)
        self.assertEqual(self.script_output(answer, 'stdout'), ['repeated access rule\n'])

    async def test_dot_segments_in_paths_are_refused(self):
        """`/tmp/.. rw` прошёл бы ограничение роли «начинается с /tmp» и открыл бы весь диск."""
        for paths in (f'{self.work}/.. rw', f'{self.work}/./x r'):
            with self.subTest(paths=paths):
                self.assertIn('path segments', self.text_of(await self.call('ls /', 'ls', paths=paths)))


class RulesTest(ShellStandCase):
    def check(self, spec, line):
        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(spec, format='structure', strict=True)
        return tree.check(line, CheckContext(reason_depth=-1, language='en'))

    async def test_three_assertions(self):
        only = {'assert': 'safe_shell.line_uses_only_listed', 'allowed': ['echo', 'wc']}
        self.assertIs(self.check(only, 'echo a | wc -l'), True)
        self.assertIn('outside the list', str(self.check(only, 'echo a | grep a')))
        self.assertIn('does not parse', str(self.check(only, 'echo "a')))
        single = {'assert': 'safe_shell.line_is_single_listed', 'allowed': ['echo']}
        self.assertIs(self.check(single, 'echo a'), True)
        self.assertIsNot(self.check(single, 'echo a | echo b'), True)
        plain = {'assert': 'safe_shell.line_has_no_constructs', 'forbidden': ['pipeline', 'redirection']}
        self.assertIs(self.check(plain, 'echo a'), True)
        self.assertIn('pipeline', str(self.check(plain, 'echo a | wc')))


class WindowsPathsTest(ShellStandCase):
    """Пути прогона на Windows (трасса hymn 12.11): модуль приводил их к виду стилем POSIX — рабочая папка
    `C:\\Users\\…` становилась `/C:\\Users\\…`, и хост отвергал набор правил («путь содержит обратный слэш»)
    русским текстом библиотеки прямо агенту. Стиль путей — стиль хоста модуля (`Host.style`, по ОС машины)."""

    async def test_windows_paths_are_brought_to_the_host_style(self):
        from modules.safe_shell.lib.safeshell.paths import WINDOWS
        shell = importlib.import_module(f'modules.{MODULE}.shell')
        state = importlib.import_module(f'modules.{MODULE}.state')
        saved = state.HOST.style
        state.HOST.style = WINDOWS                       # хост на Windows: стиль по ОС машины
        self.addCleanup(setattr, state.HOST, 'style', saved)
        with as_module('tester'):
            self.kernel.globals.kernel_global_set_atomic('working_dir', 'C:\\Users\\user\\Documents\\Intergentum')
        rules, place = shell.rules_for('C:\\Users\\user\\Documents\\Intergentum rw\nC:/Data/audio_input.mp3 r\n'
                                       'c:/data/AUDIO_INPUT.MP3 r\nnotes r')
        self.assertIn(('C:/Users/user/Documents/Intergentum', 'rw'), rules)
        self.assertIn(('C:/Data/audio_input.mp3', 'ro'), rules)
        self.assertEqual(sum(path.lower() == 'c:/data/audio_input.mp3' for path, _mode in rules), 1)
        self.assertIn(('C:/Users/user/Documents/Intergentum/notes', 'ro'), rules)
        self.assertEqual(place, 'C:/Users/user/Documents/Intergentum', 'стартовое место — рабочая папка')
        self.assertFalse([path for path, _mode in rules if '\\' in path or path.startswith('/C:')], rules)
        unc_rules, _ = shell.rules_for(r'\\server\share r' + '\n' + r'//SERVER/share/archive r')
        self.assertIn(('//server/share/', 'ro'), unc_rules)
        self.assertFalse(any(path.lower().startswith('//server/share/archive') for path, _ in unc_rules))
        for name in ('C:/Data/audio input.mp3', r'D:\notes', r'\\server\share'):
            self.assertEqual(shell.rules_for(name + ':r'), shell.rules_for(name + ' r'))


class PoolTest(ShellStandCase):
    """Один хост на модуль: процесс оболочки переживает вызов, правила доступа — у каждого прогона свои."""

    def count_spawns(self):
        spawned = []
        self.subscribe(self.kernel, ACT_RUN_AFTER,
                       lambda payload: spawned.append(1) if payload.act == 'proc.spawn' else None,
                       module='spawn-counter')
        return spawned

    def folder(self, name, files):
        path = os.path.join(self.work, name)
        os.mkdir(path)
        for file_name, data in files.items():
            with open(os.path.join(path, file_name), 'wb') as f:
                f.write(data)
        return path

    async def test_second_call_on_the_same_process_does_not_see_the_paths_of_the_first(self):
        spawned = self.count_spawns()
        first = self.folder('first', {'mine.txt': b'first\n'})
        second = self.folder('second', {'other.txt': b'second\n'})
        self.assertIn('first', self.text_of(await self.call(f'cat {first}/mine.txt', 'cat', paths=f'{first} r')))
        text = self.text_of(await self.call(f'cat {first}/mine.txt', 'cat', paths=f'{second} r'))
        self.assertNotIn('[exit code: 0]', text)
        self.assertIn('There is no', text, 'путь прошлого прогона неотличим от несуществующего')
        self.assertEqual(len(spawned), 1, 'процесс оболочки один на оба вызова')
        self.assert_no_warnings(self.kernel)

    async def test_simultaneous_calls_each_see_only_their_own_paths(self):
        spawned = self.count_spawns()
        one = self.folder('one', {'f.txt': b'one\n'})
        two = self.folder('two', {'f.txt': b'two\n'})
        answers = await asyncio.gather(self.call(f'cat {one}/f.txt; cat {two}/f.txt', 'cat', paths=f'{one} r'),
                                       self.call(f'cat {two}/f.txt', 'cat', paths=f'{two} r'))
        self.assertNotIn('two', self.text_of(answers[0]).replace(f'{two}', ''))
        self.assertIn('two', self.text_of(answers[1]).replace(f'{two}', ''))
        self.assertLessEqual(len(spawned), 2)

    async def test_limits_from_settings_are_the_same_for_assertion_and_run(self):
        limits = self.module_state.HOST.limits
        self.assertEqual(limits.max_input, self.module_state.SETTINGS.limits.input_bytes)
        line = 'echo ' + 'a' * limits.max_input
        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(
            {'assert': 'safe_shell.line_uses_only_listed', 'allowed': ['echo']}, format='structure', strict=True)
        self.assertIn('does not parse', str(tree.check(line, CheckContext(reason_depth=-1, language='en'))))
        self.assertNotIn('[exit code: 0]', self.text_of(await self.call(line, 'echo')))


class PublicTest(ShellStandCase):
    async def test_parse_line_by_the_procedure(self):
        with as_module('tester'):
            self.assertTrue(self.kernel.modules.kernel_module_exists_atomic(MODULE))
            result = self.kernel.modules.kernel_call_module_function_non_atomic(
                MODULE, 'safe_shell_parse_line', 'cat a | wc -l > b')
        self.assertEqual((result['ok'], result['command_names'], result['link_count']), (True, ['cat', 'wc'], 2))
        self.assertIn('redirection', result['constructs'])

    async def test_resolver_filters_by_the_constraint_tree(self):
        with as_module('tester'):
            call = self.kernel.modules.kernel_call_module_function_non_atomic
            everything = call(MODULE, 'get_tool_description_variable_value', ['commands', 'command_count'],
                              'run_shell_command', None, None)
            tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(
                {'assert': 'str.value_in', 'values': ['cat', 'ls']}, format='structure', strict=True)
            narrowed = call(MODULE, 'get_tool_description_variable_value', ['commands', 'command_count'],
                            'run_shell_command', None, {'commands': tree})
        self.assertGreaterEqual(everything['command_count'], len(BUILTIN))
        self.assertEqual(narrowed['command_count'], 2)
        self.assertIn('- cat:', narrowed['commands'])


class CompositionTest(ShellStandCase):
    async def test_reserved_command_separators_refuse_the_provider_file_and_baseline_entry(self):
        from modules.safe_shell import catalog, schema
        files = []
        for i, name in enumerate(('one,two', 'one;two', 'valid')):
            source = (f'from safeshell.declaration import command, main\n@command({name!r})\n'
                      'class Example:\n    @main\n    async def run(self, ctx):\n        return 0\n')
            self.put(f'commands{i}.py', source.encode())
            files.append(('extra', os.path.join(self.work, f'commands{i}.py')))
            if i < 2:
                with self.assertRaisesRegex(ValueError, 'always_available'):
                    schema.CommandsSettings(always_available=[name])
        paths, commands, _libs = catalog.compose(files)
        self.assertEqual(paths, (*catalog.builtin_paths(), files[-1][1]))
        self.assertIn('valid', commands)
        self.assertEqual(len(self.notifications(self.kernel, 'safe_shell.command_load_failed')), 2)

    async def test_conflicting_file_is_refused_and_reported(self):
        from modules.safe_shell import catalog
        paths, commands, libs = catalog.compose((('intruder', catalog.builtin_paths()[0]),))
        self.assertEqual(paths, catalog.builtin_paths())
        self.assertEqual(len(self.notifications(self.kernel, 'safe_shell.command_conflict')), 1)


class SnapshotTest(ShellStandCase):
    async def test_restore_aborts(self):
        activity = types.SimpleNamespace(tool_name='run_shell_command', arguments=(('line', 'echo a'),))
        self.assertIsNone(self.module.get_tool_i_state(None, None, activity))
        body = self.module.restore_tool_state(None, activity, None, (), None)
        self.assertIn('unknown what part of the line was done', await body())


if __name__ == '__main__':
    unittest.main()
