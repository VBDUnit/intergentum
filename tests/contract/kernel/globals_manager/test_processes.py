# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.8 §3 п.7, 8, 10: владение (переменная ребёнка переживает его смерть — сегменты выделяет только корень);
убийство процесса под нагрузкой — следующий писатель проходит, хранилище цело; пауза — идемпотентна, ребёнок видит
флаг мгновенно; префикс `kernel_` действует и в ребёнке."""

from tests._support import world
from tests.contract.kernel.globals_manager._support import CLUSTER, Child, GlobalsContractCase, act


class OwnershipTest(GlobalsContractCase):
    def test_variable_created_by_a_child_survives_its_death(self):
        kernel = self.make_globals_kernel()
        Child(self, kernel.globals.segment_name, 'create_and_die', 'orphan', 'value').start().join()
        self.assertEqual(act(kernel, 'global.var.get', 'orphan'), 'value')

    def test_child_without_a_channel_up_gets_an_honest_refusal_for_a_fat_piece(self):
        """Заявка на толстый кусок едет корню рассылкой (ТЗ 1.14 §1 п.18): ребёнку, подключённому к сегменту по имени
        без канала к родителю, доставить её некому — честный отказ, не вечное ожидание. Толстая переменная ребёнка
        процессной комнаты — стенд `tests/stand/process_rooms/`."""
        kernel = self.make_globals_kernel()
        big = [chr(97 + i) * 30_000 for i in range(7)]                   # толстая (~210 КиБ): нужен свой кластер
        verdict = Child(self, kernel.globals.segment_name, 'try_set', 'orphan_fat', big).start().result()
        self.assertEqual(verdict, 'GlobalStoreStateError')

    def test_prefix_rule_holds_in_a_child_kernel(self):
        kernel = self.make_globals_kernel()
        verdict = Child(self, kernel.globals.segment_name, 'module_writes_kernel_name').start().result()
        self.assertEqual(verdict, 'refused: GlobalVariableAccessError')


class ChildEnvironmentTest(GlobalsContractCase):
    def test_child_with_another_tmpdir_still_finds_the_lock_file(self):
        """Путь файла замков ребёнок берёт из шапки сегмента, а не из своего `TMPDIR` (окружения могут различаться)."""
        kernel = self.make_globals_kernel()
        other = self.tmp_dir()
        with world.env_override('TMPDIR', other):
            child = Child(self, kernel.globals.segment_name, 'set_get', 'from_other_tmp', 42).start()
        self.assertEqual(child.result(), 42)
        self.assertEqual(act(kernel, 'global.var.get', 'from_other_tmp'), 42)


class ChildExhaustionTest(GlobalsContractCase):
    def test_child_gets_an_error_when_the_root_cannot_grow_the_pool(self):
        kernel = self.make_globals_kernel(globals_max_clusters=4, globals_min_free_clusters=1,
                                          globals_max_free_clusters=1)
        verdict = Child(self, kernel.globals.segment_name, 'fill_until_full').start().result()
        self.assertEqual(verdict, 'GlobalStoreFullError')


class KilledUnderLoadTest(GlobalsContractCase):
    def test_killing_a_writer_mid_churn_leaves_the_store_usable_and_whole(self):
        kernel = self.make_globals_kernel()
        for round_no in range(3):
            child = Child(self, kernel.globals.segment_name, 'churn', f'c{round_no}_', with_ready=True)
            child.start().wait_ready()
            child.kill()
            # Следующий писатель проходит; каждая уцелевшая переменная читается целиком (старое или новое).
            act(kernel, 'global.var.set', 'after', round_no)
            self.assertEqual(act(kernel, 'global.var.get', 'after'), round_no)
            for name, value in act(kernel, 'global.var.pairs'):
                if name.startswith(f'c{round_no}_'):
                    self.assertEqual(set(value), {'x'}, f'{name}: значение порвано')
            for name in act(kernel, 'global.var.keys'):
                act(kernel, 'global.var.set', name, 'rewritten')     # все пути записи живы после убийства
        self.assertEqual({v for _, v in act(kernel, 'global.var.pairs')}, {'rewritten'})


class PauseTest(GlobalsContractCase):
    def test_pause_is_idempotent_and_children_see_it_instantly(self):
        kernel = self.make_globals_kernel()
        watcher = Child(self, kernel.globals.segment_name, 'watch_pause', with_ready=True)
        watcher.start().wait_ready()
        manager = kernel.globals
        self.assertEqual(act(kernel, 'global.var.try_get', 'kernel_pause'), (True, False), 'флаг есть с порога: снят')
        set_at = world.monotonic()
        manager.kernel_pause_world_atomic()
        manager.kernel_pause_world_atomic()                       # идемпотентна
        self.assertIs(act(kernel, 'global.var.get', 'kernel_pause'), True)
        seen_at = watcher.result()
        self.assertIsNotNone(seen_at, 'ребёнок так и не увидел паузу')
        self.assertLess(seen_at - set_at, 5.0, 'физика общего сегмента: видно сразу, без рассылки')
        manager.kernel_resume_world_atomic()
        manager.kernel_resume_world_atomic()
        self.assertIs(act(kernel, 'global.var.get', 'kernel_pause'), False)


class MirrorGenerationAcrossProcessesTest(GlobalsContractCase):
    """ТЗ 1.15ж, пакет 6.6: поколение зеркала — в сегменте, не в процессе: писатели двух процессов растят один
    счётчик межпроцессным замком, без потерь и повторов (каждое изменение — ровно +1)."""

    def test_writers_of_two_processes_share_one_counter_without_losses(self):
        """Ребёнок пишет обычное хранилище, корень — ядерное: замки переменных у них разные, общий у них только
        замок поколения — без него прибавления терялись бы."""
        kernel = self.make_globals_kernel()
        before = kernel.globals.mirror_snapshot()[1]
        child = Child(self, kernel.globals.segment_name, 'increment', 'gen_shared', 4, 500).start()
        for value in range(2000):
            act(kernel, 'global.var.kernel_set', 'kernel_gen_root', value)
        self.assertEqual(child.result(), 2000)
        self.assertEqual(act(kernel, 'global.var.get', 'gen_shared'), 2000)
        self.assertEqual(kernel.globals.mirror_snapshot()[1] - before, 4000, 'каждое изменение — ровно одно поколение')
