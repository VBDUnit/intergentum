# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Выборочное чтение снимка через контекст модуля и штатные акты файлов."""
import asyncio
import os

from kernel.blocks import BlockCorruptedError, BlockFingerprintError, BlockReadError
from kernel.blocks.policy import crc_table
from kernel.entities.activity import ISOLATION_PROCESS, SHELL_ORDERED
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import ChunkId, RoomId
from kernel.entities.message import Message
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.modules import ModuleContext
from kernel.serialization import kernel_serialize_non_atomic
from kernel.serialization.format import EMPTY_MAGIC
from kernel.serialization.record import Record
from kernel.snapshots import BODIES_SKIP, FRAME_I, FRAME_P, SnapshotChainError, SnapshotError, records as fr
from tests._support import world
from tests.contract.kernel.block_manager._support import _BlocksMixin
from tests.contract.kernel.snapshots._support import DEADLINE, SnapshotsAsyncContractCase, as_module, world_view
from tests.golden.snapshots import builders

TOKEN = 'body-1992'


def _frame(kind, number, base, *records):
    return kernel_serialize_non_atomic((builders._header(kind, number, base), *records))


def _deferred(size, hashes=None, window=None):
    payload = fr.deferred_payload(TOKEN, size, 'in_memory', None, None, hashes, window, 'cold', 'policy')
    return Record(fr.LABEL_BODY, (2, 1, TOKEN, fr.BODY_PAYLOAD_DEFERRED, tuple(payload)))


def _feed(*bodies):
    chunks = tuple(Record(fr.LABEL_BINARY_CHUNK_BODY_REF, (1, identifier, 'application/octet-stream', 'dat', size,
                                                           number, fr.meta_record(())))
                   for identifier, size, number in bodies)
    message = Record(fr.LABEL_MESSAGE, (1, builders.MESSAGE_ID, 'none', None, builders.WHEN, 0, fr.meta_record(()), chunks))
    return builders._root(None, (message,))


def _shell(identifier, feed=None):
    return fr.activity(identifier, 'room', None, None, None, None, (), False, builders.WHEN, (), False,
                       fr.meta_record(()), feed, builders.ROOT_ID, ISOLATION_PROCESS, SHELL_ORDERED)


