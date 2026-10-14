# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Записка `design_bootstrap_and_run.md` §2.3–§2.4: Run ядра живёт, пока жива главная корневая комната — первая
созданная в процессе комната без эмиттера (как главный поток процесса ОС). Исчезла и не открыто ни одного удержания —
ядро само заканчивает Run с кодом 0. Удержание «не завершай Run» откладывает конец; комната, созданная без эмиттера
под удержанием, когда главной нет, становится главной (так загрузка снимка заменяет корневую). Корневую никто не
создал — Run сам не кончается: остановку зовёт хозяин."""
from kernel.entities.activity import AgentActivityParams
from tests.contract.kernel.process_rooms._support import (ChannelsAsyncContractCase, as_module, wait_until_async)
from tests._support.waiting import SILENCE


def _root(kernel):
    with as_module('starter'):
        return kernel.activities.kernel_create_agent_room_atomic(None, AgentActivityParams())


class RunLifetimeTest(ChannelsAsyncContractCase):
    async def test_the_first_room_without_emitter_is_the_main_one_and_its_death_ends_run(self):
        kernel, _ = self.make_channels_kernel()
        self.assertIsNone(kernel.activities.kernel_get_main_room_atomic())
        main = _root(kernel)
        second = _root(kernel)
        self.assertEqual(kernel.activities.kernel_get_main_room_atomic(), main)
        kernel.activities.kernel_delete_room_long_atomic(second)
        self.assertFalse(await wait_until_async(lambda: not kernel.is_alive(), seconds=SILENCE),
                         'смерть не главной корневой Run не кончает')
        kernel.activities.kernel_delete_room_long_atomic(main)
        self.assertTrue(await wait_until_async(lambda: not kernel.is_alive()), 'главная исчезла — Run кончился сам')
        self.assertEqual(kernel.exit_code, 0)

    async def test_a_hold_postpones_the_end_and_a_room_created_under_it_becomes_main(self):
        kernel, _ = self.make_channels_kernel()
        main = _root(kernel)
        with as_module('loader'):
            hold = kernel.activities.kernel_hold_run_atomic('замена корневой')
        kernel.activities.kernel_delete_room_long_atomic(main)
        self.assertIsNone(kernel.activities.kernel_get_main_room_atomic())
        self.assertFalse(await wait_until_async(lambda: not kernel.is_alive(), seconds=SILENCE), 'удержание держит Run')
        replacement = _root(kernel)
        self.assertEqual(kernel.activities.kernel_get_main_room_atomic(), replacement, 'новая главная — под удержанием')
        hold.release()
        hold.release()                                         # идемпотентно
        self.assertFalse(await wait_until_async(lambda: not kernel.is_alive(), seconds=SILENCE),
                         'удержание закрыто, главная есть — Run живёт')
        kernel.activities.kernel_delete_room_long_atomic(replacement)
        self.assertTrue(await wait_until_async(lambda: not kernel.is_alive()))

    async def test_closing_the_last_hold_without_a_main_room_ends_run(self):
        kernel, _ = self.make_channels_kernel()
        main = _root(kernel)
        with as_module('loader'):
            with kernel.activities.kernel_hold_run_atomic('загрузка снимка'):
                kernel.activities.kernel_delete_room_long_atomic(main)
                self.assertTrue(kernel.is_alive())
        self.assertTrue(await wait_until_async(lambda: not kernel.is_alive()), 'последнее удержание закрыто, главной нет')

    async def test_without_any_root_room_run_does_not_end_by_itself(self):
        kernel, _ = self.make_channels_kernel()
        with as_module('host'):
            kernel.activities.kernel_hold_run_atomic('ничего').release()
        self.assertFalse(await wait_until_async(lambda: not kernel.is_alive(), seconds=SILENCE),
                         'корневую никто не создал — останавливает хозяин')
