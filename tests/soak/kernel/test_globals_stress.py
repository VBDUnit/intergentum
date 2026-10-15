# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стресс менеджера глобальных переменных (ТЗ 1.8 §1 «гейт»; навык `globals-manager` §12) — только под `--slow`.

Восемь дочерних ядер по восемь потоков и корень со своими потоками гоняют смешанную нагрузку (счётчик,
перезаписи разных размеров с переездами между кластерами, удаления, пачки, снимки); посреди — убийство одного
ребёнка. Итог: счётчик сходится до последнего инкремента живых, каждое значение читается целиком, замки не
залипли (следующие операции проходят), после завершения корня сегменты и файл замков убраны.

Объём — под общий потолок теста 120 с (вердикт архитектора к отчёту 1.15ж, вопрос 14): 400 раундов шли 120,7 с без
нагрузки и обрывали сторожем каждый медленный и ночной прогон (найдено ночным прогоном 1.15з); здесь 50 раундов,
полный и сверхполный объём — в ночном слое (`tests/nightly/kernel/test_globals_stress_night.py`). 150 раундов (около
63 с на 3.11) на свободно-поточной сборке шли 192–197 с и обрывали медленный слой гейта 1.16 на 3.13t: межпроцессный
мьютекс опрашивает байт файла замков лестницей спина, а без GIL опрашивающих потоков одновременно больше (раунд
0,26 с против 0,14 с). 50 раундов — 60 с на 3.13t и 22 с на 3.11 при полном составе процессов.
"""
import threading

from tests._support import world
from tests.contract.kernel.globals_manager._support import CHILD_DEADLINE, Child, GlobalsContractCase, act

PROCESSES, THREADS, ROUNDS = 8, 8, 50
#: Дедлайн результата ребёнка в стрессе: нагрузка — минуты, но конечна.
STRESS_DEADLINE = 900.0


class GlobalsStressTest(GlobalsContractCase):
    def test_many_processes_and_threads_with_a_kill_in_the_middle(self):
        self.stress(ROUNDS, STRESS_DEADLINE)

    def stress(self, rounds, deadline):
        kernel = self.make_globals_kernel(globals_cluster_bytes=1024 * 1024, globals_max_clusters=256)
        segment = kernel.globals.segment_name
        act(kernel, 'global.var.set', 'soak_counter', 0)
        children = [Child(self, segment, 'soak', f'p{i}_', THREADS, rounds).start() for i in range(PROCESSES)]
        victim = Child(self, segment, 'churn', 'victim_', with_ready=True).start()
        victim.wait_ready()
        errors = []

        def local():
            try:
                for _ in range(rounds):
                    act(kernel, 'global.var.increment', 'soak_counter')
            except BaseException as error:           # поток теста: ошибка — в список
                errors.append(repr(error))
        threads = [threading.Thread(target=local) for _ in range(THREADS)]
        for thread in threads:
            thread.start()
        victim.kill()
        for thread in threads:
            thread.join(deadline)
        done = sum(child.result(deadline) for child in children)
        self.assertEqual(errors, [])
        self.assertEqual(act(kernel, 'global.var.get', 'soak_counter'), done + THREADS * rounds)
        for name, value in act(kernel, 'global.var.pairs'):
            if name.startswith(('p', 'victim_')) and isinstance(value, str):
                self.assertTrue(set(value) <= {'v', 'x'}, f'{name}: порванное значение')
        base = segment
        kernel.shutdown()
        leftovers = [name for name in world.listdir('/dev/shm') if name.startswith(base)] if world.isdir('/dev/shm') else []
        self.assertEqual(leftovers, [], 'сегменты корня убраны при завершении')
        self.assertFalse([n for n in world.listdir(world.temp_root()) if n.startswith(base) and n.endswith('.locks')])