class SnapshotReadTest(_BlocksMixin, SnapshotsAsyncContractCase):
    @staticmethod
    def module(kernel):
        return ModuleContext(kernel, kernel.modules, 'tester')

    async def test_chunks_match_replay_without_touching_live_feed(self):
        kernel = self.make_snapshot_kernel()
        _, root_id = self.room(kernel)
        _, other_root = self.room(kernel)
        shared = TextChunk('в двух лентах')
        old = TextChunk('начало')
        replace = TextChunk('редакция')
        new = TextChunk('замена')
        with as_module('tester'):
            old.meta.set(AREA_SEMILOCAL, 'marker', 1)
            old.meta.set(AREA_SEMILOCAL, 'obsolete', True)
            activities = kernel.activities
            shared_message = activities.kernel_add_message_atomic(root_id, Message((shared,)))
            activities.kernel_add_message_atomic(other_root, Message((shared,)))
            text_message = activities.kernel_add_message_atomic(root_id, Message((old,)))
            changed_message = activities.kernel_add_message_atomic(root_id, Message((replace,)))
        context = self.context(kernel, notifications=False)
        first = context.capture_frame()
        edited_id = ChunkId.generate()
        activities.kernel_pour_text_extension_atomic(root_id, text_message, 0, edited_id, ' конец', ())
        edited = activities.kernel_get_message_atomic(root_id, text_message).chunks_non_atomic()[0]
        extension = context.try_capture_p_frame()
        self.assertTrue(self.records(extension, fr.LABEL_MESSAGE_TEXT_EXTENDED))
        with as_module('tester'):
            edited.meta.set(AREA_SEMILOCAL, 'marker', 2)
            edited.meta.delete(AREA_SEMILOCAL, 'obsolete')
            activities.kernel_remove_message_atomic(root_id, shared_message)
            activities.kernel_replace_message_content_atomic(root_id, changed_message, Message((new,)), 'keep_meta')
        tail = context.try_capture_p_frame()
        self.release(kernel, context)
        saved = world_view(self.snapshot_i(kernel))
        self.add(kernel, root_id, 'живое изменение после съёмки')
        live = world_view(self.snapshot_i(kernel))
        ids = (old.id, shared.id, str(edited_id), replace.id, new.id)
        async with await self.module(kernel).kernel_open_snapshot_read_async(first, (extension, tail)) as snapshot:
            results = await snapshot.get_chunks_async(ids)
            self.assertEqual({key: result.status for key, result in results.items()},
                             {old.id: 'absent', shared.id: 'found', str(edited_id): 'found',
                              replace.id: 'absent', new.id: 'found'})
            self.assertEqual((await snapshot.get_chunks_async((edited_id,)))[edited_id].chunk.id, edited_id)
        self.assertEqual(world_view(self.snapshot_i(kernel)), live)
        await self.load_world(kernel, first, (extension, tail))
        self.assertEqual(world_view(self.snapshot_i(kernel)), saved)
        restored = activities.kernel_get_message_atomic(root_id, text_message).chunks_non_atomic()[0]
        extracted = results[str(edited_id)].chunk
        self.assertEqual((extracted.id, extracted.text, extracted.meta.all_pairs_raw()),
                         (restored.id, restored.text, restored.meta.all_pairs_raw()))
        self.assertEqual(extracted.text, 'начало конец')
        self.assertEqual([(key.name, key.owner, value) for key, value in extracted.meta.all_pairs_raw()],
                         [('marker', 'tester', 2)])

    async def test_nested_sources_and_coverage_and_old_lines_disappear_with_shell(self):
        kernel = self.make_snapshot_kernel()
        room = builders.ROOM_ID
        other = str(RoomId.generate())
        child = _frame(FRAME_I, 1, None, _deferred(5), _feed((builders.CHUNK_ID, 5, 1)))
        mirrored = str(RoomId.generate())
        root = _frame(FRAME_I, 1, None, _deferred(4), _feed((builders.CHUNK_ID, 4, 1)), _shell(room), _shell(other),
                      _shell(mirrored, fr.feed(0, ())),
                      fr.child_frame(room, FRAME_I, 1, None, child),
                      fr.child_frame(other, FRAME_P, 2, 1, EMPTY_MAGIC))
        tail = _frame(FRAME_P, 3, 2, fr.child_frame(room, FRAME_P, 2, 1, EMPTY_MAGIC))
        module = self.module(kernel)
        bodies = {TOKEN: b'root', ((room,), TOKEN): b'child'}
        async with await module.kernel_open_snapshot_read_async(root, (EMPTY_MAGIC, tail), bodies=bodies) as snapshot:
            self.assertEqual(snapshot.incomplete_worlds, {(other,), (mirrored,)})
            key = builders.CHUNK_ID
            result = (await snapshot.get_chunks_async((key,)))[key]
            self.assertEqual((result.status, set(result.worlds)), ('ambiguous', {(), (room,)}))
            for path, expected in (((), b'root'), ((room,), b'child')):
                result = (await snapshot.get_chunks_async((key,), world=path))[key]
                self.assertEqual(bytes(await result.chunk.read_all_async()), expected)
        with self.assertRaises(SnapshotChainError):
            await module.kernel_open_snapshot_read_async(root, (tail,))
        child_gap = _frame(FRAME_P, 2, 1, fr.child_frame(room, FRAME_P, 3, 2, EMPTY_MAGIC))
        with self.assertRaises(SnapshotChainError):
            await module.kernel_open_snapshot_read_async(root, (child_gap,))
        restarted_child = _frame(FRAME_I, 4, None, _deferred(5), _feed((builders.CHUNK_ID, 5, 1)))
        restart = _frame(FRAME_P, 3, 2, fr.child_frame(room, FRAME_I, 4, None, restarted_child))
        async with await module.kernel_open_snapshot_read_async(root, (child_gap, restart), bodies=bodies) as snapshot:
            result = (await snapshot.get_chunks_async((builders.CHUNK_ID,), world=(room,)))[builders.CHUNK_ID]
            self.assertEqual(bytes(await result.chunk.read_all_async()), b'child')
        removed = _frame(FRAME_P, 2, 1, fr.activity_removed(room, 'room', None))
        async with await module.kernel_open_snapshot_read_async(root, (removed,), bodies=bodies) as snapshot:
            result = (await snapshot.get_chunks_async((builders.CHUNK_ID,)))[builders.CHUNK_ID]
            self.assertEqual(result.worlds, ((),))

    async def test_embedded_body_is_available_to_later_references_without_live_chunk(self):
        kernel = self.make_snapshot_kernel()
        embedded = Record(fr.LABEL_BODY, (2, 9, TOKEN, fr.BODY_PAYLOAD_BYTES, b'kept'))
        initial = _frame(FRAME_I, 1, None, embedded, builders._root(None, ()))
        added = fr.message_added(builders.ROOT_ID, fr.feed_messages(fr.activity_feed(_feed((builders.CHUNK_ID, 4, 1))))[0])
        tail = _frame(FRAME_P, 2, 1, _deferred(4), added)
        async with await self.module(kernel).kernel_open_snapshot_read_async(initial, (tail,)) as snapshot:
            result = (await snapshot.get_chunks_async((builders.CHUNK_ID,)))[builders.CHUNK_ID]
            self.assertEqual(result.status, 'found', result)
            self.assertEqual(bytes(await result.chunk.read_all_async()), b'kept')

    async def test_range_source_is_lazy_and_checks_recorded_hashes(self):
        kernel = self.make_snapshot_kernel()
        module = self.module(kernel)
        data = bytes(range(256)) * 4096
        window = 4096
        frame = _frame(FRAME_I, 1, None, _deferred(len(data), crc_table(data, window), window),
                       _feed((builders.CHUNK_ID, len(data), 1)))
        calls = []
        corrupt = False

        async def read_body(world_path, token, offset, size):
            self.assertEqual((world_path, token), ((), TOKEN))
            calls.append((offset, size))
            piece = data[offset:offset + size]
            if corrupt and offset:
                return bytes([piece[0] ^ 1]) + piece[1:]
            return piece

        async with await module.kernel_open_snapshot_read_async(frame, read_body=read_body) as snapshot:
            self.assertEqual(calls, [])
            result = (await snapshot.get_chunks_async((builders.CHUNK_ID,)))[builders.CHUNK_ID]
            self.assertEqual(result.status, 'found', result)
            self.assertLess(sum(size for _, size in calls), len(data))
            offset = 600_123
            self.assertEqual(bytes(await result.chunk.read_async(offset, 31)), data[offset:offset + 31])
            self.assertTrue(any(start <= offset < start + size for start, size in calls))
            corrupt = True
            with self.assertRaises(BlockReadError):
                await result.chunk.read_async(800_321, 150)

    async def test_live_chunk_with_same_id_is_not_a_body_source(self):
        kernel = self.make_snapshot_kernel()
        _, root = self.room(kernel)
        with as_module('tester'):
            binary = kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'body')
            kernel.activities.kernel_add_message_atomic(root, Message((binary,)))
        frame = self.snapshot_i(kernel, notifications=False, bodies=BODIES_SKIP)
        try:
            async with await self.module(kernel).kernel_open_snapshot_read_async(frame) as snapshot:
                result = (await snapshot.get_chunks_async((binary.id,)))[binary.id]
                self.assertEqual(result.status, 'unavailable')
                self.assertEqual(result.worlds, ((),))
                self.assertEqual(bytes(await binary.read_all_async()), b'body')
        finally:
            frame.release()

    async def test_shared_text_can_diverge_and_removing_one_copy_keeps_the_other(self):
        kernel = self.make_snapshot_kernel()
        _, left = self.room(kernel)
        _, right = self.room(kernel)
        text = TextChunk('исходный текст')
        activities = kernel.activities
        with as_module('tester'):
            edited_message = activities.kernel_add_message_atomic(left, Message((text,)))
            activities.kernel_add_message_atomic(right, Message((text,)))
        context = self.context(kernel, notifications=False)
        initial = context.capture_frame()
        with as_module('tester'):
            activities.kernel_append_chunk_atomic(left, edited_message, TextChunk(' дописан'), concatenate=True)
        edited = context.try_capture_p_frame()
        with as_module('tester'):
            new = activities.kernel_get_message_atomic(left, edited_message).chunks_non_atomic()[0]
            self.assertNotEqual(text.id, new.id)
            activities.kernel_remove_message_atomic(left, edited_message)
        removed = context.try_capture_p_frame()
        self.release(kernel, context)
        module = self.module(kernel)
        async with await module.kernel_open_snapshot_read_async(initial, (edited,)) as snapshot:
            versions = await snapshot.get_chunks_async((text.id, new.id))
            self.assertEqual(versions[text.id].chunk.text, text.text)
            self.assertEqual(versions[new.id].chunk.text, text.text + ' дописан')
        async with await module.kernel_open_snapshot_read_async(initial, (edited, removed)) as snapshot:
            self.assertEqual((await snapshot.get_chunks_async((text.id,)))[text.id].chunk.text, 'исходный текст')

    async def test_historical_same_id_with_conflicting_bodies_is_diagnosed(self):
        from kernel.snapshots import SnapshotReferenceError
        kernel = self.make_snapshot_kernel()
        ident = builders.CHUNK_ID
        texts = tuple(Record(fr.LABEL_TEXT_CHUNK, (1, ident, None, 'txt', text, fr.meta_record(())))
                      for text in ('left', 'rite'))
        message = Record(fr.LABEL_MESSAGE, (1, builders.MESSAGE_ID, 'none', None, builders.WHEN, 0,
                                            fr.meta_record(()), texts))
        old = _frame(FRAME_I, 1, None, builders._root(None, (message,)))
        bodies = tuple(Record(fr.LABEL_BODY, (2, n, str(n), fr.BODY_PAYLOAD_BYTES, data))
                       for n, data in enumerate((b'left', b'rite'), 1))
        binary = _frame(FRAME_I, 1, None, *bodies, _feed((ident, 4, 1), (ident, 4, 2)))
        for frame in (old, binary):
            async with await self.module(kernel).kernel_open_snapshot_read_async(frame) as snapshot:
                self.assertEqual((await snapshot.get_chunks_async((ident,)))[ident].status, 'ambiguous')
            with self.assertRaises(SnapshotReferenceError):
                await self.materialize(kernel, frame)

    async def test_file_is_opened_only_on_demand_and_ranges_are_verified_after_close(self):
        kernel = self.make_snapshot_kernel(block_header_size=64, block_hash_check=True, block_corrupted_reaction='warn')
        payload = bytes(range(256)) * 16
        path = os.path.join(self.tmp_dir(), 'body')
        world.write_bytes(path, payload)
        hashes = crc_table(payload, 256)
        text = Record(fr.LABEL_BODY, (2, 2, 'no-file', fr.BODY_PAYLOAD_DEFERRED,
                                     tuple(fr.deferred_payload('no-file', 2, 'in_memory', None, None, None, None,
                                                               'cold', 'policy'))))
        frame = _frame(FRAME_I, 1, None, _deferred(len(payload), hashes, 256), text,
                       _feed((builders.CHUNK_ID, len(payload), 1), (builders.CHUNK_ID_2, 2, 2)))
        ranges = []
        self.on_act(kernel, 'block.read.begin', lambda p: ranges.append(p.arguments) or None,
                    phase='before', sync='async')
        async with await self.module(kernel).kernel_open_snapshot_read_async(
                frame, bodies={TOKEN: path, 'no-file': path + '-missing'}) as snapshot:
            self.assertEqual(ranges, [])
            wanted = builders.CHUNK_ID
            results = await snapshot.get_chunks_async((wanted, builders.CHUNK_ID_2))
            self.assertEqual(results[wanted].status, 'found', results)
            self.assertEqual(results[builders.CHUNK_ID_2].status, 'unavailable')
            self.assertEqual(ranges, [(path, 0, 256, 256)])
            chunk = results[wanted].chunk
        self.assertEqual(bytes(await chunk.read_async(511, 3)), payload[511:514])
        self.assertEqual(ranges[-1], (path, 256, 512, 256))
        original = world.stat(path)
        with world.open_file(path, 'r+b') as file:
            file.seek(700)
            file.write(b'!')
        world.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns))
        with self.assertRaises(BlockReadError):
            await chunk.read_async(700, 1)
        with self.assertRaises(BlockCorruptedError):
            chunk.try_read(0, 1)
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().held, 0)

    async def test_file_without_required_hashes_and_changed_file(self):
        kernel = self.make_snapshot_kernel(block_hash_check=True, block_hash_max_size=128)
        path = os.path.join(self.tmp_dir(), 'body')
        key = builders.CHUNK_ID
        world.write_bytes(path, b'data')
        small = _frame(FRAME_I, 1, None, _deferred(4), _feed((key, 4, 1)))
        module = self.module(kernel)
        async with await module.kernel_open_snapshot_read_async(small, bodies={TOKEN: path}) as snapshot:
            result = (await snapshot.get_chunks_async((key,)))[key]
            self.assertEqual(result.status, 'unavailable')
            self.assertIn('хешей', result.reason)
        world.write_bytes(path, b'x' * 512)
        large = _frame(FRAME_I, 1, None, _deferred(512), _feed((key, 512, 1)))
        async with await module.kernel_open_snapshot_read_async(large, bodies={TOKEN: path}) as snapshot:
            chunk = (await snapshot.get_chunks_async((key,)))[key].chunk
            world.write_bytes(path, b'x')
            with self.assertRaises(BlockFingerprintError):
                await chunk.read_async(0, 1)
            self.assertEqual((await snapshot.get_chunks_async((key,)))[key].status, 'unavailable')

    async def test_close_cancels_a_selection_and_finishes_the_file_act(self):
        kernel = self.make_snapshot_kernel()
        path = os.path.join(self.tmp_dir(), 'body')
        world.write_bytes(path, b'body')
        key = builders.CHUNK_ID
        frame = _frame(FRAME_I, 1, None, _deferred(4), _feed((key, 4, 1)))
        entered = asyncio.Event()
        finished = []
        self.on_act(kernel, 'block.read.next', lambda _p: entered.set(), phase='before')
        self.on_act(kernel, 'block.read.finish', lambda p: finished.append(p.act) or None)
        snapshot = await self.module(kernel).kernel_open_snapshot_read_async(frame, bodies={TOKEN: path})
        task = asyncio.create_task(snapshot.get_chunks_async((key,)))
        async with asyncio.timeout(DEADLINE):
            await entered.wait()
            await snapshot.close_async()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(finished, ['block.read.finish'])
        with self.assertRaises(SnapshotError):
            await snapshot.get_chunks_async((key,))
