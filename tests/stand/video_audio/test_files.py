# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Файлы на входе и выходе тулов модуля (решение владельца 02.11): `path` — тул сам зовёт `read_binary_file`, `dest` —
`write_binary_file`, печатью вызова в свою ленту; права на файловые тулы — СЛАБЫЕ (модуль ролей), действуют только с
сильным правом агента выше по родословной. Настоящие роли, распознаватель, пересылка и модуль файлов в одном ядре.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import collections
import os
import shutil
import tempfile

from kernel.entities.activity import AgentActivityParams
from kernel.launch_config import LaunchConfiguration
from tests._support.frames import as_module
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import TOOL_FINISHED, ToolsAsyncContractCase
from tests.stand.roles._support import _FAKE_INFERENCE
from tests.stand.video_audio._support import GOLDEN

MODULE = 'video_audio'
COPIES = (MODULE, 'roles', 'recognizer', 'forwarding', 'files')
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
Outcome = collections.namedtuple('Outcome', 'outcome text message')
_SET = []


def module_set():
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-video-audio-files-')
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


class FilesStand(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        folder, self.workspace = module_set()
        self.kernel = self.make_tools_kernel(launch=LaunchConfiguration(settings_dir=self.tmp_dir('va-settings-')))
        load_modules(self.kernel, folder, {name: {'critical': True} for name in COPIES})
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async)
        self.room_id, self.root = self.room(self.kernel)
        self._last, self._finished = {}, {}
        self.subscribe(self.kernel, BEFORE_DELETE, self._keep_last, module='stand-last')
        self.subscribe(self.kernel, TOOL_FINISHED, self._keep_finished, module='stand-finished')

    async def asyncTearDown(self):
        await self.kernel.multimodal.shutdown_pool_async(emergency=True)
        await super().asyncTearDown()

    def _keep_last(self, payload):
        if payload.last_message is not None:
            self._last[payload.activity_id] = payload.last_message

    def _keep_finished(self, payload):
        self._finished[payload.activity_id] = payload

    def agent(self):
        with as_module('tester'):
            return self.kernel.activities.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams())

    async def grant(self, activity_id, tool, arguments):
        right = {'tool': tool, 'arguments': {name: {'constraint': 'assert: const.true\n'} for name in arguments}}
        with as_module('tester'):
            await self.kernel.modules.kernel_call_module_function_async('roles', 'roles_set_tool_grant', activity_id,
                                                                        tool, right, 'add')

    async def tool(self, emitter_id, name, arguments):
        activity_id = self.launch(self.kernel, emitter_id, name, tuple(arguments))
        await self.wait_gone(self.kernel, activity_id, seconds=120)
        message = self._last.get(activity_id)
        text = ''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text')) if message else ''
        return Outcome(self._finished[activity_id].outcome, text, message)

    async def test_path_needs_the_agent_right(self):
        shutil.copyfile(os.path.join(GOLDEN, 'voice.flac'), os.path.join(self.workspace, 'voice.flac'))
        agent = self.agent()
        refused = await self.tool(agent, 'video_info', (('path', 'voice.flac'),))
        self.assertNotIn('duration', refused.text)
        await self.grant(agent, 'read_binary_file', ('path', 'context'))
        done = await self.tool(agent, 'audio_info', (('path', 'voice.flac'),))
        self.assertIn('flac', done.text, done.text)

    async def test_dest_writes_a_file(self):
        shutil.copyfile(os.path.join(GOLDEN, 'video.mkv'), os.path.join(self.workspace, 'clip.mkv'))
        agent = self.agent()
        await self.grant(agent, 'read_binary_file', ('path', 'context'))
        await self.grant(agent, 'write_binary_file', ('path', 'content', 'expect'))
        done = await self.tool(agent, 'video_extract_audio', (('path', 'clip.mkv'), ('to', '1'),
                                                              ('dest', 'sound.wav')))
        self.assertTrue(done.text.startswith('written: sound.wav'), done.text)
        with open(os.path.join(self.workspace, 'sound.wav'), 'rb') as stream:
            self.assertEqual(stream.read(4), b'RIFF')
