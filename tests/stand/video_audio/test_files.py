# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Файлы на входе и выходе тулов модуля: `path` читает, `dest` пишет модуль файлов — его публичными функциями
`read_binary_file_pf_async` и `write_binary_file_pf_async` (ТЗ `TZ_files_one_door.md` §4, решение владельца 09.11;
«тул в туле» со слабыми правами снят). Права на `path`/`dest` судит распознаватель по праву агента на сам тул —
здесь тул запускается напрямую, проверяется путь файла. Модули `video_audio`, `files` и `images` в одном ядре.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import collections
import os
import shutil
import tempfile

from kernel.entities.activity import AgentActivityParams
from kernel.entities.chunks import BinaryChunk
from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from kernel.entities.message import Message
from kernel.launch_config import LaunchConfiguration
from tests._support.frames import as_module
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import TOOL_FINISHED, ToolsAsyncContractCase
from tests.stand.video_audio._support import GOLDEN

MODULE = 'video_audio'
COPIES = (MODULE, 'files', 'images')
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

    async def tool(self, emitter_id, name, arguments):
        activity_id = self.launch(self.kernel, emitter_id, name, tuple(arguments))
        await self.wait_gone(self.kernel, activity_id, seconds=120)
        message = self._last.get(activity_id)
        text = ''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text')) if message else ''
        return Outcome(self._finished[activity_id].outcome, text, message)

    async def test_path_reads_a_file(self):
        shutil.copyfile(os.path.join(GOLDEN, 'voice.flac'), os.path.join(self.workspace, 'voice.flac'))
        done = await self.tool(self.agent(), 'audio_info', (('path', 'voice.flac'),))
        self.assertIn('flac', done.text, done.text)

    async def test_path_on_a_feed_point(self):
        """путь по ID — вложения ленты того, кто позвал тул: та же дверь модуля файлов."""
        agent = self.agent()
        with open(os.path.join(GOLDEN, 'voice.flac'), 'rb') as stream:
            data = stream.read()
        with as_module('tester'):
            chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
                data, extension='flac', identifier=new_identifier_with_custom_tail(ChunkId, 'voice'))
            self.kernel.activities.kernel_add_message_atomic(agent, Message((chunk,), author=agent))
        done = await self.tool(agent, 'audio_info', (('path', f'/mnt/attachments_in_feed_as_files/{agent.value}/voice.flac'),))
        self.assertIn('flac', done.text, done.text)

    async def test_missing_path_is_a_refusal_with_the_path(self):
        done = await self.tool(self.agent(), 'audio_info', (('path', 'nowhere.flac'),))
        self.assertIn('nowhere.flac', done.text)
        self.assertNotIn('duration', done.text)

    async def test_dest_writes_a_file(self):
        shutil.copyfile(os.path.join(GOLDEN, 'video.mkv'), os.path.join(self.workspace, 'clip.mkv'))
        done = await self.tool(self.agent(), 'video_extract_audio', (('path', 'clip.mkv'), ('to', '1'),
                                                                     ('dest', 'sound.wav')))
        self.assertTrue(done.text.startswith('written: sound.wav'), done.text)
        with open(os.path.join(self.workspace, 'sound.wav'), 'rb') as stream:
            self.assertEqual(stream.read(4), b'RIFF')

    async def test_storyboard_writes_png_and_names_a_write_failure(self):
        shutil.copyfile(os.path.join(GOLDEN, 'video.mkv'), os.path.join(self.workspace, 'story.mkv'))
        arguments = (('path', 'story.mkv'), ('count', '1'))
        done = await self.tool(self.agent(), 'video_storyboard', arguments + (('dest', 'sheet.png'),))
        self.assertTrue(done.text.startswith('written: sheet.png'), done.text)
        with open(os.path.join(self.workspace, 'sheet.png'), 'rb') as stream:
            self.assertEqual(stream.read(8), b'\x89PNG\r\n\x1a\n')

        os.mkdir(os.path.join(self.workspace, 'blocked.png'))
        refused = await self.tool(self.agent(), 'video_storyboard', arguments + (('dest', 'blocked.png'),))
        self.assertIn('Frames extracted (1). Could not write the result.', refused.text)
        self.assertIn('blocked.png', refused.text)
        self.assertNotIn(self.workspace, refused.text)
        self.assert_no_warnings(self.kernel)

    async def test_dest_in_missing_folders(self):
        shutil.copyfile(os.path.join(GOLDEN, 'video.mkv'), os.path.join(self.workspace, 'clip2.mkv'))
        done = await self.tool(self.agent(), 'video_extract_audio', (('path', 'clip2.mkv'), ('to', '1'),
                                                                     ('dest', 'out/deep/sound.wav')))
        self.assertTrue(done.text.startswith('written: out/deep/sound.wav'), done.text)
        target = os.path.join(self.workspace, 'out', 'deep', 'sound.wav')
        with open(target, 'rb') as stream:
            self.assertEqual(stream.read(4), b'RIFF')
        self.assertEqual([name for name in os.listdir(os.path.dirname(target)) if name.endswith('.partial')], [])
