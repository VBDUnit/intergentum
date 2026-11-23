# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сохранение оригинального чанка и его файлового адреса при атомарной замене ленты."""
from pathlib import Path
from tempfile import TemporaryDirectory

from kernel.acts.names import FS_FILE_READ_ACT_NAME
from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.multimodal import Processor, SingleShotSession
from tests._support.frames import as_activity
from tests.contract.kernel.snapshots._support import _SnapshotsMixin
from tests.stand.compress._support import CompressStandCase, as_module, module_dir
from tests.stand.compress.test_feed_stand import COUNT

BINARY = {'assert': 'chunk.is_binary_with_size_in_range', 'min': 0, 'max': 1000}


class Shorten(SingleShotSession):
    result = None

    def process(self, input, parameters):
        return self.result


class OriginalAttachmentsTest(_SnapshotsMixin, CompressStandCase):
    EXTRA = ('files',)

    async def asyncSetUp(self):
        workspace = self.enterContext(TemporaryDirectory())
        settings = Path(module_dir('files', self.EXTRA)) / 'settings.toml'
        stock = settings.read_text(encoding='utf-8')
        settings.write_text(stock.replace('override = ""', f'override = {workspace!r}', 1), encoding='utf-8')
        try:
            await super().asyncSetUp()
        finally:
            settings.write_text(stock, encoding='utf-8')
        self.room_id, self.agent = self.room(self.kernel)
        self.acts = self.kernel.activities
        self.addCleanup(setattr, Shorten, 'result', None)

    def put_file(self, *, draft=False):
        with as_module('tester'):
            original = self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                b'original body', extension='bin', type_hint='application/octet-stream',
                identifier=new_identifier_with_custom_tail(ChunkId, 'asset'))
            source = Message((original,))
            if draft:
                source.meta.set(AREA_GLOBAL, 'files.draft', 'draft.bin')
            self.acts.kernel_add_message_atomic(self.agent, source)
            Shorten.result = self.acts.kernel_copy_chunk_atomic(original, content=b'new')
            self.kernel.multimodal.kernel_register_effector_atomic(Processor(
                name='processor_test_shorten', session=Shorten, types=('application/octet-stream',), max_duration=5))
        return source, original

    async def compress(self, **options):
        policy = {
            'targets': [{'chunk_assertion': BINARY, 'analyzer': 'analyzer_binary_size',
                         'aggregator': {'kind': 'SUM'}, 'target_value': 3}],
            'phases': [{'max_iterations': 1, 'actions': [
                {'kind': 'REPLACE_EACH', 'effector': 'processor_test_shorten',
                 'chunk_assertion': BINARY, 'batch_limits': [COUNT]}]}],
            **options,
        }
        with as_module('tester'):
            report = await self.ctx.kernel_call_module_function_async('compress', 'compress_feed', self.agent,
                                                                      None, None, policy)
        self.assertTrue(report['success'], report)

    def attachment(self, name):
        path = f'/mnt/attachments_in_feed_as_files/{self.agent.value}/{name}'
        with as_module('tester'):
            return self.ctx.kernel_call_module_function_atomic('files', 'feed_attachment', path, self.agent)

    def messages(self):
        return self.acts.kernel_get_feed_messages_non_atomic(self.agent)

    async def test_original_keeps_name_id_and_body_after_i_and_p(self):
        source, original = self.put_file()
        capture = self.context(self.kernel)
        self.addCleanup(self.release, self.kernel, capture)
        first = capture.capture_frame()
        self.addCleanup(first.release)
        await self.compress()
        tail = capture.try_capture_p_frame()
        self.addCleanup(tail.release)

        archive, derivative = self.messages()
        self.assertEqual(derivative.id, source.id)
        self.assertIs(archive.chunks_non_atomic()[0], original)
        self.assertIs(self.attachment('asset.bin'), original)
        self.assertNotEqual(derivative.chunks_non_atomic()[0].visible_name, 'asset.bin')
        self.assertIs(archive.meta.get(AREA_GLOBAL, 'inference.hidden'), True)
        self.assertIs(archive.meta.get(AREA_GLOBAL, 'no_forward'), True)
        self.assertTrue(any(key.area == AREA_SEMILOCAL and key.owner == 'compress'
                            and key.name == 'compress.old_chunks' and value is True
                            for key, value in archive.meta.pairs()))

        collection = {body.token: bytes(body.chunk.try_read_all()) for frame in (first, tail) for body in frame.bodies}
        await self.load_world(self.kernel, first, (tail,), bodies=collection)
        restored = self.attachment('asset.bin')
        self.assertEqual(restored.id, original.id)
        self.assertEqual(bytes(restored.try_read_all()), b'original body')

    async def test_draft_has_one_binary_owner(self):
        _, original = self.put_file(draft=True)
        await self.compress()
        self.assertIs(self.attachment('temp/draft.bin'), original)
        drafts = [message for message in self.messages() if message.meta.try_get(AREA_GLOBAL, 'files.draft')[0]]
        self.assertEqual(len(drafts), 1)
        self.assertEqual(drafts[0].chunks_non_atomic(), (original,))
        path = f'/mnt/attachments_in_feed_as_files/{self.agent.value}/temp/draft.bin'
        with as_activity('tester', self.agent, self.room_id):
            data = self.ctx.kernel_get_act_atomic(FS_FILE_READ_ACT_NAME).run(path).value
        self.assertEqual(data, b'original body')

    async def test_policy_can_discard_original(self):
        source, original = self.put_file()
        await self.compress(preserve_binary_originals=False)
        self.assertEqual(self.messages(), (source,))
        self.assertNotEqual(self.attachment('asset.bin').id, original.id)
