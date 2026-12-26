# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пути сцены проходят files: ленточная точка, рабочая папка, запрет реального диска."""
from tests._support.chunk_records import recorded_chunk
import importlib
import os
import shutil
import tempfile

from tests.base import ROOT
from tests._support.module_packages import load_modules
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase
from tests.stand.graphics3d.test_tools import _ToolCalls

_SET = []


def module_set():
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='graphics3d-files-stand-')
        atexit.register(shutil.rmtree, folder, True)
        for name in ('files', 'graphics3d'):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        workspace = os.path.join(folder, 'workspace')
        os.makedirs(workspace)
        path = os.path.join(folder, 'files', 'settings.toml')
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write(text.replace('override = ""', f'override = {workspace!r}', 1))
        _SET.append((folder, workspace))
    return _SET[0]


class FilePathsTest(_ToolCalls):
    async def asyncSetUp(self):
        await ToolsAsyncContractCase.asyncSetUp(self)
        folder, self.workspace = module_set()
        self.kernel = self.make_tools_kernel()
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async)
        self.addAsyncCleanup(self._shutdown_pool)
        load_modules(self.kernel, folder, {'files': {'critical': True}, 'graphics3d': {'critical': True}})
        self.room_id, self.root = self.room(self.kernel)
        self.m3d = importlib.import_module('modules.graphics3d.lib.micro3d')
        self.files = importlib.import_module('modules.files.state')

    def put(self, name):
        path = os.path.join(self.workspace, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as stream:
            stream.write(self.encoded('stl'))
        return path

    async def test_feed_path_reads_the_attached_scene(self):
        self.attach('washer', self.encoded('stl'), hint='model/stl', extension='stl')
        text, chunks = await self.answer('get_scene_info', scene=f'/mnt/attachments_in_feed_as_files/{self.root.value}/washer.stl', faces='false')
        self.assertIn('triangles', text)
        self.assertEqual(chunks, ())

    async def test_scene_id_and_marked_id_select_the_attached_scene(self):
        chunk = self.attach('washer', self.encoded('stl'), hint='model/stl', extension='stl')
        for reference in (chunk.attachment_reference, 'attachment id=' + chunk.attachment_reference.swapcase()):
            text, chunks = await self.answer('get_scene_info', scene=reference, faces='false')
            self.assertIn('triangles', text)
            self.assertEqual(chunks, ())
        text, results = await self.answer('import_model', filepath='attachment id=' + chunk.attachment_reference)
        self.assertEqual([result.visible_name for result in results], ['washer.m3d'], text)
        self.put('relative/has_scene.stl')
        text, chunks = await self.answer('get_scene_info', scene='attachment id=./relative/has_scene.stl', faces='false')
        self.assertIn('ID', text)
        self.assertNotIn('triangles', text)
        self.assertEqual(chunks, ())

    async def test_ambiguous_scene_id_is_refused_before_decoding(self):
        from kernel.entities.identifiers import ChunkId
        from kernel.entities.message import Message
        from tests._support.frames import as_module
        head = ChunkId.generate().value
        with as_module('tester'):
            chunks = tuple(recorded_chunk(self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
                data, extension='stl'), ChunkId(head + '__' + suffix))
                for suffix, data in (('QUFB', b'first'), ('QUFb', b'second')))
            self.kernel.activities.kernel_add_message_atomic(self.root, Message(chunks, author=self.root))
        text, result = await self.answer('get_scene_info', scene=chunks[0].id.value + '.stl', faces='false')
        self.assertIn('matches multiple attachments', text)
        self.assertEqual(result, ())

    async def test_relative_path_uses_the_working_directory(self):
        self.put('relative/model.stl')
        text, _chunks = await self.answer('get_scene_info', scene='relative/model.stl', faces='false')
        self.assertIn('triangles', text)

    async def test_real_disk_denial_is_not_bypassed_by_the_scene_loader(self):
        path = self.put('denied/model.stl')
        self.files.SETTINGS.real_fs.deny_real = True
        text, chunks = await self.answer('get_scene_info', scene=path, faces='false')
        self.assertNotIn('triangles', text)
        self.assertIn('cannot be read', text)
        self.assertEqual(chunks, ())
