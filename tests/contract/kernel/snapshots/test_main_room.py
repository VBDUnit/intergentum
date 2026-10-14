# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Записка `design_bootstrap_and_run.md` §2.3 (вердикт 4(а) разбора bootstrap): главная комната мира едет в заголовке
каждого кадра (I и P), даже когда её самой в выборке нет, и восстанавливается загрузкой с замещением — точно, а не
«первая влитая»: главную, заменённую под удержанием при живой более ранней корневой, загрузка возвращает ту же. Кадр
называет главной комнату, которой среди влитого нет (снимок одной комнаты мира, где главная другая), — главной
становится первая влитая комната без эмиттера: ребёнок из такого снимка живёт."""
from kernel.snapshots.records import FORMAT_VERSION
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase, as_module


class MainRoomInFramesTest(SnapshotsAsyncContractCase):
    def _main_replaced_under_hold(self, kernel):
        """Главная A; более ранняя не главная B; под удержанием A снесена, C создана — главная C, B старше её."""
        first, _ = self.room(kernel)
        earlier, _ = self.room(kernel)
        with as_module('loader'):
            with kernel.activities.kernel_hold_run_atomic('замена главной'):
                kernel.activities.kernel_delete_room_long_atomic(first)
                replacement, _ = self.room(kernel)
        self.assertEqual(kernel.activities.kernel_get_main_room_atomic(), replacement)
        return earlier, replacement

    async def test_the_header_names_the_main_room(self):
        kernel = self.make_snapshot_kernel()
        main, _ = self.room(kernel)
        self.room(kernel)
        frame = self.snapshot_i(kernel)
        self.assertEqual(self.header(frame).main_room, main.value)
        self.assertEqual(FORMAT_VERSION, 2, 'поле в заголовке — новая версия формата кадра')

    async def test_replacing_the_world_restores_the_named_main_even_if_an_older_root_is_alive(self):
        kernel = self.make_snapshot_kernel()
        earlier, replacement = self._main_replaced_under_hold(kernel)
        frame = self.snapshot_i(kernel)
        self.assertEqual(self.header(frame).main_room, replacement.value)
        await self.load_world(kernel, frame)
        self.assertEqual(kernel.activities.kernel_get_main_room_atomic(), replacement,
                         'главная — названная кадром, а не первая влитая (более ранняя B)')
        self.assertTrue(kernel.activities.kernel_activity_exists_atomic(earlier))
        self.assertTrue(kernel.is_alive())

    async def test_a_change_of_the_main_room_after_i_is_restored_from_the_p_header(self):
        kernel = self.make_snapshot_kernel()
        first, _ = self.room(kernel)
        earlier, _ = self.room(kernel)
        context = self.context(kernel)
        try:
            i_frame = context.capture_frame()
            with as_module('loader'):
                with kernel.activities.kernel_hold_run_atomic('замена главной'):
                    kernel.activities.kernel_delete_room_long_atomic(first)
                    replacement, _ = self.room(kernel)
            p_frame = context.try_capture_p_frame()
        finally:
            self.release(kernel, context)
        self.assertEqual(self.header(p_frame).main_room, replacement.value)
        await self.load_world(kernel, i_frame, (p_frame.bytes,))
        self.assertEqual(kernel.activities.kernel_get_main_room_atomic(), replacement)

    async def test_the_header_names_the_main_room_even_outside_the_selection(self):
        kernel = self.make_snapshot_kernel()
        main, _ = self.room(kernel)
        other, _ = self.room(kernel)
        frame = self.snapshot_i(kernel, rooms=(other,))
        self.assertEqual(self.header(frame).main_room, main.value)

    async def test_a_main_room_absent_from_the_snapshot_falls_back_to_the_first_poured_root_room(self):
        kernel = self.make_snapshot_kernel()
        self.room(kernel)
        other, _ = self.room(kernel)
        frame = self.snapshot_i(kernel, rooms=(other,))
        await self.load_world(kernel, frame)
        self.assertEqual(kernel.activities.kernel_get_main_room_atomic(), other,
                         'главной снимка среди влитых нет — главная первая влитая комната без эмиттера')
        self.assertTrue(kernel.is_alive(), 'мир из снимка одной комнаты живёт')

    async def test_a_crafted_frame_naming_a_ghost_main_still_gets_a_main(self):
        kernel = self.make_snapshot_kernel()
        room, _ = self.room(kernel)
        frame = self.snapshot_i(kernel)
        world = await self.materialize(kernel, frame)
        world.main_room = 'room_ghost_1992'
        self.set_snapshot(kernel, world)
        self.assertEqual(kernel.activities.kernel_get_main_room_atomic(), room)
