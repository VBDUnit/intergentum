# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 1.15б п.14: `SnapshotWriter`/`SnapshotReader` — кадр без тел — один файл; с телами — файл кадра и файлы
тел в каталоге по знакам тел; второй кадр с тем же телом файл не переписывает; тела пишутся раньше кадра; холодное
тело записано через чанк окнами, своп-файл актами `fs.*` не читался; прочитанное — те же записи и тела по знакам."""
import os

from kernel.acts import ACT_RUN_BEFORE, ASYNC_ACT_RUN_BEFORE
from kernel.entities.message import Message
from kernel.serialization.format import EMPTY_MAGIC
from kernel.snapshots import BODIES_SKIP, FRAME_I, FRAME_P, SnapshotFrameI, SnapshotFrameP
from tests.contract.kernel.block_manager._support import payload
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase, as_module, frame_records
from tests.contract.kernel.structural_serialization._support import _StructuralMixin

BODY = payload(2500, seed=9)


class StorageTest(_StructuralMixin, SnapshotsAsyncContractCase):
    def _dirs(self):
        base = self._tmp_dir()
        bodies = os.path.join(base, 'bodies')
        return base, bodies

    def _post(self, kernel, activity_id, *chunks):
        with as_module('tester'):
            return kernel.activities.kernel_add_message_atomic(activity_id, Message(tuple(chunks)))

    async def _write(self, kernel, frame, path, bodies):
        with as_module('tester'):
            return await kernel.snapshots.kernel_write_snapshot_async(frame, path, bodies)

    async def _read(self, kernel, path, bodies):
        with as_module('tester'):
            return await kernel.snapshots.kernel_read_snapshot_async(path, bodies)

    async def test_frame_without_bodies_is_one_file_and_reads_back(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        self.add(kernel, root_id, 'текст')
        base, bodies = self._dirs()
        context = self.context(kernel)
        frame = context.capture_frame()
        path = os.path.join(base, 'world.frame')
        await self._write(kernel, frame, path, bodies)
        self.assertEqual(sorted(os.listdir(base)), ['world.frame'], 'тел нет — каталог тел не создаётся')
        with open(path, 'rb') as f:
            self.assertEqual(f.read(), frame.bytes)
        read, found = await self._read(kernel, path, bodies)
        self.assertIsInstance(read, SnapshotFrameI)
        self.assertEqual((read.kind, read.number, read.base), (FRAME_I, 1, None))
        self.assertEqual(read.header.kernel_hash, kernel.kernel_hash)
        self.assertEqual(found, {})
        self.assertEqual(len([r for r in read.records if r.label == frame_records.LABEL_ACTIVITY]), 2)
        empty = context.capture_frame()
        empty_path = os.path.join(base, 'empty.frame')
        await self._write(kernel, empty, empty_path, bodies)
        read, _ = await self._read(kernel, empty_path, bodies)
        self.assertIsInstance(read, SnapshotFrameP)
        self.assertEqual((read.kind, read.bytes, read.records), (FRAME_P, EMPTY_MAGIC, ()))

    async def test_bodies_are_files_by_token_written_once_and_before_the_frame(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        chunk = self.hot_chunk(kernel, BODY, extension='bin')
        self._post(kernel, root_id, chunk)
        base, bodies = self._dirs()
        context = self.context(kernel, bodies=BODIES_SKIP)
        frame = context.capture_frame()
        token = frame.bodies[0].token
        order = []
        with as_module('spy'):
            kernel.events.kernel_subscribe_atomic(ASYNC_ACT_RUN_BEFORE,
                                                  lambda p: order.append((p.act, p.arguments[0])) if p.act.startswith('fs.') else None,
                                                  'sync')
            kernel.events.kernel_subscribe_atomic(ACT_RUN_BEFORE,
                                                  lambda p: order.append((p.act, p.arguments[0])) if p.act.startswith('fs.') else None,
                                                  'sync')
        path = os.path.join(base, 'a.frame')
        await self._write(kernel, frame, path, bodies)
        body_file = os.path.join(bodies, f'{token}.body')
        self.assertTrue(os.path.isfile(body_file))
        with open(body_file, 'rb') as f:
            self.assertEqual(f.read(), BODY)
        writes = [args for act, args in order if 'write' in act]
        self.assertTrue(writes and writes[-1] == path, 'кадр пишется последним')
        self.assertTrue(any(args == body_file for args in writes[:-1]), 'тело — раньше кадра')
        frame.release()
        stamp = os.stat(body_file).st_mtime_ns
        self._post(kernel, root_id, chunk)
        second = context.try_capture_p_frame()
        self.assertEqual(second.bodies[0].token, token)
        await self._write(kernel, second, os.path.join(base, 'b.frame'), bodies)
        self.assertEqual(os.stat(body_file).st_mtime_ns, stamp, 'тело уже в каталоге — не переписывается')
        second.release()
        read, found = await self._read(kernel, path, bodies)
        self.assertEqual(found, {token: body_file})
        self.assertEqual([r.label for r in read.records if r.label == frame_records.LABEL_ACTIVITY].count(frame_records.LABEL_ACTIVITY), 2)

    async def test_cold_body_is_written_through_the_chunk_not_from_the_swap_file(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        cold = await self.cold_chunk(kernel, seed=4, size=3000, extension='bin')
        expected = bytes(await cold.read_all_async())
        swap_path = cold.body_location_atomic().path
        self._post(kernel, root_id, cold)
        base, bodies = self._dirs()
        context = self.context(kernel, bodies=BODIES_SKIP)
        frame = context.capture_frame()
        reads = []
        with as_module('spy'):
            for event in (ACT_RUN_BEFORE, ASYNC_ACT_RUN_BEFORE):
                kernel.events.kernel_subscribe_atomic(
                    event, lambda p: reads.append(p.act) if p.act.startswith('fs.') and p.arguments
                    and p.arguments[0] == swap_path else None, 'sync')
        await self._write(kernel, frame, os.path.join(base, 'cold.frame'), bodies)
        self.assertEqual(reads, [], 'своп-файл публичными актами fs.* не читался')
        with open(os.path.join(bodies, f'{frame.bodies[0].token}.body'), 'rb') as f:
            self.assertEqual(f.read(), expected)
        self.assertEqual(self.swap_state(kernel).warms, 0)
        frame.release()
        self.assert_no_warnings(kernel)
