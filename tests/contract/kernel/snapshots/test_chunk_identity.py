# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Один мир и реальные ID при всех разбиениях короткой истории."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.serialization import kernel_serialize_non_atomic
from kernel.snapshots import LOAD_ADD, LoadParams, MergeRules, SnapshotReferenceError, records as fr
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase, as_module, globals_view, world_view


class ChunkIdentityTest(SnapshotsAsyncContractCase):
    async def test_shared_extension_at_every_boundary(self):
        """Новое сообщение сворачивается к моменту рождения. Оно может опередить источник своего чанка."""
        kernel = self.make_snapshot_kernel()
        _, root = self.room(kernel)
        ops = kernel.activities

        def last(mid):
            return ops.kernel_get_message_atomic(root, mid).chunks_non_atomic()[-1]

        # Одни и те же границы у четырёх независимых историй. Даже при равном тексте ID разные.
        first, other, shared = {}, {}, {}
        with as_module('tester'):
            for addition in ('B', ''):
                for early in (True, False):
                    source = TextChunk('A')
                    source.meta.set(AREA_GLOBAL, 'marker', 1)
                    first[addition, early] = ops.kernel_add_message_atomic(root, Message((source,)))
        readers = [self.context(kernel, notifications=False) for _ in range(8)]
        chains = [[reader.capture_frame()] for reader in readers]

        async def boundary(bit):
            for mask, reader in enumerate(readers):
                if not bit or mask & bit:
                    frame = await reader.capture_frame_async() if mask % 2 else reader.capture_frame()
                    chains[mask].append(frame)

        try:
            with as_module('tester'):
                for bit, create_early in ((1, True), (2, False)):
                    for (addition, early), mid in first.items():
                        if early == create_early:
                            other[addition, early] = ops.kernel_add_message_atomic(root, Message((TextChunk('other'),)))
                        else:
                            ops.kernel_append_chunk_atomic(root, mid, TextChunk(addition), concatenate=True)
                            shared[addition, early] = last(mid)
                    await boundary(bit)
                for key, mid in first.items():
                    ops.kernel_append_chunk_atomic(root, other[key], shared[key])
                    self.assertIs(last(other[key]), last(mid))
                await boundary(4)
                for chunk in shared.values():
                    chunk.meta.set(AREA_GLOBAL, 'marker', 4)
                await boundary(0)
            chains.append([self.snapshot_i(kernel, notifications=False)])
            for mask, (base, *tail) in enumerate(chains):
                await self.load_world(kernel, base, tail)
                for key, mid in first.items():
                    addition, early = key
                    with self.subTest(mask=mask, addition=addition, early=early), as_module('tester'):
                        x, y = last(mid), last(other[key])
                        self.assertEqual((x.id, y.id), (shared[key].id, shared[key].id))
                        self.assertEqual((x.text, y.text), ('A' + addition,) * 2)
                        self.assertIs(x, y)
                        self.assertIs(x.meta, y.meta)
                        self.assertEqual(x.meta.get(AREA_GLOBAL, 'marker'), 4)
                        y.meta.set(AREA_GLOBAL, 'marker', 8)
                        self.assertEqual(x.meta.get(AREA_GLOBAL, 'marker'), 8)
                        x.meta.set(AREA_GLOBAL, 'marker', 9)
                        self.assertEqual(y.meta.get(AREA_GLOBAL, 'marker'), 9)
        finally:
            for reader in readers:
                self.release(kernel, reader)
            for chain in chains:
                for frame in chain:
                    frame.release()

    async def test_repeated_extension_id_is_checked_before_loading(self):
        """Один и тот же результат описан двумя дописываниями или дописыванием и полной записью."""
        kernel = self.make_snapshot_kernel()
        _, root = self.room(kernel)
        ops = kernel.activities
        with as_module('tester'):
            source = TextChunk('A')
            first = ops.kernel_add_message_atomic(root, Message((source,)))
            second = ops.kernel_add_message_atomic(root, Message((TextChunk('AB'),)))
            other_hint = ops.kernel_add_message_atomic(root, Message((TextChunk('AB', type_hint='html'),)))
            other_extension = ops.kernel_add_message_atomic(root, Message((TextChunk('AB', extension='md'),)))
        reader = self.context(kernel, notifications=False)
        base = reader.capture_frame()
        with as_module('tester'):
            ops.kernel_append_chunk_atomic(root, first, TextChunk('BC'), concatenate=True)
            result = ops.kernel_get_message_atomic(root, first).chunks_non_atomic()[0]
            ops.kernel_add_message_atomic(root, Message((result,)))
        frame = reader.capture_frame()
        self.release(kernel, reader)
        try:
            def tail(*entries):
                return (kernel_serialize_non_atomic((frame.records[0], *entries)),)

            full, = self.records(frame, fr.LABEL_MESSAGE_ADDED)

            def extend(mid, text, identifier=result.id, after=()):
                return fr.message_text_extended(root.value, mid.value, 0, identifier.value, text, None, after)

            good = extend(first, 'BC')
            bad = extend(first, 'XX')
            conflicts = {
                'full first': (full, bad),
                'full last': (bad, full),
                'different text': (good, extend(second, 'X')),
                'different hint': (good, extend(other_hint, 'C')),
                'different extension': (good, extend(other_extension, 'C')),
                'reused source ID': (extend(first, 'BC', source.id),),
                'reused result ID': (good, extend(first, 'D')),
            }
            for reason, entries in conflicts.items():
                with self.subTest(reason=reason):
                    with self.assertRaises(SnapshotReferenceError):
                        await self.materialize(kernel, base, tail(*entries))
                    self.assertIs(ops.kernel_get_message_atomic(root, first).chunks_non_atomic()[0], result)

            # В этой записи полное описание результата находится в её же хвосте.
            after = fr.message_chunks(fr.message_of(full))
            await self.load_world(kernel, base, tail(extend(first, 'BC', after=after)))
            x, y = ops.kernel_get_message_atomic(root, first).chunks_non_atomic()
            self.assertIs(x, y)

            await self.load_world(kernel, base, tail(good, extend(second, 'C')))
            x, = ops.kernel_get_message_atomic(root, first).chunks_non_atomic()
            y, = ops.kernel_get_message_atomic(root, second).chunks_non_atomic()
            self.assertEqual((x.id, x.text), (result.id, 'ABC'))
            self.assertIs(x, y)
            self.assertIs(x.meta, y.meta)
        finally:
            base.release()
            frame.release()

    async def test_dependencies_in_every_partition(self):
        await self._partitions(1)

    async def test_divergence_in_every_partition(self):
        await self._partitions(9)

    async def _partitions(self, final):
        kernel = self.make_snapshot_kernel()
        _, root = self.room(kernel)
        ops = kernel.activities
        first = TextChunk('A', id_tail='Рассказ')
        with as_module('tester'):
            first.meta.set(AREA_GLOBAL, 'marker', 1)
            mid = ops.kernel_add_message_atomic(root, Message((first,)))

        def at(message):
            return ops.kernel_get_message_atomic(root, message).chunks_non_atomic()[0]

        def extend(text):
            ops.kernel_append_chunk_atomic(root, mid, TextChunk(text), concatenate=True)
            return at(mid)

        readers = [self.context(kernel, notifications=False) for _ in range(16)]
        chains = [[reader.capture_frame()] for reader in readers]

        async def boundary(bit):
            for mask, reader in enumerate(readers):
                if not bit or mask & bit:
                    frame = await reader.capture_frame_async() if mask % 2 else reader.capture_frame()
                    chains[mask].append(frame)

        with as_module('tester'):
            middle = extend('B')
            await boundary(1)
            second = ops.kernel_add_message_atomic(root, Message((middle,)))
            await boundary(2)
            middle.meta.set(AREA_GLOBAL, 'marker', 4)
            await boundary(4)
            last = extend('C')
            await boundary(8)
            middle.meta.set(AREA_GLOBAL, 'marker', final)
            await boundary(0)
        self.assertEqual(len({first.id, middle.id, last.id}), 3)
        for reader in readers:
            self.release(kernel, reader)
        expected = self.snapshot_i(kernel, notifications=False)
        for mask, (base, *tail) in enumerate(chains + [[expected]]):
            with self.subTest(mask=mask, ids=(first.id, middle.id, last.id)):
                await self.load_world(kernel, base, tail)
                with as_module('tester'):
                    for message, version, text, marker in ((mid, last, 'ABC', 4), (second, middle, 'AB', final)):
                        chunk = at(message)
                        self.assertEqual((chunk.id, chunk.text, chunk.meta.get(AREA_GLOBAL, 'marker')),
                                         (version.id, text, marker))
                actual = self.snapshot_i(kernel, notifications=False)
                self.assertEqual(world_view(actual), world_view(expected))
                actual.release()
            for frame in (base, *tail):
                frame.release()

    async def test_late_reference_to_shared_text_and_binary(self):
        kernel = self.make_snapshot_kernel()
        _, left = self.room(kernel)
        _, right = self.room(kernel)
        ops = kernel.activities
        with as_module('tester'):
            chunks = (TextChunk('общий'), ops.kernel_create_binary_chunk_from_bytes_atomic(b'abc'))
            first = ops.kernel_add_message_atomic(left, Message(chunks))
        reader = self.context(kernel, notifications=False)
        base = reader.capture_frame()
        with as_module('tester'):
            for chunk in chunks:
                chunk.meta.set(AREA_GLOBAL, 'marker', 1)
        p = reader.capture_frame()
        with as_module('tester'):
            second = ops.kernel_add_message_atomic(right, Message(chunks))
        q = reader.capture_frame()
        self.release(kernel, reader)
        add = LoadParams(mode=LOAD_ADD, merge=MergeRules(added='add', removed='keep', changed='new'))
        for params in (None, add, add):
            await self.load_world(kernel, base, (p, q), params=params)
            with as_module('tester'):
                current = ops.kernel_get_message_atomic(left, first).chunks_non_atomic()
                others = ops.kernel_get_message_atomic(right, second).chunks_non_atomic()
                for old, x, y in zip(chunks, current, others, strict=True):
                    self.assertIs(x, y)
                    self.assertIs(x.meta, y.meta)
                    self.assertEqual(old.id == x.id, params is None)
                    self.assertEqual(x.meta.get(AREA_GLOBAL, 'marker'), 1)
                    x.meta.set(AREA_GLOBAL, 'marker', 4)
                    self.assertEqual(y.meta.get(AREA_GLOBAL, 'marker'), 4)
                chunks = current
        for frame in (base, p, q):
            frame.release()

    async def test_real_copy_after_before_event_and_strict_scalar_types(self):
        kernel = self.make_snapshot_kernel()
        _, root = self.room(kernel)
        ops = kernel.activities
        x = TextChunk('A')
        with as_module('tester'):
            x.meta.set(AREA_GLOBAL, 'marker', 1)
            x.meta.set(AREA_GLOBAL, 'nested', {'key': [1]})
            mid = ops.kernel_add_message_atomic(root, Message((x,)))
        ctx = self.context(kernel, notifications=False)
        initial = ctx.capture_frame()

        def before(_payload):
            x.meta.set(AREA_GLOBAL, 'marker', 4)
        self.subscribe(kernel, 'before_kernel_append_chunk_atomic', before)
        with as_module('tester'):
            x.meta.set(AREA_GLOBAL, 'nested', {'key': [2]})
            x.meta.set(AREA_GLOBAL, 'nested', {'key': [True]})
            ops.kernel_append_chunk_atomic(root, mid, TextChunk(''), concatenate=True)
            z = ops.kernel_get_message_atomic(root, mid).chunks_non_atomic()[0]
            self.assertNotEqual(x.id, z.id)
            self.assertEqual(z.meta.get(AREA_GLOBAL, 'marker'), 4)
        tail = ctx.capture_frame()
        self.release(kernel, ctx)
        await self.load_world(kernel, initial, (tail,))
        restored = ops.kernel_get_message_atomic(root, mid).chunks_non_atomic()[0]
        self.assertEqual((restored.text, restored.id, restored.meta.get(AREA_GLOBAL, 'marker')), ('A', z.id, 4))
        self.assertIs(restored.meta.get(AREA_GLOBAL, 'nested')['key'][0], True)
        initial.release()
        tail.release()

    async def test_selected_room_retains_shared_changes_only(self):
        kernel = self.make_snapshot_kernel()
        room, left = self.room(kernel)
        _, right = self.room(kernel)
        ops = kernel.activities
        both, hidden = TextChunk('x'), TextChunk('y')
        with as_module('tester'):
            ops.kernel_add_message_atomic(left, Message((both,)))
            ops.kernel_add_message_atomic(right, Message((hidden, both)))
        ctx = self.context(kernel, rooms=(room,), notifications=False)
        ctx.capture_frame().release()
        with as_module('tester'):
            both.meta.set(AREA_GLOBAL, 'sharedMarker', 'visibleValue')
            hidden.meta.set(AREA_GLOBAL, 'privateMarker', 'hiddenValue')
        tail = ctx.capture_frame()
        self.release(kernel, ctx)
        self.assertIn(both.id.value.encode(), tail.bytes)
        self.assertIn(b'visibleValue', tail.bytes)
        for data in (hidden.id.value.encode(), b'privatemarker', b'hiddenValue'):
            self.assertNotIn(data, tail.bytes)
        tail.release()

    async def test_shared_owner_change_with_equal_value_and_extra_chunk(self):
        from kernel.entities.meta import AREA_SEMILOCAL, MERGE_OVERWRITE
        kernel = self.make_snapshot_kernel()
        _, root = self.room(kernel)
        ops = kernel.activities
        x, other = TextChunk('x'), TextChunk('other')
        with as_module('a'):
            x.meta.set(AREA_SEMILOCAL, 'marker', 1)
            mid = ops.kernel_add_message_atomic(root, Message((x,)))
        with as_module('b'):
            other.meta.set(AREA_SEMILOCAL, 'marker', 1)
        ctx = self.context(kernel, notifications=False)
        initial = ctx.capture_frame()
        x.meta._copy_from(other.meta, clear=False, on_owner_conflict=MERGE_OVERWRITE)
        with as_module('b'):
            ops.kernel_append_chunk_atomic(root, mid, TextChunk('y'), concatenate=True)
            ops.kernel_append_chunk_atomic(root, mid, TextChunk('signature', type_hint='signature'), concatenate=True)
        end = self.snapshot_i(kernel, notifications=False)
        tail = ctx.capture_frame()
        self.release(kernel, ctx)
        await self.load_world(kernel, initial, (tail,))
        first, signature = ops.kernel_get_message_atomic(root, mid).chunks_non_atomic()
        self.assertEqual(first.meta.keys()[0].owner, 'b')
        self.assertEqual(signature.text, 'signature')
        actual = self.snapshot_i(kernel, notifications=False)
        self.assertEqual(world_view(actual), world_view(end))
        for frame in (initial, end, tail, actual):
            frame.release()

    async def test_saved_pointer_after_last_occurrence_was_removed(self):
        kernel = self.make_snapshot_kernel()
        _, root = self.room(kernel)
        ops = kernel.activities
        x = TextChunk('вернусь')
        with as_module('tester'):
            x.meta.set(AREA_GLOBAL, 'marker', 1)
            mid = ops.kernel_add_message_atomic(root, Message((x,)))
        ctx = self.context(kernel, notifications=False)
        base = ctx.capture_frame()
        with as_module('tester'):
            ops.kernel_remove_message_atomic(root, mid)
            self.assertIsNone(ops.kernel_resolve_chunk_atomic(root, x.attachment_reference).chunk)
        gap = ctx.capture_frame()
        with as_module('tester'):
            x.meta.set(AREA_GLOBAL, 'marker', 4)
            mid = ops.kernel_add_message_atomic(root, Message((x,)))
        back = ctx.capture_frame()
        with as_module('tester'):
            ops.kernel_remove_message_atomic(root, mid)
            x.meta.delete(AREA_GLOBAL, 'marker')
            fresh = ops.kernel_add_message_atomic(root, Message((x,)))
        cleared = ctx.capture_frame()
        self.release(kernel, ctx)
        try:
            await self.load_world(kernel, base, (gap, back))
            with as_module('tester'):
                current = ops.kernel_get_message_atomic(root, mid).chunks_non_atomic()[0]
                self.assertEqual((current.id, current.meta.get(AREA_GLOBAL, 'marker')), (x.id, 4))
            await self.load_world(kernel, base, (gap, back, cleared))
            with as_module('tester'):
                current = ops.kernel_get_message_atomic(root, fresh).chunks_non_atomic()[0]
                self.assertEqual(current.id, x.id)
                self.assertFalse(current.meta.pairs())
        finally:
            for frame in (base, gap, back, cleared):
                frame.release()

    async def test_transient_middle_at_each_boundary(self):
        kernel = self.make_snapshot_kernel()
        _, root = self.room(kernel)
        ops = kernel.activities
        x = TextChunk('A')
        with as_module('tester'):
            x.meta.set(AREA_GLOBAL, 'marker', 1)
            x.meta.set(AREA_GLOBAL, 'deleted', 11)
            mid = ops.kernel_add_message_atomic(root, Message((x,)))
            kernel.globals.kernel_global_set_atomic('snap_track', 1)
        contexts = [self.context(kernel, notifications=False) for _ in range(4)]
        chains = [[reader.capture_frame()] for reader in contexts]

        async def boundary(bit):
            for mask, reader in enumerate(contexts):
                if not bit or mask & bit:
                    chains[mask].append(await reader.capture_frame_async() if mask % 2 else reader.capture_frame())

        def current():
            return ops.kernel_get_message_atomic(root, mid).chunks_non_atomic()[0]

        with as_module('tester'):
            ops.kernel_append_chunk_atomic(root, mid, TextChunk('B'), concatenate=True)
            middle = current()
            await boundary(1)
            middle.meta.set(AREA_GLOBAL, 'marker', 4)
            middle.meta.delete(AREA_GLOBAL, 'deleted')
            middle.meta.set(AREA_GLOBAL, 'born', 5)
            ops.kernel_get_activity_meta_atomic(root).set(AREA_GLOBAL, 'active', 2)
            kernel.globals.kernel_global_set_atomic('snap_track', 2)
            temporary = ops.kernel_add_message_atomic(root, Message((TextChunk('soon gone'),)))
            await boundary(2)
            ops.kernel_append_chunk_atomic(root, mid, TextChunk('C'), concatenate=True)
            last = current()
            last.meta.delete(AREA_GLOBAL, 'born')
            ops.kernel_remove_message_atomic(root, temporary)
            ops.kernel_get_activity_meta_atomic(root).delete(AREA_GLOBAL, 'active')
            kernel.globals.kernel_global_set_atomic('snap_track', True)
            self.assertIsNone(ops.kernel_resolve_chunk_atomic(root, middle.attachment_reference).chunk)
            await boundary(0)
        for reader in contexts:
            self.release(kernel, reader)
        expected = self.snapshot_i(kernel, notifications=False)
        for mask, (base, *tail) in enumerate(chains):
            with self.subTest(mask=mask):
                await self.load_world(kernel, base, tail)
                actual = self.snapshot_i(kernel, notifications=False)
                with as_module('tester'):
                    c = current()
                    self.assertEqual((c.id, c.text, c.meta.get(AREA_GLOBAL, 'marker')), (last.id, 'ABC', 4))
                    self.assertEqual({key.name for key, _ in c.meta.pairs()}, {'marker'})
                self.assertEqual(world_view(actual), world_view(expected))
                self.assertIs(globals_view(actual)['snap_track'], True)
                actual.release()
            for frame in (base, *tail):
                frame.release()
        expected.release()

    async def test_all_four_merge_doors_leave_the_other_occurrence_intact(self):
        kernel = self.make_snapshot_kernel()
        _, root = self.room(kernel)
        ops = kernel.activities
        cases = []
        with as_module('tester'):
            for explicit in (False, True):
                for guarded in (False, True):
                    for reverse in (False, True):
                        x = TextChunk('A', id_tail='План')
                        x.meta.set(AREA_GLOBAL, 'marker', 1)
                        messages = (Message((x, TextChunk('B')) if explicit else (x,)), Message((x,)))
                        for message in messages[::-1] if reverse else messages:
                            ops.kernel_add_message_atomic(root, message)
                        cases.append((explicit, guarded, x, *messages))

        def update(payload):
            payload.message.chunks_non_atomic()[0].meta.set(AREA_GLOBAL, 'marker', 4)

        for prefix in ('', 'cas_'):
            for method in ('append_chunk', 'concatenate_text_chunks'):
                self.subscribe(kernel, f'before_kernel_{prefix}{method}_atomic', update)
        context = self.context(kernel, notifications=False)
        base = context.capture_frame()
        versions = []
        with as_module('tester'):
            for explicit, guarded, source, edited, other in cases:
                gen = edited.generation_atomic()
                if explicit and guarded:
                    self.assertTrue(ops.kernel_cas_concatenate_text_chunks_atomic(gen, root, edited.id).applied)
                elif explicit:
                    self.assertEqual(ops.kernel_concatenate_text_chunks_atomic(root, edited.id), 1)
                elif guarded:
                    self.assertTrue(ops.kernel_cas_append_chunk_atomic(
                        gen, root, edited.id, TextChunk('B'), concatenate=True).applied)
                else:
                    ops.kernel_append_chunk_atomic(root, edited.id, TextChunk('B'), concatenate=True)
                result, = edited.chunks_non_atomic()
                self.assertIs(other.chunks_non_atomic()[0], source)
                self.assertNotEqual(source.id, result.id)
                self.assertIsNot(source.meta, result.meta)
                self.assertEqual(result.visible_name, source.visible_name)
                for message, item, text in ((other, source, 'A'), (edited, result, 'AB')):
                    self.assertEqual(item.text, text)
                    self.assertEqual(item.meta.get(AREA_GLOBAL, 'marker'), 4)
                    self.assertIs(ops.kernel_resolve_chunk_atomic(root, item.attachment_reference).chunk, item)
                    versions.append((message.id, item.id, text))
        tail = context.capture_frame()
        self.release(kernel, context)
        expected = self.snapshot_i(kernel, notifications=False)
        await self.load_world(kernel, base, (tail,))
        with as_module('tester'):
            for mid, cid, text in versions:
                item, = ops.kernel_get_message_atomic(root, mid).chunks_non_atomic()
                self.assertEqual((item.id, item.text, item.meta.get(AREA_GLOBAL, 'marker')), (cid, text, 4))
        actual = self.snapshot_i(kernel, notifications=False)
        self.assertEqual(world_view(actual), world_view(expected))
        for frame in (base, tail, expected, actual):
            frame.release()
