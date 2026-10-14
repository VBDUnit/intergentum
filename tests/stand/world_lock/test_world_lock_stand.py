# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 1.15а п.2, 4, 5, 6, 10 на настоящих процессах (040 §5б; записка §1, §3): родитель — корень и арбитр,
ребёнок и внук — процессные комнаты общего набора стендов. Грант ребёнку по волне, четыре такта по дереву из трёх миров,
глобальный чек существования активностей через границу процессов, остановленный процесс — отмена и «отомри»."""
import os
import signal
import unittest

from kernel import system_acts
from kernel.entities.activity import ToolLaunchParams
from kernel.world_lock import WorldLockAbortedError
from tests._support.processes import process_alive
from tests.stand.process_rooms._support import (CHILD_DEADLINE, ProcessRoomStandCase, as_module, text,
                                                wait_until_async)


def kernel_monotonic():
    return system_acts.monotonic()


class WorldLockStandTest(ProcessRoomStandCase):
    async def _named_child(self, kernel, name):
        """Процессная комната с корнем `stand_hang_named`: ребёнок кладёт идентификатор своей корневой в глобальную
        переменную `name`; вернуть `(room_id, идентификатор корневой ребёнка)`."""
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(
                None, ToolLaunchParams('stand_hang_named', (('name', name),)), 'process')
        self.assertTrue(await wait_until_async(lambda: kernel.globals.kernel_global_try_get_atomic(name)[0],
                                               CHILD_DEADLINE), 'ребёнок поднялся и назвал свою корневую')
        return room_id, kernel.globals.kernel_global_try_get_atomic(name)[1]

    async def test_child_gets_the_grant_by_wave_and_the_root_sees_the_holder(self):
        kernel = await self.parent_kernel()
        logs = self.mirror_log(kernel)
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(
                None, ToolLaunchParams('stand_hold_lock', (('seconds', '0.5'),)), 'process')
        log = logs[room_id]
        self.assertTrue(await wait_until_async(lambda: 'granted' in log, CHILD_DEADLINE), 'ребёнок получил грант')
        self.assertIsNotNone(kernel.world_lock.debug_snapshot()['holder'], 'арбитр корня знает держателя')
        await self.gone(kernel, room_id)
        self.assertIn('released', log)
        self.assertTrue(await wait_until_async(lambda: kernel.world_lock.debug_snapshot()['holder'] is None))
        self.assert_no_warnings(kernel)

    async def test_global_existence_check_crosses_two_process_hops(self):
        kernel = await self.parent_kernel()
        room_id, child_root = await self._named_child(kernel, 'child_root_id')
        with as_module('tester'):
            local = kernel.world_lock.kernel_check_activities_exist_long_atomic((child_root,))
        self.assertEqual(local, {child_root: False}, 'локально корневой ребёнка нет')
        with as_module('tester'):
            token = await kernel.world_lock.kernel_world_lock_acquire_async(CHILD_DEADLINE)
        # Исполнительная фаза блокирует поток вызывающего намеренно (мир стоит), поэтому носитель — в потоке слоя,
        # а цикл теста живёт и обслуживает каналы детей.
        from sync.threads import spawn_thread
        from tests.contract.sync._support import deadline_sanity

        def carrier():
            with as_module('tester'):
                return kernel.world_lock.kernel_check_activities_exist_long_atomic((child_root, 'act_none_0003'),
                                                                                   grant_token=token)
        handle = spawn_thread(carrier, sanity=deadline_sanity(CHILD_DEADLINE), name='carrier')
        found = await handle.result_async(deadline_sanity(CHILD_DEADLINE))
        self.assertEqual(found, {child_root: True, 'act_none_0003': False}, 'корневая ребёнка найдена по дереву')
        with as_module('tester'):
            await kernel.world_lock.kernel_world_lock_release_async(token)
        with as_module('tester'):
            kernel.activities.kernel_add_message_atomic(room_id, text('стоп'))
        await self.gone(kernel, room_id)
        self.assert_no_warnings(kernel)

    async def test_grandchild_is_frozen_and_counted_through_the_child(self):
        kernel = await self.parent_kernel()
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('stand_nest_named'), 'process')
        self.assertTrue(await wait_until_async(lambda: kernel.globals.kernel_global_try_get_atomic('grand_root_id')[0],
                                               CHILD_DEADLINE * 2), 'внук поднялся')
        grand_root = kernel.globals.kernel_global_try_get_atomic('grand_root_id')[1]
        with as_module('tester'):
            token = await kernel.world_lock.kernel_world_lock_acquire_async(CHILD_DEADLINE)
        from sync.threads import spawn_thread
        from tests.contract.sync._support import deadline_sanity

        def carrier():
            with as_module('tester'):
                return kernel.world_lock.kernel_check_activities_exist_long_atomic((grand_root,), grant_token=token)
        handle = spawn_thread(carrier, sanity=deadline_sanity(CHILD_DEADLINE), name='carrier')
        started = kernel_monotonic()
        self.assertEqual(await handle.result_async(deadline_sanity(CHILD_DEADLINE)), {grand_root: True},
                         'внук замер, ответил и был учтён через доклад ребёнка')
        stood = kernel_monotonic() - started
        # Время стояния каждого мира не больше всей исполнительной фазы; операция — микросекунды, волны — миллисекунды:
        # фаза обязана уложиться в один дедлайн подтверждений (ТЗ §3 1.15а п.4).
        self.assertLess(stood, kernel.settings.world_lock_ack_deadline, f'миры стояли {stood:.3f} с')
        with as_module('tester'):
            await kernel.world_lock.kernel_world_lock_release_async(token)
        with as_module('tester'):
            kernel.channels.kernel_broadcast_atomic('stand.ping', None)
        await self.gone(kernel, room_id)
        self.assert_no_warnings(kernel)

    @unittest.skipUnless(hasattr(signal, 'SIGSTOP'), 'остановка процесса сигналом — только POSIX')
    async def test_a_stopped_child_aborts_the_operation_and_the_rest_are_thawed(self):
        kernel = await self.parent_kernel()
        room_a, _ = await self._named_child(kernel, 'a_root_id')
        room_b, b_root = await self._named_child(kernel, 'b_root_id')
        pid_b = kernel.globals.kernel_global_try_get_atomic('b_root_id_pid')[1]
        os.kill(pid_b, signal.SIGSTOP)
        self.addCleanup(lambda: os.kill(pid_b, signal.SIGCONT) if process_alive(pid_b, kernel=kernel) else None)
        with as_module('tester'):
            token = await kernel.world_lock.kernel_world_lock_acquire_async(CHILD_DEADLINE)
        from sync.threads import spawn_thread
        from tests.contract.sync._support import deadline_sanity

        def carrier():
            with as_module('tester'):
                return kernel.world_lock.kernel_check_activities_exist_long_atomic((b_root,), grant_token=token)
        handle = spawn_thread(carrier, sanity=deadline_sanity(CHILD_DEADLINE), name='carrier')
        with self.assertRaises(WorldLockAbortedError):
            await handle.result_async(deadline_sanity(CHILD_DEADLINE))
        self.assertTrue(self.notifications(kernel, 'world_lock.aborted', 'WARNING'))
        os.kill(pid_b, signal.SIGCONT)
        with as_module('tester'):
            await kernel.world_lock.kernel_world_lock_release_async(token)
        for room in (room_a, room_b):
            with as_module('tester'):
                kernel.activities.kernel_add_message_atomic(room, text('стоп'))
            await self.gone(kernel, room)
        self.assertEqual(kernel.rooms.exit_code_of(room_a), 0, 'мир a после «отомри» жил штатно')


