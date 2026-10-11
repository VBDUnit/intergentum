# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 «1.15д» п.4–5 на настоящих процессах (`python -m launch.main`, настоящий `modules/bootstrap` + фикстура
`boot_tools`; записка §9.4): комната из снимка в режиме процесса — ребёнок поднимает мир из снимка при старте, корневая
с идентификатором заказа, перекачка после восстановления не дублирует зеркало; загрузка мира с удалённой комнатой —
оболочка «заказана», ребёнок воскрешён из своей линии вложенных кадров сквозного контекста; горячая загрузка живому
ребёнку — его мир замещён, процесс не остановлен, корневая — из снимка."""
from kernel.entities.activity import SHELL_ATTACHED, SHELL_ORDERED, ToolLaunchParams
from kernel.snapshots import LoadParams
from tests.contract.kernel.snapshots._support import _SnapshotsMixin
from tests.stand.bootstrap._support import CHILD_DEADLINE, BootstrapStandCase
from tests.stand.process_rooms._support import as_module, text, wait_until_async


#: Снос локальной комнаты-донора с живым корнем-эхом — штатное предупреждение менеджера тулов, не предмет стенда.
DONOR_DELETED = ('tools.body_finished_after_delete',)


class NestingStandTest(_SnapshotsMixin, BootstrapStandCase):
    async def _attached(self, kernel, room_id):
        self.assertTrue(await wait_until_async(
            lambda: kernel.activities.kernel_activity_exists_atomic(room_id)
            and kernel.activities.kernel_get_activity_atomic(room_id).shell_state == SHELL_ATTACHED, CHILD_DEADLINE),
            'тело ребёнка подключилось')

    async def _echoes(self, kernel, room_id, log, phrase):
        with as_module('neighbour'):
            kernel.activities.kernel_add_message_atomic(room_id, text(phrase))
        self.assertTrue(await wait_until_async(lambda: f'эхо: {phrase}' in log, CHILD_DEADLINE),
                        f'ребёнок ответил на «{phrase}»: {log}')

    async def _materialize(self, kernel, frame):
        with as_module('tester'):
            return await kernel.snapshots.kernel_materialize_snapshot_async(frame.bytes, (), None, LoadParams())

    def _local_echo_room(self, kernel, phrase):
        """Локальная комната с корнем-эхом и одним сообщением соседа в ленте (эхо отвечает только `stdin`)."""
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('boot_echo'), 'local')
            kernel.activities.kernel_add_message_atomic(room_id, text(phrase))
        return room_id

    async def test_room_from_snapshot_in_process_mode_starts_the_child_from_the_snapshot(self):
        kernel = self.parent_kernel()
        logs = self.mirror_log(kernel)
        room_id = self._local_echo_room(kernel, 'было до снимка')
        root_id = kernel.activities.kernel_get_activity_atomic(room_id).root_id
        frame = self.snapshot_i(kernel, rooms=(room_id,), notifications=False)
        materialized = await self._materialize(kernel, frame)
        host_room, host_root = self.room(kernel)
        with as_module('tester'):
            kernel.activities.kernel_delete_room_long_atomic(room_id)
            created = kernel.snapshots.kernel_create_room_from_snapshot_long_atomic(materialized, LoadParams(), host_root,
                                                                                   'process')
        self.assertEqual(created, room_id)
        shell = kernel.activities.kernel_get_activity_atomic(room_id)
        self.assertEqual((shell.isolation, shell.root_id, shell.shell_state), ('process', root_id, SHELL_ORDERED))
        await self._attached(kernel, room_id)
        log = logs[room_id]
        await self._echoes(kernel, room_id, log, 'после восстановления')
        feed = [message.chunks_non_atomic()[0].text
                for message in kernel.activities.kernel_get_feed_messages_non_atomic(room_id)]
        self.assertEqual(feed.count('было до снимка'), 1, 'досмотр ленты ребёнка не дублирует зеркало: один и тот же id')
        self.assertEqual(feed.count('после восстановления'), 1)
        with as_module('neighbour'):
            kernel.activities.kernel_add_message_atomic(room_id, text('стоп'))
        await self.gone(kernel, room_id)
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0, 'корневая ребёнка — из снимка: её смерть — штатный выход')
        self.assert_no_warnings(kernel, allowed=DONOR_DELETED)

    async def test_world_with_a_remote_room_is_restored_from_the_child_line(self):
        kernel = self.parent_kernel()
        logs = self.mirror_log(kernel)
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('boot_echo'), 'process')
        await self._attached(kernel, room_id)
        await self._echoes(kernel, room_id, logs[room_id], 'до снимка')
        context = self.context(kernel, notifications=False, through=True)
        i_frame = context.capture_frame()
        self.assertTrue(await wait_until_async(lambda: kernel.snapshots.journal_state().entries >= 1, CHILD_DEADLINE),
                        'кадр зеркала ребёнка пришёл')
        p_frame = context.try_capture_p_frame()
        self.release(kernel, context)
        with as_module('tester'):
            materialized = await kernel.snapshots.kernel_materialize_snapshot_async(i_frame.bytes, (p_frame.bytes,), None,
                                                                                    LoadParams())
        self.assertIn(room_id.value, materialized.child_lines, 'линия ребёнка собрана из вложенных кадров')
        with as_module('tester'):
            kernel.activities.kernel_delete_room_long_atomic(room_id)
        self.assertTrue(await wait_until_async(lambda: kernel.rooms.exit_code_of(room_id) is not None, CHILD_DEADLINE))
        with as_module('tester'):
            outcome = kernel.snapshots.kernel_set_snapshot_long_atomic(materialized)
        self.assertEqual(outcome.activities, 1)
        shell = kernel.activities.kernel_get_activity_atomic(room_id)
        self.assertEqual(shell.shell_state, SHELL_ORDERED)
        launch = kernel.rooms.planned_launch(room_id)
        self.assertIsNotNone(launch.snapshot, 'ребёнок заказан своим же снимком')
        await self._attached(kernel, room_id)
        await self._echoes(kernel, room_id, logs[room_id], 'после воскрешения')
        with as_module('neighbour'):
            kernel.activities.kernel_add_message_atomic(room_id, text('стоп'))
        await self.gone(kernel, room_id)
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0)
        self.assert_no_warnings(kernel)

    async def test_apply_snapshot_replaces_the_world_of_a_live_child(self):
        kernel = self.parent_kernel()
        logs = self.mirror_log(kernel)
        donor = self._local_echo_room(kernel, 'из донора')
        frame = self.snapshot_i(kernel, rooms=(donor,), notifications=False)
        materialized = await self._materialize(kernel, frame)
        with as_module('tester'):
            kernel.activities.kernel_delete_room_long_atomic(donor)
            room_id = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('boot_echo'), 'process')
        await self._attached(kernel, room_id)
        log = logs[room_id]
        await self._echoes(kernel, room_id, log, 'до замены')
        with as_module('tester'):
            await kernel.snapshots.kernel_apply_snapshot_to_room_async(room_id, materialized)
        self.assertTrue(await wait_until_async(lambda: 'из донора' in log, CHILD_DEADLINE),
                        'лента новой корневой ребёнка пришла вверх целиком')
        self.assertFalse(materialized.consumed, 'мир родителя не тронут')
        await self._echoes(kernel, room_id, log, 'после замены')
        self.assertIsNone(kernel.rooms.exit_code_of(room_id), 'процесс ребёнка пережил замену корневой')
        with as_module('neighbour'):
            kernel.activities.kernel_add_message_atomic(room_id, text('стоп'))
        await self.gone(kernel, room_id)
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0, 'смерть новой корневой — штатный выход')
        self.assert_no_warnings(kernel, allowed=DONOR_DELETED)
