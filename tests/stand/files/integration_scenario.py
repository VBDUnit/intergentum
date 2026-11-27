# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сценарий интеграции модуля работы с файлами с исполнителями кода: TyphonHeavy (`run_python`), Python-скрипты
(`run_python_full`) и безопасная оболочка (`run_shell_command`) в одном ядре видят вложения ленты эмиттера по пути
из ленты эмиттера и публикуют в своей ленте — без единой строчки про модуль файлов у себя: файловые акты ядра
затенены, лентовые точки появляются у всех сами.

Исполняется в отдельном процессе (`test_integration.py`): в общем процессе тестов модули стендов этих исполнителей
уже заняли свои имена пакетов другими папками («один модуль — одна папка на процесс»). Имя файла — не `test_*`,
чтобы discovery общего прогона его не подхватил.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile
import unittest

from kernel.entities.chunks import BinaryChunk
from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from kernel.entities.message import Message
from tests._support.module_packages import load_modules
from tests._support.frames import as_module
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase

MODULES = ('files', 'typhon_heavy', 'python_scripts', 'safe_shell', 'typhon_light', 'forwarding')
PROBE_DIR = os.path.join(ROOT, 'tests', 'stand', 'typhon_heavy', 'facades')
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
_SET = []


def _rewrite(path, old, new):
    with open(path, encoding='utf-8') as handle:
        text = handle.read()
    assert old in text, (path, old)
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(text.replace(old, new, 1))


def module_set():
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-files-integration-')
        atexit.register(shutil.rmtree, folder, True)
        for name in MODULES:
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        workspace = os.path.join(folder, 'workspace')
        os.makedirs(workspace)
        _rewrite(os.path.join(folder, 'files', 'settings.toml'), 'override = ""', f'override = {workspace!r}')
        _rewrite(os.path.join(folder, 'typhon_heavy', 'settings.toml'), 'extra_dirs = []',
                 f'extra_dirs = [{PROBE_DIR!r}]')
        _SET.append(folder)
    return _SET[0]


