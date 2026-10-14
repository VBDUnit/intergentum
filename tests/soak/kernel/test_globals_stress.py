# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стресс менеджера глобальных переменных (ТЗ 1.8 §1 «гейт»; навык `globals-manager` §12) — только под `--slow`.

Восемь дочерних ядер по восемь потоков и корень со своими потоками гоняют смешанную нагрузку (счётчик,
перезаписи разных размеров с переездами между кластерами, удаления, пачки, снимки); посреди — убийство одного
ребёнка. Итог: счётчик сходится до последнего инкремента живых, каждое значение читается целиком, замки не
залипли (следующие операции проходят), после завершения корня сегменты и файл замков убраны.
"""
import threading

from tests._support import world
from tests.contract.kernel.globals_manager._support import CHILD_DEADLINE, Child, GlobalsContractCase, act

PROCESSES, THREADS, ROUNDS = 8, 8, 400
#: Дедлайн результата ребёнка в стрессе: нагрузка — минуты, но конечна.
STRESS_DEADLINE = 900.0


class GlobalsStressTest(GlobalsContractCase):
    def test_many_processes_and_threads_with_a_kill_in_the_middle(self):
        kernel = self.make_globals_kernel(globals_cluster_bytes=1024 * 1024, globals_max_clusters=256)
        segment = kernel.globals.segment_name
        act(kernel, 'global.var.set', 'soak_counter', 0)
        children = [Child(self, segment, 'soak', f'p{i}_', THREADS, ROUNDS).start() for i in range(PROCESSES)]
        victim = Child(self, segment, 'churn', 'victim_', with_ready=True).start()
        victim.wait_ready()
        errors = []

        def local():
            try:
                for _ in range(ROUNDS):
                    act(kernel, 'global.var.increment', 'soak_counter')
            except BaseException as error:           # поток теста: ошибка — в список
                errors.append(repr(error))
        threads = [threading.Thread(target=local) for _ in range(THREADS)]
        for thread in threads:
            thread.start()
        victim.kill()
        for thread in threads:
            thread.join(STRESS_DEADLINE)
        done = sum(child.result(STRESS_DEADLINE) for child in children)
        self.assertEqual(errors, [])
        self.assertEqual(act(kernel, 'global.var.get', 'soak_counter'), done + THREADS * ROUNDS)
        for name, value in act(kernel, 'global.var.pairs'):
            if name.startswith(('p', 'victim_')) and isinstance(value, str):
                self.assertTrue(set(value) <= {'v', 'x'}, f'{name}: порванное значение')
        base = segment
        kernel.shutdown()
        leftovers = [name for name in world.listdir('/dev/shm') if name.startswith(base)] if world.isdir('/dev/shm') else []
        self.assertEqual(leftovers, [], 'сегменты корня убраны при завершении')
        self.assertFalse([n for n in world.listdir(world.temp_root()) if n.startswith(base) and n.endswith('.locks')])
