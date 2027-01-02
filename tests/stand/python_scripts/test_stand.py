# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля запуска Python (навык `modules` §13): настоящее ядро, настоящий модуль, настоящий процесс CPython.

Проверяет: регистрации и тишину; выгрузку без автоснятий; значение, вывод stdout/stderr и печать дочерних программ
по трём проводам; ошибки — трассировкой скрипта без кадров воркера; байты и списки в ответе; выход `exit`; что stdin
не крадёт рамки; `sfs` — закрыт без путей, работает с путями, держит потолок; пакеты из `.facades` (точка входа и
модуль под именем пакета, трасса фасада); защиту файла хешем; отпечаток окружения; снятие по отмене (процесс
убит), смерть процесса вне протокола, стену памяти; резолвер описания; обрыв по снимку."""
import importlib
from pathlib import Path
import sys
import unittest

from tests._support.frames import as_module

from tests.stand.python_scripts._support import MODULE, TOOL, PythonStandCase

LINUX = sys.platform.startswith('linux')


class RegistrationsTest(PythonStandCase):
    async def test_registrations_follow_the_canon(self):
        info = self.kernel.tools.kernel_get_tool_info_atomic(TOOL)
        self.assertTrue(info.external and info.required)
        self.assertEqual(info.group, 'executable')
        self.assertEqual(info.default_timeout, 1800, 'сроки — таймаут тула (механика ядра), арх §13')
        meta = dict(info.meta)
        self.assertIs(meta['only_direct_resolution'], True)
        self.assertEqual(tuple(meta['auto_export_mark']), ('external_code', 'filesystem'))
        self.assertEqual(tuple(meta['auto_import_mark']), ('external_code', 'filesystem'))
        self.assertTrue(meta['additionalmessages'])
        functions = self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)
        self.assertEqual({f.name for f in functions}, {'get_tool_description_variable_value'})
        own_acts = [act for act in self.kernel.acts.kernel_find_acts_atomic('*') if act.owner == MODULE]
        self.assertEqual(own_acts, [], 'модуль актов не регистрирует (арх §10)')
        await self.catalog_ready()
        self.assert_no_warnings(self.kernel)

    async def test_unload_leaves_no_registrations_behind(self):
        await self.catalog_ready()
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())


    async def test_unload_before_the_catalog_is_built(self):
        """Выгрузка сразу после загрузки: запоздавший обработчик «все модули загружены» не поднимает процесс, который
        уже некому снять (гонка, найденная стендом: сборка стартовала посреди выгрузки)."""
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='errors.reported'), ())
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())


class RunTest(PythonStandCase):
    async def test_publish_from_memory_without_files_or_paths(self):
        self.module_state.SETTINGS.limits.max_console_chars = 32
        messages, answer = await self.call(script=(
            'publish_result(b"\\x00\\xff", id_tail="result", extension="dat")\n'
            'publish_result("я" * 50, end="")\n'
            'publish_result(7, [65], "text", sep="|", end="!")\n'
            '17'))
        parts = [m for m in messages if self.meta_of(m, 'forward_group') == 'Script results']
        self.assertEqual(len(parts), 3, self.text_of(answer))
        self.assertTrue(all(self.meta_of(m, 'import') == MODULE for m in parts))
        self.assertEqual(parts[0].chunks[0].visible_name, 'result.dat')
        self.assertEqual(bytes(await parts[0].chunks[0].read_all_async()), b'\x00\xff')
        self.assertEqual(parts[1].chunks[0].extension, 'txt')
        self.assertEqual(bytes(await parts[1].chunks[0].read_all_async()), ('я' * 50).encode())
        self.assertEqual(self.text_of(parts[2]), '7|[65]|text!')
        self.assertEqual(self.script_output(answer, 'value'), ['17'])

    async def test_reserved_names_and_file_access(self):
        for name in ('publish_result', 'feed_attachments_dir', 'sfs'):
            _, answer = await self.call(script='42', inputs=f'{name}: masked')
            self.assertIn(name, self.text_of(answer))
            self.assertFalse(self.script_output(answer, 'value'))
        path = Path(self.work, 'private.bin')
        path.write_bytes(b'private')
        messages, answer = await self.call(script=f'publish_result(file={path.as_posix()!r})')
        self.assertFalse(any(self.meta_of(m, 'forward_group') for m in messages))
        self.assertIn('failed', self.text_of(answer))
        messages, answer = await self.call(script=f'publish_result(file={path.as_posix()!r})',
                                            paths=path.as_posix() + ' r')
        sent = [c for m in messages if self.meta_of(m, 'forward_group') for c in self.binaries_of(m)]
        self.assertEqual([c.visible_name for c in sent], ['private.bin'], self.text_of(answer))

    async def test_value_and_output_stream_into_the_feed(self):
        messages, answer = await self.call(script='print("HELLO")\nx = 40\nx + 2')
        text = self.text_of(answer)
        self.assertIn('42', text)
        self.assertIn('HELLO', text, 'вывод продублирован в ответ')
        self.assertEqual(self.meta_of(answer, 'import'), MODULE)
        self.assertEqual(self.meta_of(answer, 'python_scripts.isolation'), 'process')
        self.assertEqual(len(self.meta_of(answer, 'python_scripts.env_hash')), 2)
        streamed = [m for m in messages[1:-1] if 'HELLO' in self.text_of(m)]
        self.assertTrue(streamed, 'вывод пришёл в ленту тула по ходу')
        self.assertTrue(all(self.meta_of(m, 'import') == MODULE for m in streamed))
        self.assert_no_warnings(self.kernel)

    async def test_stderr_is_marked_apart(self):
        _, answer = await self.call(script='import sys\nsys.stderr.write("oops\\n")\nprint("fine")')
        text = self.text_of(answer)
        self.assertIn('[stderr diagnostics]', text)
        self.assertIn('[stdout output]', text)
        self.assertLess(text.index('fine'), text.index('oops'))

    async def test_output_of_child_programs_is_captured_too(self):
        script = ('import subprocess, sys\n'
                  'subprocess.run([sys.executable, "-c", "print(\'from the child\')"], check=True)\n'
                  '"done"')
        _, answer = await self.call(script=script)
        text = self.text_of(answer)
        self.assertIn('from the child', text, 'вывод дочерней программы прошёл рамками, протокол цел')
        self.assertIn('done', text)

    async def test_stdin_does_not_steal_frames(self):
        _, answer = await self.call(script='import sys\nrepr(sys.stdin.read())')
        self.assertIn("''", self.text_of(answer))

    async def test_error_is_a_script_traceback(self):
        _, answer = await self.call(script='x = 1\ny = x / 0')
        text = self.text_of(answer)
        self.assertIn('ZeroDivisionError', text)
        self.assertIn('<script>', text)
        self.assertIn('line 2', text)
        self.assertNotIn('worker.py', text, 'кадров воркера в трассировке нет')

    async def test_syntax_error(self):
        _, answer = await self.call(script='def broken(:\n    pass')
        self.assertIn('SyntaxError', self.text_of(answer))

    async def test_bytes_and_lists(self):
        _, answer = await self.call(script='[b"\\x89PNG", "text", 7]')
        text = self.text_of(answer)
        self.assertIn('text', text)
        self.assertIn('7', text)
        binaries = self.binaries_of(answer)
        self.assertEqual(len(binaries), 1)
        self.assertEqual(await binaries[0].read_all_async(), b'\x89PNG')

    async def test_script_output_value_stdout_stderr_chunks(self):
        # Письмо сессии графов 02.11: ровно один чанк `value` с ровно значением; вывод — `stdout` и `stderr`;
        # оформление — без метки; текст агенту (чанки через перевод строки) — прежний.
        _, answer = await self.call(script='import sys\nprint("fine")\nsys.stderr.write("oops\\n")\n"a\\nb"')
        self.assertEqual(self.script_output(answer, 'value'), ['a\nb'])
        self.assertEqual(self.script_output(answer, 'stdout'), ['fine\n'])
        self.assertEqual(self.script_output(answer, 'stderr'), ['oops\n'])
        self.assertEqual(self.text_of(answer), 'Result:\na\nb\n\n[stdout output]\nfine\n\n\n[stderr diagnostics]\noops\n')
        for chunk in answer.chunks:
            if chunk.text not in ('a\nb', 'fine\n', 'oops\n'):
                self.assertFalse(chunk.meta.pairs(), f'у оформления метки нет: {chunk.text!r}')
        _, answer = await self.call(script='("кому", "что")')
        self.assertEqual(self.script_output(answer, 'value'), ['кому\nчто'])
        for script in ('x = 1', 'b"\\x00"', '[b"\\x00", "t"]', '1 / 0', 'import sys\nsys.exit(2)'):
            _, answer = await self.call(script=script)
            self.assertEqual(self.script_output(answer, 'value'), [], script)

    async def test_trimmed_output_is_tagged_and_the_mark_is_apart(self):
        self.module_state.SETTINGS.limits.max_console_chars = 10
        _, answer = await self.call(script='print("x" * 50)')
        self.assertEqual(self.script_output(answer, 'stdout'), ['x' * 10])
        self.assertIn('trimmed', self.text_of(answer))

    async def test_inputs_arrive_as_variables_unspoiled(self):
        text = "message: |-\n  раз\n  'два' \"три\"\n  «ёлочки»\nsender: agt_1\nn: 21\nd: {k: [1, 2.5, null]}\n"
        _, answer = await self.call(script='f"{sender}|{message}|{n * 2}|{d}"', inputs=text)
        self.assertEqual(self.script_output(answer, 'value'),
                         ['agt_1|раз\n\'два\' "три"\n«ёлочки»|42|{\'k\': [1, 2.5, None]}'])
        for inputs, marker in (('x: [1, 2', 'YAML'), ('- 1', 'mapping'), ('2x: 1', '2x'), ('x: !tag y', "'x'"),
                               ('sfs: 1', "'sfs'")):
            _, answer = await self.call(script='print("ran")\n1', inputs=inputs)
            text = self.text_of(answer)
            self.assertIn('inputs', text)
            self.assertIn(marker, text)
            self.assertNotIn('ran', text, 'при отказе скрипт не запускается')

    async def test_exit_code(self):
        _, answer = await self.call(script='import sys\nsys.exit(3)')
        self.assertIn('code 3', self.text_of(answer))
        self.assert_no_warnings(self.kernel)


class FileSystemTest(PythonStandCase):
    async def test_sfs_is_closed_without_paths(self):
        _, answer = await self.call(script='sfs.read_bytes("/etc/hostname")')
        text = self.text_of(answer)
        self.assertIn('PermissionError', text)
        self.assertIn('Permission denied', text)

    async def test_sfs_reads_and_writes_declared_paths(self):
        self.put('in.txt', b'payload')
        script = (f'data = sfs.read_bytes("{self.work}/in.txt")\n'
                  f'sfs.write_bytes("{self.work}/out.txt", data + b"!")\n'
                  f'repr(sorted(sfs.listdir("{self.work}")))')
        _, answer = await self.call(script=script, paths=f'{self.work} rw')
        self.assertEqual(self.read('out.txt'), b'payload!')
        self.assertIn("['in.txt', 'out.txt']", self.text_of(answer))
        self.assert_no_warnings(self.kernel)

    async def test_sfs_creates_a_missing_declared_directory(self):
        root = Path(self.work, 'new-drafts').as_posix()
        nested = f'{root}/word/_rels'
        script = f'sfs.makedirs({nested!r}, exist_ok=True)\nsfs.is_dir({nested!r})'
        _, answer = await self.call(script=script, paths=f'{root} rw')
        self.assertTrue(Path(nested).is_dir(), self.text_of(answer))

    async def test_large_file_is_read_in_windows(self):
        data = bytes(range(256)) * (3 * 1024 * 1024 // 256 + 7)
        self.put('big.bin', data)
        _, answer = await self.call(script=f'len(sfs.read_bytes("{self.work}/big.bin"))', paths=f'{self.work} r')
        self.assertIn(str(len(data)), self.text_of(answer))

    async def test_closed_path_is_not_found(self):
        self.put('secret.txt', b'x')
        _, answer = await self.call(script=f'sfs.read_bytes("{self.work}/secret.txt")', paths=f'{self.work}/open r')
        text = self.text_of(answer)
        self.assertIn('FileNotFoundError', text)
        self.assertIn('No such file or directory', text, 'стандартный текст ОС')
        for internal in ('milieu_fs', 'fs_layer', 'stdio_core', 'python_scripts'):
            self.assertNotIn(internal, text, 'кадры и пути внутри пакетов агенту не показываются')

    async def test_write_ceiling_is_reported(self):
        self.module_state.SETTINGS.limits.sfs_max_writes = 1
        script = (f'sfs.write_bytes("{self.work}/a.txt", b"1")\n'
                  f'sfs.write_bytes("{self.work}/b.txt", b"2")')
        _, answer = await self.call(script=script, paths=f'{self.work} rw')
        self.assertIn('ceiling was reached', self.text_of(answer))
        self.assertTrue(self.notifications(self.kernel, code='python_scripts.sfs_limit_hit'))

    async def test_bad_paths_are_refused(self):
        _, answer = await self.call(script='1', paths='/tmp/.. rw')
        self.assertIn('not run', self.text_of(answer))


class PackagesTest(PythonStandCase):
    async def test_probe_package_entry_and_module(self):
        catalog = await self.catalog_ready()
        package = catalog.find('fileprobe')
        self.assertIsNotNone(package)
        self.assertEqual(package.entries, ('probe',))
        self.put('in.txt', b'abc')
        script = (f'import FileProbe\n'
                  f'probe.note("hello from the facade")\n'
                  f'repr((probe.read("{self.work}/in.txt"), FileProbe.probe is probe))')
        messages, answer = await self.call(script=script, packages='FileProbe', paths=f'{self.work} r')
        self.assertIn("(b'abc', True)", self.text_of(answer))
        self.assertTrue([m for m in messages if 'hello from the facade' in self.text_of(m)], 'трасса фасада в ленте')
        self.assert_no_warnings(self.kernel)

    async def test_mixed_names_are_deduplicated_and_checked_before_execution(self):
        await self.catalog_ready()
        _, reply = await self.call(script='import FileProbe\n"loaded, ok;"', packages=', FileProbe;fileprobe, ;')
        self.assertIn('loaded, ok;', self.text_of(reply))
        for value in ('missing,FileProbe;', 'FileProbe;missing,FileProbe', 'FileProbe;,missing'):
            _, reply = await self.call(script='print(123456)', packages=value)
            text = self.text_of(reply)
            self.assertIn('missing', text)
            self.assertNotIn('123456', text)

    async def test_unknown_package_is_refused_with_the_list(self):
        _, answer = await self.call(script='1', packages='FileProbe; numpy')
        text = self.text_of(answer)
        self.assertIn('numpy', text)
        self.assertIn('FileProbe', text)

    async def test_broken_facade_is_named(self):
        catalog = importlib.import_module(f'modules.{MODULE}.catalog')
        await self.catalog_ready()
        composed = catalog.compose(((None, '/x', ('/x/bad.py',)),), {'/x/bad.py': {'error': 'boom'}})
        self.assertEqual(composed.packages, ())
        self.assertTrue(self.notifications(self.kernel, code='python_scripts.facade_load_failed'))

    async def test_reserved_package_separators_are_refused_during_catalog_assembly(self):
        await self.catalog_ready()
        catalog = importlib.import_module(f'modules.{MODULE}.catalog')
        files = ('a.py', 'b.py', 'ok.py')
        records = {path: {'name': name} for path, name in zip(files, ('One,Two', 'One;Two', 'Good'))}
        entries = catalog.compose(((None, '/x', files),), records)
        self.assertEqual(entries.names(), ('Good',))
        errors = self.notifications(self.kernel, code='python_scripts.facade_load_failed')
        self.assertEqual(len(errors), 2)

    async def test_resolver_values(self):
        await self.catalog_ready()
        api = importlib.import_module(f'modules.{MODULE}.public.api')
        values = api.get_tool_description_variable_value(
            ('package_list', 'package_count', 'os', 'isolation', 'environment', 'encoding_hint'), TOOL, None, None)
        self.assertEqual(values['package_count'], 1)
        self.assertIn('FileProbe', values['package_list'])
        self.assertTrue(values['os'])
        self.assertIn('container', values['isolation'])
        self.assertIn('utf-8', values['encoding_hint'])


class SourceInputTest(PythonStandCase):
    async def test_inline_path_is_evaluated_as_source(self):
        self.put('job.py', b'6 * 7')
        _, answer = await self.call(script=repr(f'{self.work}/job.py'))
        self.assertIn('job.py', self.text_of(answer))


class EnvironmentTest(PythonStandCase):
    async def test_changed_environment_is_reported(self):
        await self.call(script='1')
        fingerprint = importlib.import_module(f'modules.{MODULE}.fingerprint')
        previous = self.module_state.FINGERPRINT
        self.module_state.FINGERPRINT = fingerprint.build({'python': previous.python,
                                                           'packages': previous.packages + (('ghost-lib', '1.0'),)})
        await self.call(script='1')
        reports = self.notifications(self.kernel, code='python_scripts.env_changed')
        self.assertEqual(len(reports), 1)
        self.assertIn('ghost-lib==1.0', reports[0].payload['vanished'])


class StopTest(PythonStandCase):
    async def test_cancel_kills_the_process(self):
        await self.catalog_ready()
        activity = self.launch_tool(script='import os, time\nprint("PID", os.getpid(), flush=True)\ntime.sleep(600)')
        pid = []

        def started():
            """Вывод скрипта приходит в ленту по мере поступления — строка «PID n» бывает разрезана на два сообщения
            (`'PID'` и `' 123\n'`): склеиваем вывод после первого сообщения (аргументы вызова) и ждём целую строку."""
            if self.kernel.activities.kernel_activity_exists_atomic(activity):
                messages = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(activity).messages
                output = ''.join(self.text_of(message) for message in messages[1:])
                for line in output.splitlines(keepends=True):
                    if line.startswith('PID ') and line.endswith('\n'):
                        pid.append(int(line.split()[1]))
                        return True
            return False

        self.assertTrue(await self.wait_for(started, 60))
        await self.kernel.activities.kernel_delete_activity_async(activity, cancel=True)
        alive = self.kernel.acts.kernel_get_act_atomic('sys.process.alive')
        self.assertTrue(await self.wait_for(lambda: not alive.run(pid[0]).value, 30), 'процесс скрипта снят')

    async def test_process_death_outside_the_protocol(self):
        _, answer = await self.call(script='import os\nos._exit(5)')
        self.assertIn('Python process', self.text_of(answer))
        self.assertTrue(self.notifications(self.kernel, code='python_scripts.worker_crashed'))

    @unittest.skipUnless(LINUX, 'стена памяти ОС ставится на POSIX')
    async def test_memory_wall(self):
        self.module_state.SETTINGS.limits.memory_cap_mb = 256
        _, answer = await self.call(script='block = bytearray(1024 * 1024 * 1024)\nlen(block)')
        self.assertIn('ran out of memory', self.text_of(answer))
        self.assertTrue(self.notifications(self.kernel, code='python_scripts.memory_cap_hit'))


class SnapshotTest(PythonStandCase):
    async def test_run_aborts_after_restore(self):
        snapshot = importlib.import_module(f'modules.{MODULE}.snapshot')
        text = await snapshot.restore_body(object())()
        self.assertIn('restart', text)



class WindowsPathTest(PythonStandCase):
    """Рабочая папка и пути перечня с диском Windows — абсолютные (дверь ядра `kernel_is_absolute_path_atomic`;
    было «начинается с /»: на Windows рабочая папка молча не подхватывалась, трасса durban)."""

    async def test_windows_working_dir_is_taken_and_a_relative_path_is_joined_to_it(self):
        access = importlib.import_module(f'modules.{MODULE}.access')
        with as_module('tester'):
            self.kernel.globals.kernel_global_set_atomic('working_dir', 'C:\\Users\\user\\Documents')
        base = access.working_dir()
        self.assertEqual(base, 'C:\\Users\\user\\Documents')
        self.assertEqual(access._declared('notes rw', base), [('C:/Users/user/Documents/notes', access.MODES['rw'])])
        self.assertEqual(access._declared('D:\\data r', None), [('D:/data', access.MODES['r'])])


if __name__ == '__main__':
    unittest.main()