class ExecutorsSeeFeedPoints(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        load_modules(self.kernel, module_set(), {name: {'critical': True} for name in MODULES})
        self.room_id, self.root = self.room(self.kernel)
        with as_module('tester'):
            chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
                b'attached payload', extension='txt', identifier=new_identifier_with_custom_tail(ChunkId, 'report'))
            self.kernel.activities.kernel_add_message_atomic(self.root, Message((chunk,), author=self.root))

    @property
    def input_feed(self):
        return f'/mnt/attachments_in_feed_as_files/{self.root.value}'

    async def asyncTearDown(self):
        lib = importlib.import_module('modules.typhon_heavy.lib.typhon_heavy')
        await lib.aclose()
        if self.kernel.is_alive():
            await self.kernel.kernel_shutdown_async(0)      # настоящее завершение: каждый модуль прибирается сам
        self.assert_no_warnings(self.kernel)
        await super().asyncTearDown()

    async def ready(self, module):
        state = importlib.import_module(f'modules.{module}.state')
        ok = await self.wait_for(lambda: state.CATALOG is not None, seconds=60)
        self.assertTrue(ok, f'каталог {module} собран')

    async def call(self, tool, **arguments):
        feeds = {}
        launched = []

        def grab(payload):
            if launched and payload.activity_id == launched[0]:
                feeds['feed'] = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(payload.activity_id).messages

        self.subscribe(self.kernel, BEFORE_DELETE, grab, module=f'grab-{tool}')
        launched.append(self.launch(self.kernel, self.root, tool, tuple(arguments.items())))
        await self.wait_gone(self.kernel, launched[0], seconds=110)
        return feeds['feed']

    @staticmethod
    def text_of(messages):
        return '\n'.join(chunk.text for message in messages for chunk in message.chunks if hasattr(chunk, 'text'))

    @staticmethod
    def results(messages):
        return {chunk.visible_name: chunk for message in messages for chunk in message.chunks
                if isinstance(chunk, BinaryChunk)}

    async def test_typhon_heavy(self):
        await self.ready('typhon_heavy')
        feed = await self.call('run_python', packages='FileProbe',
                               script=f'data = probe.read("{self.input_feed}/report.txt")\n'
                                      'probe.write(output_dir + "/heavy.txt", data.upper())\n'
                                      f'repr(sorted(probe.names("{self.input_feed}")))')
        text = self.text_of(feed)
        self.assertIn("['report.txt', 'temp']", text)
        self.assertIn('heavy.txt', self.results(feed), text)
        self.assertEqual(bytes(self.results(feed)['heavy.txt'].try_read(0, 16)), b'ATTACHED PAYLOAD')
        self.assert_no_warnings(self.kernel)

    async def test_typhon_heavy_delivers_the_selected_line_endings(self):
        feed = await self.call(
            'run_python',
            script='with open(output_dir + "/lines.txt", "w", **{"newline": "\\r\\n"}) as f:\n'
                   '    f.write("one\\ntwo\\n")\n')
        self.assertIn('lines.txt', self.results(feed), self.text_of(feed))
        recipient = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(self.root).messages
        result = self.results(recipient)['lines.txt']
        self.assertEqual(bytes(await result.read_all_async()), b'one\r\ntwo\r\n')

    async def test_python_scripts(self):
        await self.ready('python_scripts')
        feed = await self.call('run_python_full',
                               script=f'data = sfs.read_bytes("{self.input_feed}/report.txt")\n'
                                      'sfs.write_bytes(output_dir + "/full.txt", data[::-1])\n'
                                      'print(data.decode())')
        text = self.text_of(feed)
        self.assertIn('attached payload', text)
        self.assertIn('full.txt', self.results(feed), text)
        self.assert_no_warnings(self.kernel)

    async def test_python_with_publishes_once_despite_an_exception(self):
        await self.ready('python_scripts')
        feed = await self.call(
            'run_python_full',
            script='with sfs.open(output_dir + "/large.bin", "wb") as result:\n'
                   '    result.write(b"x" * 1100000)\n'
                   '    result.flush()\n'
                   '    result.write(b"tail")\n'
                   '    raise RuntimeError("after writing")\n')
        self.assertIn('after writing', self.text_of(feed))
        results = self.results(feed)
        self.assertIn('large.bin', results)
        self.assertEqual(results['large.bin'].size, 1100004)
        self.assertEqual(bytes(await results['large.bin'].read_async(1100000, 4)), b'tail')
        recipient = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(self.root).messages
        self.assertEqual(self.results(recipient)['large.bin'].size, 1100004)

    async def test_search_by_regex_through_typhon_light(self):
        workspace = os.path.join(module_set(), 'workspace', 'regex')
        os.makedirs(os.path.join(workspace, 'sub'), exist_ok=True)
        with open(os.path.join(workspace, 'a.py'), 'w', encoding='utf-8') as handle:
            handle.write('x = 1\n# TODO: one\n# TOOODO: two\n')
        with open(os.path.join(workspace, 'sub', 'b_test.py'), 'w', encoding='utf-8') as handle:
            handle.write('nothing here\n')
        content = self.text_of(await self.call('search_files', query='TO+DO', mode='regex', path=workspace,
                                               scope='content'))
        self.assertIn('a.py:2: # TODO: one', content)
        self.assertIn('a.py:3: # TOOODO: two', content)
        names = self.text_of(await self.call('search_files', query=r'_test\.py$', mode='regex', path=workspace,
                                             max_results='5'))
        self.assertIn('sub/b_test.py', names)
        self.assertNotIn('a.py', names.split('\n')[-1])
        broken = self.text_of(await self.call('search_files', query='(unclosed', mode='regex', path=workspace))
        self.assertIn('(unclosed', broken)
        self.assert_no_warnings(self.kernel)

    async def test_safe_shell(self):
        feed = await self.call('run_shell_command', line=f'cat {self.input_feed}/report.txt; echo result > "$OUTPUT_DIR/shell.txt"',
                               commands='cat,echo')
        self.assertIn('attached payload', self.text_of(feed))
        self.assertIn('shell.txt', self.results(feed), self.text_of(feed))
        self.assert_no_warnings(self.kernel)


if __name__ == '__main__':
    unittest.main()
