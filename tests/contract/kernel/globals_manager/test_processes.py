# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.8 §3 п.7, 8, 10: владение (переменная ребёнка переживает его смерть — сегменты выделяет только корень);
убийство процесса под нагрузкой — следующий писатель проходит, хранилище цело; пауза — идемпотентна, ребёнок видит
флаг мгновенно; префикс `kernel_` действует и в ребёнке."""
import time

from tests.contract.kernel.globals_manager._support import CLUSTER, Child, GlobalsContractCase, act


class OwnershipTest(GlobalsContractCase):
    def test_variable_created_by_a_child_survives_its_death(self):
        kernel = self.make_globals_kernel()
        big = 'z' * (3 * CLUSTER)                   # толстая: ребёнок просит корень о своём кластере
        Child(self, kernel.globals.segment_name, 'create_and_die', 'orphan', 'value').start().join()
        Child(self, kernel.globals.segment_name, 'create_and_die', 'orphan_fat', big).start().join()
        self.assertEqual(act(kernel, 'global.var.get', 'orphan'), 'value')
        self.assertEqual(act(kernel, 'global.var.get', 'orphan_fat'), big)

    def test_prefix_rule_holds_in_a_child_kernel(self):
        kernel = self.make_globals_kernel()
        verdict = Child(self, kernel.globals.segment_name, 'module_writes_kernel_name').start().result()
        self.assertEqual(verdict, 'refused: GlobalVariableAccessError')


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
        set_at = time.monotonic()
        manager.kernel_pause_world_atomic()
        manager.kernel_pause_world_atomic()                       # идемпотентна
        self.assertIs(act(kernel, 'global.var.get', 'kernel_pause'), True)
        seen_at = watcher.result()
        self.assertIsNotNone(seen_at, 'ребёнок так и не увидел паузу')
        self.assertLess(seen_at - set_at, 5.0, 'физика общего сегмента: видно сразу, без рассылки')
        manager.kernel_resume_world_atomic()
        manager.kernel_resume_world_atomic()
        self.assertIs(act(kernel, 'global.var.get', 'kernel_pause'), False)
