# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сценарий интеграции модуля работы с файлами с исполнителями кода: TyphonHeavy (`run_python`), Python-скрипты
(`run_python_full`) и безопасная оболочка (`run_shell_command`) в одном ядре читают вложения ленты эмиттера по их полному пути и явно публикуют результаты из памяти или с разрешённого диска.

Исполняется в отдельном процессе (`test_integration.py`): в общем процессе тестов модули стендов этих исполнителей
уже заняли свои имена пакетов другими папками («один модуль — одна папка на процесс»). Имя файла — не `test_*`,
чтобы discovery общего прогона его не подхватил.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
import importlib
import os
import shutil
import tempfile
import unittest

from kernel.entities.chunks import BinaryChunk
from kernel.entities.message import Message
from kernel.snapshots import CaptureSettings
from tests._support.module_packages import load_modules
from tests._support.frames import as_module
from tests._support.waiting import within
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
                b'attached payload', extension='txt', id_tail='report')
            self.kernel.activities.kernel_add_message_atomic(self.root, Message((chunk,), author=self.root))
            self.initial = chunk

    @property
    def input_feed(self):
        return f'/mnt/attachments_in_feed_as_files/{self.root.value}'

    async def asyncTearDown(self):
        # Талоны процессов принадлежат модулю. Только его prepare_unload_async закрывает пул.
        if self.kernel.is_alive():
            await self.kernel.kernel_shutdown_async(0)      # настоящее завершение: каждый модуль прибирается сам
        self.assert_no_warnings(self.kernel, allowed=getattr(self, 'allowed_warnings', ()))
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
        return [chunk for message in messages for chunk in message.chunks if isinstance(chunk, BinaryChunk)]

    async def delivered(self, feed, expected):
        recipient = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(self.root).messages
        source = self.results(feed)
        received = self.results(recipient)
        self.assertEqual(received[0].id, self.initial.id)
        self.assertEqual(bytes(await received[0].read_all_async()), b'attached payload')
        self.assertEqual([c.visible_name for c in received[1:]], [n for n, _ in expected], self.text_of(feed))
        self.assertEqual([c.id for c in source], [c.id for c in received[1:]])
        self.assertEqual(len(set(c.id for c in source)), len(expected))
        self.assertEqual([bytes(await c.read_all_async()) for c in received[1:]], [b for _, b in expected])

    async def test_typhon_heavy(self):
        await self.ready('typhon_heavy')
        feed = await self.call('run_python', packages='FileProbe',
                               script=f'data = probe.read("{self.input_feed}/report.txt")\n'
                                      'publish_result(data.upper(), id_tail="heavy", extension="txt")\n'
                                      f'repr(sorted(probe.names("{self.input_feed}")))')
        self.assertIn("['report.txt']", self.text_of(feed))
        await self.delivered(feed, [('heavy.txt', b'ATTACHED PAYLOAD')])

    async def test_typhon_heavy_delivers_the_selected_line_endings(self):
        with tempfile.TemporaryDirectory(dir=os.path.join(module_set(), 'workspace')) as folder:
            feed = await self.call(
                'run_python', paths=folder + ' rw',
                script=f'path = "{folder.replace(os.sep, "/")}/lines.txt"\n'
                       'with open(path, "w", **{"newline": "\\r\\n"}) as f:\n'
                       '    f.write("one\\ntwo\\n")\n'
                       'publish_result(file=path)\n')
            await self.delivered(feed, [('lines.txt', b'one\r\ntwo\r\n')])

    async def test_python_scripts(self):
        await self.ready('python_scripts')
        feed = await self.call('run_python_full',
                               script=f'data = sfs.read_bytes("{self.input_feed}/report.txt")\n'
                                      'publish_result(data[::-1], id_tail="full", extension="txt")\n'
                                      'print(data.decode())')
        self.assertIn('attached payload', self.text_of(feed))
        await self.delivered(feed, [('full.txt', b'daolyap dehcatta')])

    async def test_python_publishes_once_despite_an_exception(self):
        await self.ready('python_scripts')
        feed = await self.call(
            'run_python_full',
            script='from io import BytesIO\n'
                   'result = BytesIO()\n'
                   'result.write(b"x" * 1100000)\n'
                   'result.flush()\n'
                   'result.write(b"tail")\n'
                   'publish_result(result.getvalue(), id_tail="large")\n'
                   'raise RuntimeError("after writing")\n')
        self.assertIn('after writing', self.text_of(feed))
        await self.delivered(feed, [('large.bin', b'x' * 1100000 + b'tail')])

    async def test_full_types_existing_file_and_order(self):
        await self.ready('python_scripts')
        feed = await self.call('run_python_full', script=(
            'class Export:\n    def __bytes__(self): return b"\\0a"\n'
            'publish_result(Export(), id_tail="План", extension="txt")\n'
            'publish_result(memoryview(b"two"), id_tail="План", extension="txt")\n'
            'publish_result(bytearray(), id_tail="empty")\n'
            'publish_result(3, [65], "out.txt", sep="|", end="!")\n'
            f'publish_result(file="{self.input_feed}/report.txt")\n'
            'raise ValueError("after all")'))
        self.assertIn('after all', self.text_of(feed))
        self.assertIn('3|[65]|out.txt!', self.text_of(feed))
        await self.delivered(feed, [('План.txt', b'\0a'), ('План.txt', b'two'), ('empty.bin', b''),
                                    ('report.txt', b'attached payload')])

    async def test_full_uses_selected_input(self):
        await self.ready('python_scripts')
        feed = await self.call('run_python_full', attachments=(self.initial,), script=(
            'assert sfs.listdir(feed_attachments_dir) == ["report.txt"]\n'
            'publish_result(attachment=0)\n42'))
        self.assertIn('42', self.text_of(feed))
        chunks = self.results(feed)
        self.assertEqual(len(chunks), 2, self.text_of(feed))
        self.assertEqual(chunks[-1].body_token, self.initial.body_token)
        self.assertNotEqual(chunks[-1].id, self.initial.id)
        recipient = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(self.root).messages
        self.assertEqual([c.id for c in self.results(recipient)], [self.initial.id, chunks[-1].id])

    async def test_python_refuses_projection_writes_and_invalid_names(self):
        self.allowed_warnings = ('typhon_heavy.paths_denied',)
        for tool in ('run_python', 'run_python_full'):
            for code in ('output_dir', 'publish_result(b"x", id_tail="x/y")',
                         'publish_result(b"x", extension=".txt")', 'publish_result("x", id_tail="file")',
                         'publish_result(b"a", b"b", id_tail="ambiguous")',
                         'publish_result(attachment=0, id_tail="no")', 'publish_result(attachment=True)',
                         ('sfs.' if tool == 'run_python_full' else '') +
                         'open(feed_attachments_dir + "/out.txt", "wb")'):
                with self.subTest(tool=tool, code=code):
                    feed = await self.call(tool, script=code + '\n"UNEXPECTED SUCCESS"')
                    self.assertIn('Error while running' if tool == 'run_python' else 'script failed',
                                  self.text_of(feed[-1:]))
                    await self.delivered(feed, [])

    async def test_full_cancel_during_output_discards_only_incomplete_part(self):
        await self._interrupt_publication(restore=False)

    async def test_full_snapshot_does_not_repeat_publication_on_restore(self):
        await self._interrupt_publication(restore=True)

    async def _interrupt_publication(self, *, restore):
        await self.ready('python_scripts')
        bridge = importlib.import_module('modules.python_scripts.link')
        original = bridge.WorkerLink.receive
        waiting = asyncio.Event()

        async def hold_final(link):
            frame = await original(link)
            if frame and frame[0] == 'ask' and frame[1][0] == 'output' and frame[1][1] is None:
                waiting.set()
                await within(asyncio.Event().wait())
            return frame

        bridge.WorkerLink.receive = hold_final
        script = 'publish_result(b"ok", id_tail="kept")\npublish_result(b"x" * 1100000, id_tail="lost")'
        try:
            tool = self.launch(self.kernel, self.root, 'run_python_full', (('script', script),))
            await within(waiting.wait())
            if restore:
                with as_module('tester'):
                    snapshots = self.kernel.snapshots
                    capture = snapshots.kernel_create_capture_context_atomic(CaptureSettings())
                    try:
                        frame = await capture.capture_frame_async()
                    finally:
                        snapshots.kernel_release_capture_context_atomic(capture)
                    materialized = await snapshots.kernel_materialize_snapshot_async(frame)
                    snapshots.kernel_set_snapshot_long_atomic(materialized)
            else:
                await self.kernel.activities.kernel_delete_activity_async(tool, cancel=True)
            await self.wait_gone(self.kernel, tool)
        finally:
            bridge.WorkerLink.receive = original
        await self.call('run_python_full', script='publish_result(b"new", id_tail="next")')
        recipient = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(self.root).messages
        if restore:
            self.assertIn('restart', self.text_of(recipient))
        chunks = self.results(recipient)
        self.assertEqual([c.visible_name for c in chunks], ['report.txt', 'kept.bin', 'next.bin'])
        self.assertEqual([bytes(await c.read_all_async()) for c in chunks[1:]], [b'ok', b'new'])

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
        feed = await self.call('run_shell_command',
                               line=f'cat {self.input_feed}/report.txt; echo result | publish_result --name shell.txt',
                               commands='cat,echo,publish_result')
        self.assertIn('attached payload', self.text_of(feed))
        await self.delivered(feed, [('shell.txt', b'result\n')])


if __name__ == '__main__':
    unittest.main()
