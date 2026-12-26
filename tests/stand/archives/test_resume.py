# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Прогресс и продолжение архивов через настоящие I/P-кадры и процессы пула."""
import os

from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.meta import AREA_GLOBAL
from kernel.snapshots import LoadParams
from tests._support.frames import as_module
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase
from tests.stand.archives._support import ArchivesStandCase, BEFORE_DELETE, tar_gz_bytes


def marked(message):
    return any(key.owner == 'archives' and key.name == 'tool_state' and value is True
               for key, value in message.meta)


def text_of(message):
    return ''.join(chunk.text for chunk in message.chunks if isinstance(chunk, TextChunk))


class ArchiveResumeStand(ArchivesStandCase, SnapshotsAsyncContractCase):
    def stop_at_checkpoint(self, count):
        control = {'activity': None, 'count': 0, 'paused': False}

        def added(activity, message):
            if activity != control['activity'] or control['paused']:
                return
            if message.meta.try_get(AREA_GLOBAL, 'no_forward') != (True, True):
                return
            control['count'] += 1
            if control['count'] == count:
                self.kernel.globals.kernel_pause_world_atomic()
                control['paused'] = True

        def single(payload):
            added(payload.activity_id, payload.message)

        def multi(payload):
            for activity, message in payload.items:
                added(activity, message)

        self.subscribe(self.kernel, 'after_kernel_add_message_atomic', single, module='tester')
        self.subscribe(self.kernel, 'after_kernel_add_multi_messages_atomic', multi, module='tester')
        return control

    async def extract_from_snapshot(self, archive, stop, *, delta=False, arguments=(), capture=None,
                                    load_params=None):
        control = self.stop_at_checkpoint(stop)
        with as_module('tester'):
            self.kernel.globals.kernel_pause_world_atomic()
        activity = self.launch(self.kernel, self.root, 'archive_extract', (('archive_path', (archive,)),) + arguments)
        control['activity'] = activity
        context = self.context(self.kernel, **(capture or {}))
        self.addCleanup(self.release, self.kernel, context)
        before = context.capture_frame() if delta or not stop else None
        if stop:
            with as_module('tester'):
                self.kernel.globals.kernel_resume_world_atomic()
            self.assertTrue(await self.wait_for(lambda: control['paused']), 'нет контрольной точки')
        frames = (context.capture_frame(),) if delta else ()
        frame = before if before is not None else context.capture_frame()
        finished = []

        def grab(payload):
            if payload.activity_id == activity:
                finished.append(self.kernel.activities.kernel_get_feed_snapshot_non_atomic(activity).messages)

        await self.load_world(self.kernel, frame, frames, params=load_params)
        self.subscribe(self.kernel, BEFORE_DELETE, grab, module='tester')
        with as_module('tester'):
            self.kernel.globals.kernel_resume_world_atomic()
        await self.wait_gone(self.kernel, activity)
        self.assertEqual(len(finished), 1)
        if load_params is None:
            self.assert_no_warnings(self.kernel)
        return finished[0]

    async def assert_extracted(self, feed, expected):
        checkpoints = [message for message in feed if marked(message)]
        self.assertEqual(len(checkpoints), len(expected) + 1)
        self.assertEqual([len(message.chunks) for message in checkpoints], [1] + [2] * len(expected))
        attachments = feed[-1].chunks[1:]
        self.assertEqual(len({chunk.id for chunk in attachments}), len(expected))
        self.assertEqual([chunk.visible_name for chunk in attachments], [name for name, _ in expected])
        self.assertEqual([bytes(await chunk.read_async(0, chunk.size)) for chunk in attachments],
                         [data for _, data in expected])
        self.assertTrue(all(isinstance(chunk, BinaryChunk) for chunk in attachments))

    async def test_p_frame_continues_zip_between_members(self):
        archive = self.zip({'first/a.txt': b'A', 'second/a.txt': b'B', 'c.txt': b'C'})
        feed = await self.extract_from_snapshot(archive, stop=2, delta=True)
        await self.assert_extracted(feed, [('a.txt', b'A'), ('a.txt', b'B'), ('c.txt', b'C')])
        sources = [chunk.meta.find_visible('archives.extracted_from')[1]['member'] for chunk in feed[-1].chunks[1:]]
        self.assertEqual(sources, ['first/a.txt', 'second/a.txt', 'c.txt'])
        self.assertTrue(any('Files saved: 1 of 3.' in text_of(item) for item in feed))

    async def test_i_frame_replays_compressed_tar_to_continue(self):
        archive = self.chunk(tar_gz_bytes({'a.txt': b'A', 'b.txt': b'B'}), 'application/gzip', 'gz')
        feed = await self.extract_from_snapshot(archive, stop=2)
        await self.assert_extracted(feed, [('a.txt', b'A'), ('b.txt', b'B')])
        self.assertTrue(any('Files saved: 1 of 2.' in text_of(item) for item in feed))

    async def test_i_frame_can_finish_using_only_saved_members(self):
        feed = await self.extract_from_snapshot(self.zip({'a.txt': b'A'}), stop=2)
        await self.assert_extracted(feed, [('a.txt', b'A')])
        self.assertTrue(any('Files saved: 1 of 1.' in text_of(item) for item in feed))

    async def test_i_frame_before_plan_starts_as_a_normal_call(self):
        feed = await self.extract_from_snapshot(self.zip({'a.txt': b'A'}), stop=0)
        await self.assert_extracted(feed, [('a.txt', b'A')])
        self.assertTrue(any('Files extracted: 0 of 1.' in text_of(item) for item in feed))


    async def test_missing_bodies_report_interruption(self):
        archive = self.zip({'a.txt': b'A', 'b.txt': b'B'})
        feed = await self.extract_from_snapshot(archive, stop=2, capture={'bodies': 'skip'},
                                                load_params=LoadParams(missing_body='corrupted'))
        self.assertIn('snapshot is missing required chunk data', text_of(feed[-1]))
        self.assertEqual(len(feed[-1].chunks), 1)

    async def test_restored_secret_aborts_extraction(self):
        archive = self.zip({'a.txt': b'A'})
        feed = await self.extract_from_snapshot(archive, stop=0, arguments=(('password', 'fixture-secret'),))
        self.assertIn('intentionally not saved', text_of(feed[-1]))
        self.assertFalse(any(marked(item) for item in feed))

    async def test_restored_destination_call_does_not_write(self):
        archive = self.zip({'a.txt': b'A'})
        destination = 'restore-abort'
        feed = await self.extract_from_snapshot(archive, stop=0, arguments=(('dest', destination),))
        self.assertIn('interrupted', text_of(feed[-1]).casefold())
        self.assertFalse(os.path.exists(os.path.join(self.workspace, destination)))


class ArchiveProgressStand(ArchivesStandCase):
    async def test_check_and_create_write_progress_to_own_feed(self):
        archive = self.zip({'a.txt': b'A'})
        checked = await self.call('archive_test', archive_path=(archive,))
        self.assertTrue(any('Files checked: 0 of 1.' in text_of(item) for item in checked[:-1]))
        self.assertIn('all intact', text_of(checked[-1]))

        created = await self.call('archive_create', files=(archive,))
        self.assertTrue(any('Packing 1 files.' in text_of(item) for item in created[:-1]))
        self.assertIsInstance(created[-1].chunks[1], BinaryChunk)
        self.assert_no_warnings(self.kernel)
