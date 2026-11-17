# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Недостающие папки пути при записи — под НАСТОЯЩИМ правом (трасса `weasel` 07.11, письмо головной сессии).

Настоящие роли, распознаватель, пересылка и модуль файлов в одном ядре; право агента на `write_file` и
`write_binary_file` ограничено утверждением `path.inside` (асинхронным), как у стоковых ролей. Прежняя правка (06.11)
перепроверяла права на каждую создаваемую папку синхронной проверкой распознавателя: на асинхронном дереве та отвечала
«не проверено», и агент получал ложное «папки нет». Права судит распознаватель — один раз, на фактический вызов; тело
тула их не судит.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import collections
import os
import shutil
import tempfile

from kernel.entities.activity import AgentActivityParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.launch_config import LaunchConfiguration
from tests._support.frames import as_module
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import TOOL_FINISHED, ToolsAsyncContractCase
from tests.stand.roles._support import _FAKE_INFERENCE

COPIES = ('roles', 'recognizer', 'forwarding', 'files')
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
Outcome = collections.namedtuple('Outcome', 'outcome text')
_SET = []


def module_set():
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-files-parents-')
        atexit.register(shutil.rmtree, folder, True)
        for name in COPIES:
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        workspace = os.path.join(folder, 'workspace')
        os.makedirs(workspace)
        settings = os.path.join(folder, 'files', 'settings.toml')
        with open(settings, encoding='utf-8') as handle:
            text = handle.read()
        with open(settings, 'w', encoding='utf-8') as handle:
            handle.write(text.replace('override = ""', f'override = {workspace!r}', 1))
        os.makedirs(os.path.join(folder, 'inference'))
        with open(os.path.join(folder, 'inference', 'main.py'), 'w', encoding='utf-8') as handle:
            handle.write(_FAKE_INFERENCE)
        _SET.append((folder, workspace))
    return _SET[0]


class ParentsUnderRealRights(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        folder, self.workspace = module_set()
        self.kernel = self.make_tools_kernel(launch=LaunchConfiguration(settings_dir=self.tmp_dir('fp-settings-')))
        load_modules(self.kernel, folder, {name: {'critical': True} for name in COPIES})
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async)
        self.room_id, self.root = self.room(self.kernel)
        self._last, self._finished = {}, {}
        self.subscribe(self.kernel, BEFORE_DELETE, self._keep_last, module='stand-last')
        self.subscribe(self.kernel, TOOL_FINISHED, self._keep_finished, module='stand-finished')
        self.research = os.path.join(self.workspace, 'research')
        shutil.rmtree(self.research, ignore_errors=True)

    def _keep_last(self, payload):
        if payload.last_message is not None:
            self._last[payload.activity_id] = payload.last_message

    def _keep_finished(self, payload):
        self._finished[payload.activity_id] = payload

    def agent(self):
        with as_module('tester'):
            return self.kernel.activities.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams())

    async def grant_inside(self, activity_id, tool, path_argument, others):
        """Право как у стоковых ролей: путь — только внутри `research/` рабочей папки (асинхронное `path.inside`)."""
        inside = f'assert: path.inside\ndir: "{self.research}"\n'
        arguments = {path_argument: {'constraint': inside}}
        arguments.update({name: {'constraint': 'assert: str.length_in_range\nmin: 0\nmax: 1000000\n'}
                          for name in others})
        if tool == 'write_file':
            arguments['mode'] = {'constraint': 'assert: str.value_in\nvalues: [auto, text, attachment]\n'}
        with as_module('tester'):
            await self.kernel.modules.kernel_call_module_function_async(
                'roles', 'roles_set_tool_grant', activity_id, tool, {'tool': tool, 'arguments': arguments}, 'add')

    async def tool(self, emitter_id, name, arguments):
        activity_id = self.launch(self.kernel, emitter_id, name, tuple(arguments))
        await self.wait_gone(self.kernel, activity_id, seconds=60)
        message = self._last.get(activity_id)
        text = ''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text')) if message else ''
        return Outcome(self._finished[activity_id].outcome, text)

    async def test_write_file_creates_two_missing_folders(self):
        agent = self.agent()
        await self.grant_inside(agent, 'write_file', 'path', ('text', 'content', 'expect', 'encoding', 'format'))
        target = os.path.join(self.research, 'gpu_nvidia_ai', 'plan.md')
        done = await self.tool(agent, 'write_file', (('path', target), ('text', '# plan\n')))
        self.assertTrue(os.path.isfile(target), done.text)
        with open(target, encoding='utf-8') as stream:
            self.assertEqual(stream.read(), '# plan\n')
        self.assertIn(self.research, done.text, 'в ответе — верхняя созданная папка')
        self.assertIn('gpu_nvidia_ai', done.text)

    async def test_listing_limits_are_defaults_without_a_right_to_override(self):
        os.makedirs(self.research, exist_ok=True)
        with open(os.path.join(self.research, 'file.txt'), 'w', encoding='utf-8') as stream:
            stream.write('file')
        agent = self.agent()
        await self.grant_inside(agent, 'list_dir', 'path', ('filter', 'format', 'max_depth'))

        async def recognized(arguments):
            acts = self.kernel.activities
            before = len(acts.kernel_get_feed_snapshot_non_atomic(agent).messages)
            with as_module('tester'):
                text = self.kernel.kernel_generate_tool_call_text_atomic('list_dir', arguments)
                message = Message((TextChunk(text),), author=agent)
                acts.kernel_add_message_atomic(agent, message)

            def reply():
                feed = acts.kernel_get_feed_snapshot_non_atomic(agent).messages
                return [''.join(c.text for c in m.chunks if isinstance(c, TextChunk))
                        for m in feed[before:] if m.id != message.id and m.chunks]

            self.assertTrue(await self.wait_for(lambda: any(reply())))
            return '\n'.join(reply())

        done = await recognized((('path', self.research),))
        self.assertIn('file.txt', done)
        for name in ('max_lines', 'max_line_length'):
            denied = await recognized((('path', self.research), (name, '1000000')))
            self.assertIn(name, denied)
            self.assertNotIn('file.txt', denied)
        self.assert_no_warnings(self.kernel)

    async def test_write_binary_file_creates_missing_folders(self):
        agent = self.agent()
        await self.grant_inside(agent, 'write_binary_file', 'path', ('content', 'expect'))
        chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'\x00\x01data', extension='bin')
        target = os.path.join(self.research, 'deep', 'er', 'blob.bin')
        done = await self.tool(agent, 'write_binary_file', (('path', target), ('content', (chunk,))))
        self.assertTrue(os.path.isfile(target), done.text)
        with open(target, 'rb') as stream:
            self.assertEqual(stream.read(), b'\x00\x01data')
