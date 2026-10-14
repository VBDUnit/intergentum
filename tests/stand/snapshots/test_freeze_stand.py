# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 «1.15д» п.5 на настоящих процессах (§1 п.24, п.37; записка §9.5): под грантом I родителя несёт I каждого
ребёнка с пометкой замера, пометка когерентности строгая; остановленный ребёнок снимок не отменяет — флаг «не
гарантирована», его мир назван, «отомри» разослано, после пробуждения он живёт штатно."""
import os
import signal
import unittest

from kernel.entities.activity import ToolLaunchParams
from kernel.snapshots import COHERENCE_FROZEN, FRAME_I
from kernel.snapshots import records as fr
from sync.threads import spawn_thread
from tests.contract.kernel.snapshots._support import _SnapshotsMixin
from tests.contract.sync._support import deadline_sanity
from tests._support.processes import process_alive
from tests.stand.process_rooms._support import CHILD_DEADLINE, ProcessRoomStandCase, as_module, text, wait_until_async




class FreezeStandTest(_SnapshotsMixin, ProcessRoomStandCase):
    async def _named_child(self, kernel, name):
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(
                None, ToolLaunchParams('stand_hang_named', (('name', name),)), 'process')
        self.assertTrue(await wait_until_async(lambda: kernel.globals.kernel_global_try_get_atomic(name + '_pid')[0],
                                               CHILD_DEADLINE), 'ребёнок поднялся')
        return room_id, kernel.globals.kernel_global_try_get_atomic(name + '_pid')[1]

    #: Длительность операции под грантом — её знает вызывающий (040 §5б): с остановленным ребёнком операция по
    #: построению ждёт его дважды по `world_lock_ack_deadline` (2 + 2 с) плюс снятие кадров; умолчание (5 с, протухание
    #: через 6 с) под нагрузкой полного прогона не выдерживало. Меньше самоотпуска детей (9 с).
    OPERATION_DEADLINE = 8.0

    async def _frozen_i(self, kernel, context):
        with as_module('tester'):
            token = await kernel.world_lock.kernel_world_lock_acquire_async(CHILD_DEADLINE, self.OPERATION_DEADLINE)

        def carrier():
            with as_module('tester'):
                return context.capture_i_frame(grant_token=token)
        handle = spawn_thread(carrier, sanity=deadline_sanity(CHILD_DEADLINE), name='carrier')
        tail, main = await handle.result_async(deadline_sanity(CHILD_DEADLINE))
        with as_module('tester'):
            await kernel.world_lock.kernel_world_lock_release_async(token)
        return tail, main

    def _nested(self, frame):
        return {fr.child_frame_room(r): r for r in frame.records if r.label == fr.LABEL_CHILD_FRAME}

    async def test_frozen_i_holds_the_i_of_every_child_with_a_strict_mark(self):
        kernel = await self.parent_kernel()
        room_a, _ = await self._named_child(kernel, 'fa')
        room_b, _ = await self._named_child(kernel, 'fb')
        context = self.context(kernel, notifications=False, through=True)
        context.capture_frame()
        await self.p_frames_until_child_frames(context, (room_a.value, room_b.value))     # «создать» дошло до зеркал детей
        _tail, main = await self._frozen_i(kernel, context)
        self.assertEqual(main.kind, FRAME_I)
        self.assertEqual(fr.parse_header(main.records[0]).coherence, (COHERENCE_FROZEN, True, ()))
        nested = self._nested(main)
        self.assertEqual(set(nested), {room_a.value, room_b.value}, 'I родителя несёт I каждого ребёнка')
        for record in nested.values():
            child_header = fr.parse_header(self.unpack(fr.child_frame_bytes(record))[0])
            self.assertEqual(child_header.kind, FRAME_I)
            self.assertEqual(child_header.coherence, (COHERENCE_FROZEN, True, ()), 'кадр ребёнка — тоже кадр замера')
        self.release(kernel, context)
        for room in (room_a, room_b):
            with as_module('tester'):
                kernel.activities.kernel_delete_room_long_atomic(room)
        self.assertTrue(await wait_until_async(lambda: kernel.rooms.exit_code_of(room_b) is not None, CHILD_DEADLINE))
        self.assert_no_warnings(kernel)

    @unittest.skipUnless(hasattr(signal, 'SIGSTOP'), 'остановка процесса сигналом — только POSIX')
    async def test_a_stopped_child_does_not_abort_the_snapshot_and_is_named(self):
        kernel = await self.parent_kernel()
        room_a, _ = await self._named_child(kernel, 'sa')
        room_b, pid_b = await self._named_child(kernel, 'sb')
        context = self.context(kernel, notifications=False, through=True)
        context.capture_frame()
        await self.p_frames_until_child_frames(context, (room_a.value, room_b.value))
        os.kill(pid_b, signal.SIGSTOP)
        self.addCleanup(lambda: os.kill(pid_b, signal.SIGCONT) if process_alive(pid_b, kernel=kernel) else None)
        _tail, main = await self._frozen_i(kernel, context)
        self.assertEqual(fr.parse_header(main.records[0]).coherence, (COHERENCE_FROZEN, False, (room_b.value,)),
                         'снимок собран, остановленный мир назван')
        self.assertEqual(set(self._nested(main)), {room_a.value}, 'кадр живого ребёнка — в I')
        self.assertTrue(self.notifications(kernel, 'snapshots.freeze_incomplete', 'WARNING'))
        self.assertFalse(self.notifications(kernel, 'world_lock.aborted'), 'операция не отменена')
        os.kill(pid_b, signal.SIGCONT)
        self.release(kernel, context)
        for room in (room_a, room_b):
            with as_module('tester'):
                kernel.activities.kernel_add_message_atomic(room, text('стоп'))
            with as_module('tester'):
                kernel.activities.kernel_delete_room_long_atomic(room)
            self.assertTrue(await wait_until_async(lambda: kernel.rooms.exit_code_of(room) is not None, CHILD_DEADLINE))
        self.assertEqual(kernel.rooms.exit_code_of(room_a), 0, 'мир a после «отомри» жил штатно')
