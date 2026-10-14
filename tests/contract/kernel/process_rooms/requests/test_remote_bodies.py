# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15е §3 п.7–8 (§2.8; снятие п.34): окно тела чанка у владельца — байты холодного чанка без подъёма в ОЗУ, просьба
больше окна и незнакомый чанк — ошибка; у инициатора — блок с удалённой подложкой: шапка мгновенна, за шапкой — `None`,
`read_async` собирает тело окнами через вызываемое, размер окна не сошёлся — блок ошибочный, нагрев — копия в свой своп;
материализация кадра чужого мира — чанк с удалённым телом, читается через `Peer`-владельца; владельца нет — политика
`missing_body`."""
import asyncio

from kernel.blocks import PLACEMENT_IN_MEMORY, PLACEMENT_OWN_FILE
from kernel.blocks.errors import BlockReadError
from kernel.blocks.model import PLACEMENT_REMOTE
from kernel.entities.chunks import BinaryChunk
from kernel.entities.message import Message
from kernel.snapshots import MISSING_BODY_CORRUPTED
from kernel.snapshots.materialize import CHUNK_WINDOW_REQUEST
from kernel.snapshots.settings import LoadParams
from tests._support import world
from tests.contract.kernel.block_manager._support import payload
from tests.contract.kernel.data_units._support import HEADER
from tests.contract.kernel.process_rooms.requests._support import (PROTOCOL_NATIVE, identity, is_reply, is_request,
                                                                   reply_to, report, request, wait_until_async)
from tests.contract.kernel.snapshots._cascade import CascadeAsyncContractCase
from tests.contract.kernel.world_lock._support import LOCK_SETTINGS

#: Тело больше шапки блока (64 байта в тестах) и больше окна (1024) — чтение идёт несколькими окнами.
BODY = payload(3000, seed=9)
WINDOW = 1024
PARENT = identity(101)


class _RemoteMixin:
    def _kernel(self, uplink=None, **overrides):
        values = dict(LOCK_SETTINGS, request_deadline=1.5, request_body_window_bytes=WINDOW)
        values.update(overrides)
        return self.make_cascade_kernel(uplink=uplink, **values)

    def _cold_chunk(self, kernel, data=BODY):
        with self.as_module('tester'):
            return kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data, extension='bin', want_cold=True)

    def _post(self, kernel, activity_id, *chunks):
        with self.as_module('tester'):
            return kernel.activities.kernel_add_message_atomic(activity_id, Message(tuple(chunks)))

    @staticmethod
    def as_module(name):
        from tests.contract.kernel.snapshots._support import as_module
        return as_module(name)


class OwnerWindowTest(_RemoteMixin, CascadeAsyncContractCase):
    async def test_window_of_a_cold_chunk_is_served_without_warming(self):
        kernel, up = self._kernel(uplink=PROTOCOL_NATIVE)
        _room, root = self.room(kernel)
        chunk = self._cold_chunk(kernel)
        self._post(kernel, root, chunk)
        self.assertTrue(await wait_until_async(lambda: not chunk._block.is_hot), 'тело в свопе')
        req = request(CHUNK_WINDOW_REQUEST, payload={'chunk': chunk.id.value, 'offset': 100, 'size': 500},
                      initiator=PARENT)
        up.send_object(req)
        answer = (await up.next_unit_async(lambda u: is_reply(u, req.request_id))).value
        self.assertIsNone(answer.error, answer.error)
        self.assertEqual(bytes(answer.result), BODY[100:600])
        self.assertFalse(chunk._block.is_hot, 'окно не поднимает тело в ОЗУ')

    async def test_too_large_window_and_unknown_chunk_are_errors(self):
        kernel, up = self._kernel(uplink=PROTOCOL_NATIVE)
        _room, root = self.room(kernel)
        chunk = self._cold_chunk(kernel)
        self._post(kernel, root, chunk)
        big = request(CHUNK_WINDOW_REQUEST, payload={'chunk': chunk.id.value, 'offset': 0, 'size': WINDOW + 1},
                      initiator=PARENT)
        up.send_object(big)
        answer = (await up.next_unit_async(lambda u: is_reply(u, big.request_id))).value
        self.assertIn('WindowTooLargeError', answer.error)
        nobody = request(CHUNK_WINDOW_REQUEST, payload={'chunk': 'chunk_nobody_0905', 'offset': 0, 'size': 1},
                         initiator=PARENT)
        up.send_object(nobody)
        answer = (await up.next_unit_async(lambda u: is_reply(u, nobody.request_id))).value
        self.assertIn('ChunkNotFoundError', answer.error)


class RemoteBlockTest(_RemoteMixin, CascadeAsyncContractCase):
    def _fetcher(self, data=BODY, log=None):
        async def fetch(offset, size):
            if log is not None:
                log.append((offset, size))
            return data[offset:offset + size]
        return fetch

    async def test_head_is_instant_and_the_body_is_fetched_in_windows(self):
        kernel, _ = self._kernel()
        log = []
        block = await kernel.blocks.kernel_create_block_from_remote_async(len(BODY), BODY[:HEADER], self._fetcher(log=log),
                                                                          name='remote-1')
        self.assertEqual(bytes(kernel.blocks.kernel_try_read_block_atomic(block, 0, HEADER)), BODY[:HEADER])
        self.assertIsNone(kernel.blocks.kernel_try_read_block_atomic(block, 0, HEADER + 1), 'за шапкой — не в ОЗУ')
        self.assertEqual(kernel.blocks.kernel_get_block_body_location_atomic(block).placement, PLACEMENT_REMOTE)
        data = await kernel.blocks.kernel_read_block_async(block, 10, len(BODY) - 10)
        self.assertEqual(bytes(data), BODY[10:])
        self.assertTrue(all(size <= WINDOW for _offset, size in log), 'окна не больше настройки')
        self.assertGreater(len(log), 1, 'тело больше окна — несколько окон')
        self.assertFalse(block.is_corrupted)

    async def test_head_is_fetched_when_the_record_has_none(self):
        kernel, _ = self._kernel()
        block = await kernel.blocks.kernel_create_block_from_remote_async(len(BODY), None, self._fetcher(), name='remote-2')
        self.assertEqual(bytes(kernel.blocks.kernel_try_read_block_atomic(block, 0, HEADER)), BODY[:HEADER])

    async def test_short_window_marks_the_block_corrupted(self):
        kernel, _ = self._kernel()

        async def lying(offset, size):
            return BODY[offset:offset + size - 1]
        block = await kernel.blocks.kernel_create_block_from_remote_async(len(BODY), BODY[:HEADER], lying, name='liar')
        with self.assertRaises(BlockReadError):
            await kernel.blocks.kernel_read_block_async(block, 0, len(BODY))
        self.assertTrue(block.is_corrupted)
        self.assertTrue(self.notifications(kernel, 'blocks.corrupted'))

    async def test_owner_failure_is_diagnosable_and_the_block_is_corrupted(self):
        kernel, _ = self._kernel()

        async def gone(offset, size):
            raise RuntimeError('владелец ушёл')
        block = await kernel.blocks.kernel_create_block_from_remote_async(len(BODY), BODY[:HEADER], gone, name='gone')
        with self.assertRaises(BlockReadError) as caught:
            await kernel.blocks.kernel_read_block_async(block, 0, 100)
        self.assertIn('владелец ушёл', str(caught.exception))
        self.assertTrue(block.is_corrupted)

    async def test_warming_copies_the_body_into_the_own_swap(self):
        kernel, _ = self._kernel()
        log = []
        block = await kernel.blocks.kernel_create_block_from_remote_async(len(BODY), BODY[:HEADER], self._fetcher(log=log),
                                                                          name='warm-me')
        outcome = await kernel.blocks.kernel_request_temperature_async(block, 'hot')
        self.assertTrue(outcome.accepted and outcome.changed, outcome.reason)
        self.assertTrue(block.is_hot)
        self.assertEqual(kernel.blocks.kernel_get_block_body_location_atomic(block).placement, PLACEMENT_IN_MEMORY)
        self.assertEqual(bytes(kernel.blocks.kernel_try_read_block_atomic(block, 0, len(BODY))), BODY)
        calls = len(log)
        cooled = await kernel.blocks.kernel_request_temperature_async(block, 'cold')
        self.assertTrue(cooled.accepted and cooled.changed, cooled.reason)
        self.assertEqual(kernel.blocks.kernel_get_block_body_location_atomic(block).placement, PLACEMENT_OWN_FILE)
        self.assertEqual(bytes(await kernel.blocks.kernel_read_block_async(block, 5, 50)), BODY[5:55])
        self.assertEqual(len(log), calls, 'после нагрева тело читается из своего свопа, у владельца не спрашивают')


class MaterializeRemoteTest(_RemoteMixin, CascadeAsyncContractCase):
    async def _frame_from_another_world(self):
        """Кадр с отложенным (холодным) телом, снятый другим ядром — тем же процессом, но своим миром."""
        first, _ = self._kernel()
        _room, root = self.room(first)
        chunk = self._cold_chunk(first)
        self._post(first, root, chunk)
        self.assertTrue(await wait_until_async(lambda: not chunk._block.is_hot))
        chunk_id = chunk.id.value                   # id чанка ленивый: без обращения он в кадр не попадёт
        context = self.context(first, bodies_head=True)
        frame = context.capture_frame()
        owner = first.channels.world_identity
        await asyncio.wait_for(first.kernel_shutdown_async(), 20.0)
        # Своп владельца — как на другой машине: по пути из записи тела второму ядру его не найти.
        world.remove_tree(first.settings.block_swap_dir, ignore_errors=True)
        return frame.bytes, owner, chunk_id

    async def _poured_chunk(self, kernel, frame, chunk_id, policy=None):
        params = LoadParams(missing_body=policy) if policy is not None else None
        materialized = await kernel.snapshots.kernel_materialize_snapshot_async(frame, params=params)
        with self.as_module('tester'):
            kernel.snapshots.kernel_set_snapshot_long_atomic(materialized)
        from kernel.entities.identifiers import ChunkId
        found = kernel.activities.kernel_find_chunk_anywhere_atomic(ChunkId(chunk_id))
        self.assertIsNotNone(found, 'чанк влит с тем же идентификатором')
        return found[2]

    async def _serve(self, peer, data=BODY):
        """Владелец отвечает окнами, пока его спрашивают (задача теста)."""
        while True:
            unit = await peer.next_unit_async(lambda u: is_request(u, CHUNK_WINDOW_REQUEST), 5.0)
            if unit is None:
                return
            req = unit.value
            offset, size = req.payload['offset'], req.payload['size']
            peer.send_object(reply_to(req, req.target, result=data[offset:offset + size]))

    async def test_deferred_body_of_a_foreign_frame_is_read_through_the_owner(self):
        frame, owner, chunk_id = await self._frame_from_another_world()
        kernel, _ = self._kernel()
        _a, peer_a = self.world(kernel, 'a')
        peer_a.send_object(report(owner))
        self.assertTrue(await wait_until_async(lambda: kernel.channels.route(owner) is _a))
        chunk = await self._poured_chunk(kernel, frame, chunk_id)
        self.assertIsInstance(chunk, BinaryChunk)
        self.assertEqual(chunk.body_location_atomic().placement, PLACEMENT_REMOTE)
        self.assertEqual(bytes(chunk.try_read_atomic(0, HEADER)), BODY[:HEADER], 'шапка из записи тела')
        server = asyncio.get_running_loop().create_task(self._serve(peer_a))
        try:
            data = await chunk.read_async(0, len(BODY))
            self.assertEqual(bytes(data), BODY)
            self.assertFalse(chunk.is_corrupted)
        finally:
            server.cancel()

    async def test_without_a_route_to_the_owner_the_missing_body_policy_applies(self):
        frame, _owner, chunk_id = await self._frame_from_another_world()
        kernel, _ = self._kernel()
        chunk = await self._poured_chunk(kernel, frame, chunk_id, policy=MISSING_BODY_CORRUPTED)
        self.assertTrue(chunk.is_corrupted, 'владельца нет — политика как в 1.15в')
