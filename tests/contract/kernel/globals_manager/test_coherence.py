# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.8 §3 п.3–5: «старое или новое» под N читателями (в процессе и через процессы); Interlocked сходится из
N потоков × 8 процессов; `compare_exchange` меняет только при равенстве; `read_batch` — согласованный снимок,
встречные пачки из разных кластеров — без дедлока (замки кластеров по возрастанию номеров)."""
import threading

from tests.contract.kernel.globals_manager._support import CHILD_DEADLINE, CLUSTER, Child, GlobalsContractCase, act

#: Размер «большой коллекции» писателя: 5 000 чисел — килобайты в 078, копия заметно дольше слова (смесь версий была
#: бы видна), а разбор под GIL не превращает тест в минуты.
BIG = 5_000


def _run_threads(test, workers):
    errors = []

    def guarded(fn):
        def run():
            try:
                fn()
            except BaseException as error:            # поток теста: ошибка — в список, ассерт в главном потоке
                errors.append(repr(error))
        return run
    threads = [threading.Thread(target=guarded(fn)) for fn in workers]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(CHILD_DEADLINE)
        test.assertFalse(thread.is_alive(), 'поток теста завис')
    test.assertEqual(errors, [])


class OldOrNewTest(GlobalsContractCase):
    def _reader(self, kernel, stop, mixed, reads, first_read=None):
        def read():
            while not stop.is_set():
                found, value = act(kernel, 'global.var.try_get', 'big')
                if not found:
                    continue
                reads.append(1)
                if first_read is not None:
                    first_read.set()
                if len(value) != BIG or len(set(value)) != 1:
                    mixed.append((len(value), sorted(set(value))[:5]))
        return read

    def test_readers_never_see_a_mix_within_the_process(self):
        kernel = self.make_globals_kernel(globals_cluster_bytes=4 * CLUSTER)
        stop = threading.Event()
        first_read = threading.Event()
        mixed, reads = [], []

        def write():
            try:
                act(kernel, 'global.var.set', 'big', [1] * BIG)
                # Пересечение с читателями — условие теста, а не удача расписания: без этой точки писатель на
                # занятом раннере успевал все записи раньше старта читателей (CI 3.11: ни одного чтения).
                if not first_read.wait(CHILD_DEADLINE):
                    raise AssertionError('ни один читатель не прочёл первую версию')
                for version in range(2, 30):
                    act(kernel, 'global.var.set', 'big', [version] * BIG)
            finally:
                stop.set()
        _run_threads(self, [write] + [self._reader(kernel, stop, mixed, reads, first_read) for _ in range(6)])
        self.assertEqual(mixed, [], 'читатель увидел смесь версий')
        self.assertGreater(len(reads), 0)

    def test_readers_never_see_a_mix_when_the_writer_is_another_process(self):
        kernel = self.make_globals_kernel(globals_cluster_bytes=4 * CLUSTER)
        writer = Child(self, kernel.globals.segment_name, 'write_versions', 'big', BIG, 'stop', with_ready=True)
        writer.start().wait_ready()
        stop = threading.Event()
        mixed, reads = [], []
        readers = [self._reader(kernel, stop, mixed, reads) for _ in range(8)]

        def enough():
            while len(reads) < 100 and not mixed:
                pass
            act(kernel, 'global.var.set', 'stop', True)
            stop.set()
        _run_threads(self, readers + [enough])
        versions = writer.result()
        self.assertEqual(mixed, [])
        self.assertGreater(versions, 3)


class InterlockedTest(GlobalsContractCase):
    def test_increment_from_threads_and_eight_processes_converges(self):
        kernel = self.make_globals_kernel()
        act(kernel, 'global.var.set', 'counter', 0)
        children = [Child(self, kernel.globals.segment_name, 'increment', 'counter', 4, 100).start() for _ in range(8)]
        run = kernel.acts.kernel_get_act_atomic('global.var.increment').run
        _run_threads(self, [lambda: [run('counter') for _ in range(250)] for _ in range(8)])
        done = sum(child.result() for child in children)
        self.assertEqual(done, 8 * 4 * 100)
        self.assertEqual(act(kernel, 'global.var.get', 'counter'), done + 8 * 250)

    def test_compare_exchange_elects_exactly_one_winner(self):
        kernel = self.make_globals_kernel()
        act(kernel, 'global.var.set', 'owner', None)
        winners = []

        def contend(me):
            def run():
                if act(kernel, 'global.var.compare_exchange', 'owner', None, me) is None:
                    winners.append(me)
            return run
        _run_threads(self, [contend(f't{i}') for i in range(16)])
        self.assertEqual(len(winners), 1, 'compare_exchange: ровно один победитель')
        self.assertEqual(act(kernel, 'global.var.get', 'owner'), winners[0])


class ReadBatchTest(GlobalsContractCase):
    def test_batch_is_a_consistent_snapshot_across_clusters_and_opposite_batches_do_not_deadlock(self):
        kernel = self.make_globals_kernel()
        pad = 'p' * (CLUSTER // 2)                   # две переменные по полкластера — в разных кластерах
        act(kernel, 'global.var.set', 'a', (0, pad))
        act(kernel, 'global.var.set', 'b', (0, pad))
        clusters = self.snapshot(kernel)['placement']
        self.assertNotEqual(clusters['a'][0], clusters['b'][0], 'предпосылка: a и b в разных кластерах')
        stop = threading.Event()
        broken = []

        def write():
            try:
                for i in range(1, 120):
                    act(kernel, 'global.var.set', 'a', (i, pad))     # сначала a, потом b: в любой миг b ≤ a ≤ b+1
                    act(kernel, 'global.var.set', 'b', (i, pad))
            finally:
                stop.set()

        def batch(names):
            def run():
                while not stop.is_set():
                    got = dict(zip(names, act(kernel, 'global.var.read_batch', names)))
                    a, b = got['a'][1][0], got['b'][1][0]
                    if not b <= a <= b + 1:
                        broken.append((a, b))
            return run
        _run_threads(self, [write] + [batch(('a', 'b')), batch(('b', 'a'))] * 3)
        self.assertEqual(broken, [], 'снимок пачки не согласован')
