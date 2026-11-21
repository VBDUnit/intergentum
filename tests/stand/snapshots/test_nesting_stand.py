# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 «1.15д» п.4–5 на настоящих процессах (`python -m launch.main`, настоящий `modules/bootstrap` + фикстура
`boot_tools`; записка §9.4): комната из снимка в режиме процесса — ребёнок поднимает мир из снимка при старте, корневая
с идентификатором заказа, перекачка после восстановления не дублирует зеркало; загрузка мира с удалённой комнатой —
оболочка «заказана», ребёнок воскрешён из своей линии вложенных кадров сквозного контекста; горячая загрузка живому
ребёнку — его мир замещён, процесс не остановлен, корневая — из снимка."""
from kernel.entities.activity import SHELL_ORDERED, ToolLaunchParams
from kernel.modules import ModuleContext
from kernel.snapshots import LoadParams, SnapshotApplyRefusedError
from tests.contract.kernel.snapshots._support import _SnapshotsMixin
from tests.stand.bootstrap._support import CHILD_DEADLINE, BootstrapStandCase
from tests.stand.process_rooms._support import as_module, text, wait_until_async


#: Снос локальной комнаты-донора с живым корнем-эхом — штатное предупреждение менеджера тулов, не предмет стенда.
DONOR_DELETED = ('tools.body_finished_after_delete',)


class NestingStandTest(_SnapshotsMixin, BootstrapStandCase):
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
        kernel = await self.parent_kernel()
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
        await self.wait_shell_attached(kernel, room_id)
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
        kernel = await self.parent_kernel()
        logs = self.mirror_log(kernel)
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('boot_echo'), 'process')
        await self.wait_shell_attached(kernel, room_id)
        await self._echoes(kernel, room_id, logs[room_id], 'до снимка')
        expected = next(chunk for message in kernel.activities.kernel_get_feed_messages_non_atomic(room_id)
                        for chunk in message.chunks_non_atomic() if chunk.text == 'эхо: до снимка')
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
        module = ModuleContext(kernel, kernel.modules, 'tester')
        async with await module.kernel_open_snapshot_read_async(i_frame, (p_frame,)) as snapshot:
            result = (await snapshot.get_chunks_async((expected.id,), world=(room_id,)))[expected.id]
            self.assertEqual(result.status, 'found', result)
            self.assertEqual((result.chunk.id, result.chunk.text), (expected.id, expected.text))
            self.assertEqual(snapshot.incomplete_worlds, frozenset())
        with as_module('tester'):
            outcome = kernel.snapshots.kernel_set_snapshot_long_atomic(materialized)
        self.assertEqual(outcome.activities, 3, 'оболочка ребёнка и главный корень родителя (комната и её корневая)')
        shell = kernel.activities.kernel_get_activity_atomic(room_id)
        self.assertEqual(shell.shell_state, SHELL_ORDERED)
        launch = kernel.rooms.planned_launch(room_id)
        self.assertIsNotNone(launch.snapshot, 'ребёнок заказан своим же снимком')
        await self.wait_shell_attached(kernel, room_id)
        await self._echoes(kernel, room_id, logs[room_id], 'после воскрешения')
        with as_module('neighbour'):
            kernel.activities.kernel_add_message_atomic(room_id, text('стоп'))
        await self.gone(kernel, room_id)
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0)
        self.assert_no_warnings(kernel)

    async def test_apply_snapshot_replaces_the_world_of_a_live_child(self):
        kernel = await self.parent_kernel()
        logs = self.mirror_log(kernel)
        donor = self._local_echo_room(kernel, 'из донора')
        frame = self.snapshot_i(kernel, rooms=(donor,), notifications=False)
        materialized = await self._materialize(kernel, frame)
        with as_module('tester'):
            kernel.activities.kernel_delete_room_long_atomic(donor)
            room_id = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('boot_echo'), 'process')
        await self.wait_shell_attached(kernel, room_id)
        log = logs[room_id]
        await self._echoes(kernel, room_id, log, 'до замены')
        with as_module('tester'):
            await kernel.snapshots.kernel_apply_snapshot_to_room_async(room_id, materialized)
        mirror = [message.chunks_non_atomic()[0].text
                  for message in kernel.activities.kernel_get_feed_messages_non_atomic(room_id)]
        self.assertEqual(mirror[-1], 'из донора', 'ребёнок ответил «применил» — зеркало перестроено из того же снимка')
        self.assertFalse([line for line in mirror if 'до замены' in line], 'зеркало заменено целиком, не дополнено')
        self.assertTrue(materialized.consumed, 'живые сообщения материализации легли в зеркало')
        await self._echoes(kernel, room_id, log, 'после замены')
        self.assertIsNone(kernel.rooms.exit_code_of(room_id), 'процесс ребёнка пережил замену корневой')
        with as_module('neighbour'):
            kernel.activities.kernel_add_message_atomic(room_id, text('стоп'))
        await self.gone(kernel, room_id)
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0, 'смерть новой корневой — штатный выход')
        self.assert_no_warnings(kernel, allowed=DONOR_DELETED)

    async def test_apply_snapshot_with_two_root_rooms_works_and_the_mirror_follows_the_main(self):
        """Записка `design_bootstrap_and_run.md` §2.3: снимок с двумя корневыми комнатами применяется целиком; главной
        ребёнок ставит названную кадром, а её нет среди влитых (главная родителя вне выборки) — первую влитую;
        зеркало у родителя — лента этой главной."""
        kernel = await self.parent_kernel()
        logs = self.mirror_log(kernel)
        first = self._local_echo_room(kernel, 'первая')
        second = self._local_echo_room(kernel, 'вторая')
        frame = self.snapshot_i(kernel, rooms=(first, second), notifications=False)
        materialized = await self._materialize(kernel, frame)
        with as_module('tester'):
            kernel.activities.kernel_delete_room_long_atomic(first)
            kernel.activities.kernel_delete_room_long_atomic(second)
            room_id = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('boot_echo'), 'process')
        await self.wait_shell_attached(kernel, room_id)
        log = logs[room_id]
        await self._echoes(kernel, room_id, log, 'до замены')
        with as_module('tester'):
            await kernel.snapshots.kernel_apply_snapshot_to_room_async(room_id, materialized)
        mirror = [message.chunks_non_atomic()[0].text
                  for message in kernel.activities.kernel_get_feed_messages_non_atomic(room_id)]
        self.assertEqual(mirror[-1], 'первая', 'зеркало — лента главной ребёнка: первой влитой корневой')
        await self._echoes(kernel, room_id, log, 'после замены')
        self.assertIsNone(kernel.rooms.exit_code_of(room_id), 'ребёнок жив с двумя корневыми')
        with as_module('tester'):
            kernel.activities.kernel_delete_room_long_atomic(room_id)
        self.assertTrue(await wait_until_async(lambda: kernel.rooms.exit_code_of(room_id) is not None, CHILD_DEADLINE))

    async def test_failed_apply_snapshot_leaves_the_child_alive_and_finish_still_works(self):
        """Записка `design_bootstrap_and_run.md` §3.5: снимок, который ребёнок не может применить (байты кадра битые —
        материализация отказывает), — ERROR у ребёнка и отказ с причиной родителю (исключение у вызывающего), мир
        ребёнка живёт как жил, зеркало не тронуто; задача владельческих объектов жива — `finish` после сбоя
        разбирается и ребёнок выходит штатно."""
        kernel = await self.parent_kernel()
        logs = self.mirror_log(kernel)
        donor = self._local_echo_room(kernel, 'донор')
        frame = self.snapshot_i(kernel, rooms=(donor,), notifications=False)
        materialized = await self._materialize(kernel, frame)
        materialized.frames = (b'\x19\x92\x09\x05 not a frame',)        # ребёнку уходят битые байты кадра
        with as_module('tester'):
            kernel.activities.kernel_delete_room_long_atomic(donor)
            room_id = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('boot_echo'), 'process')
        await self.wait_shell_attached(kernel, room_id)
        log = logs[room_id]
        await self._echoes(kernel, room_id, log, 'до сбоя')
        before = [message.id for message in kernel.activities.kernel_get_feed_messages_non_atomic(room_id)]
        with as_module('tester'), self.assertRaises(SnapshotApplyRefusedError) as caught:
            await kernel.snapshots.kernel_apply_snapshot_to_room_async(room_id, materialized)
        self.assertRegex(str(caught.exception), r'отказала — \w+Error: ', 'причина отказа — класс и текст ошибки ребёнка')
        self.assertEqual([message.id for message in kernel.activities.kernel_get_feed_messages_non_atomic(room_id)],
                         before, 'отказ — зеркало не тронуто')
        await self._echoes(kernel, room_id, log, 'после сбоя')
        self.assertIsNone(kernel.rooms.exit_code_of(room_id), 'ребёнок пережил несостоявшуюся замену')
        with as_module('tester'):
            kernel.activities.kernel_delete_room_long_atomic(room_id)
        self.assertTrue(await wait_until_async(lambda: kernel.rooms.exit_code_of(room_id) is not None, CHILD_DEADLINE))
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0, 'finish после сбоя — штатный выход')
