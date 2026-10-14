# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Раннер тестов: зависание обнаруживается вовремя (просьба архитектора после 1.14: CI на свободно-поточной
сборке шёл двадцать минут, и зависший тест было бы видно только по таймауту CI через часы).

Каждый тест — под сторожем: не уложился в потолок — имя теста, стеки всех потоков и асинхронных задач в stderr и
выход с кодом 3; имя теста — ещё и в `tests/_out/current_test.txt`. Проверка — подпроцессом: сторож завершает
процесс, в котором стоит."""
import os
import textwrap
import unittest

from tests._support import world
from tests.base import ROOT, FmaosTestCase

HANGING = textwrap.dedent('''
    import asyncio, sys, unittest
    sys.path.insert(0, {root!r})
    import tests._support.runner as runner

    class Hang(unittest.IsolatedAsyncioTestCase):
        async def test_waits_forever(self):
            await asyncio.Event().wait()

    runner._WatchedResult.timeout = 1
    unittest.TextTestRunner(resultclass=runner._WatchedResult, verbosity=0).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(Hang))
    print('сторож не сработал')
''')


class HangWatchdogTest(FmaosTestCase):
    def test_hanging_test_is_stopped_with_all_stacks_and_its_name(self):
        folder = world.make_temp_dir(prefix='runner-watchdog-')
        self.addCleanup(world.remove_tree, folder, True)
        current = os.path.join(folder, 'current_test.txt')               # свой файл: соседний прогон его не тронет
        environment = world.environ_with(FMAOS_CURRENT_TEST=current)
        started = world.monotonic()
        done = world.run_process([world.PYTHON, '-c', HANGING.format(root=ROOT)], capture_output=True, text=True,
                              timeout=60, cwd=ROOT, env=environment)
        self.assertLess(world.monotonic() - started, 30, 'зависание остановлено за секунды, не за минуты')
        self.assertNotEqual(done.returncode, 0)
        self.assertNotIn('сторож не сработал', done.stdout)
        self.assertEqual(done.returncode, 3, 'код зависания отличим от обычного красного прогона')
        self.assertIn('[ЗАВИСАНИЕ] тест __main__.Hang.test_waits_forever', done.stderr, 'имя зависшего теста')
        self.assertIn('Thread 0x', done.stderr, 'стеки всех потоков')
        self.assertIn('test_waits_forever', done.stderr.split('асинхронные задачи')[-1],
                      'стек асинхронной задачи показывает, где тест ждёт')
        self.assertIn('test_waits_forever', world.read_text(current))

    def test_timeout_comes_from_the_environment_and_must_be_positive(self):
        import tests._support.runner as runner
        with world.env_override(runner.TIMEOUT_ENV, '45'):
            self.assertEqual(runner._timeout(), 45)
        with world.env_override(runner.TIMEOUT_ENV, '0'):
            with self.assertRaises(ValueError):
                runner._timeout()
        with world.env_override(runner.TIMEOUT_ENV, None):
            self.assertEqual(runner._timeout(), runner.DEFAULT_TEST_TIMEOUT)



class ShardTest(FmaosTestCase):
    """`--shard K/N`: CI делит быстрые слои на N параллельных заданий; шарды не пересекаются и вместе дают весь набор,
    соседние по имени тесты (части одного тяжёлого стенда) расходятся по разным шардам."""

    def _suite(self, names):
        suite = unittest.TestSuite()
        for name in names:
            case = unittest.FunctionTestCase(lambda: None, description=name)
            case.id = lambda name=name: name
            suite.addTest(case)
        return suite

    def test_shards_partition_the_suite(self):
        import tests._support.runner as runner
        names = [f'tests.contract.m{i // 7}.T.test_{i}' for i in range(50)]
        shards = [[t.id() for t in runner._shard(self._suite(names), k, 3)] for k in (1, 2, 3)]
        flat = [name for shard in shards for name in shard]
        self.assertEqual(sorted(flat), sorted(names), 'вместе — весь набор, без повторов')
        self.assertTrue(all(abs(len(a) - len(b)) <= 1 for a in shards for b in shards), 'поровну по числу')
        heavy = [f'tests.contract.matrix.T.test_part_{i}' for i in range(3)]
        spread = [{t.id() for t in runner._shard(self._suite(heavy), k, 3)} for k in (1, 2, 3)]
        self.assertTrue(all(len(part) == 1 for part in spread), 'соседние части — в разных шардах')

    def test_shard_argument_is_checked(self):
        import tests._support.runner as runner
        self.assertEqual(runner._parse_shard('2/3'), (2, 3))
        for bad in ('0/3', '4/3', '1/0', 'x', '1-3'):
            with self.assertRaises(ValueError):
                runner._parse_shard(bad)


if __name__ == '__main__':
    unittest.main()


class LayersTest(FmaosTestCase):
    """ТЗ 1.15ж, пакет 5.4 (вердикт 9.3): chaos — быстрый слой, замер с порогами — в медленном."""

    def test_chaos_runs_in_the_fast_run_and_the_layers_do_not_overlap(self):
        from tests._support import runner
        self.assertIn('chaos', runner.FAST_LAYERS)
        self.assertNotIn('chaos', runner.SLOW_LAYERS)
        self.assertEqual(set(runner.FAST_LAYERS) & set(runner.SLOW_LAYERS), set())
        for layer in runner.FAST_LAYERS + runner.SLOW_LAYERS:
            self.assertTrue(world.isdir(os.path.join(runner.TESTS_DIR, layer)), f'слой tests/{layer} существует')

    def test_threshold_measurement_lives_in_the_slow_layer_and_the_fast_one_has_the_functional_version(self):
        from tests._support import runner
        self.assertTrue(world.isfile(os.path.join(runner.TESTS_DIR, 'soak', 'kernel', 'snapshots', 'test_capture_perf.py')),
                        'замер с порогами в миллисекундах — медленный слой')
        self.assertFalse(world.exists(os.path.join(runner.TESTS_DIR, 'stand', 'snapshots', 'test_capture_stand.py')),
                         'в быстром слое замера с порогами нет')
        self.assertTrue(world.isfile(os.path.join(runner.TESTS_DIR, 'stand', 'snapshots', 'test_journal_stand.py')),
                        'в быстром слое — короткая функциональная версия «журнал не копится»')


class NightlyLayerTest(FmaosTestCase):
    """Вердикт архитектора к отчёту 1.15ж, вопрос 14: ночной слой — сверхтяжёлые прогоны на ночь (`--nightly`) со своим
    потолком одного теста; обычные слои — прежний потолок, медленный soak — облегчённые версии, укладывающиеся в него."""

    def test_nightly_is_its_own_layer_and_runs_only_by_its_flag_on_top_of_everything(self):
        from tests._support import runner
        self.assertEqual(runner.NIGHTLY_LAYERS, ('nightly',))
        self.assertEqual(set(runner.NIGHTLY_LAYERS) & set(runner.FAST_LAYERS + runner.SLOW_LAYERS), set())
        self.assertTrue(world.isdir(os.path.join(runner.TESTS_DIR, 'nightly')))
        self.assertEqual(runner.layers_for(slow=False, nightly=False), runner.FAST_LAYERS)
        self.assertEqual(runner.layers_for(slow=True, nightly=False), runner.FAST_LAYERS + runner.SLOW_LAYERS)
        self.assertEqual(runner.layers_for(slow=False, nightly=True),
                         runner.FAST_LAYERS + runner.SLOW_LAYERS + runner.NIGHTLY_LAYERS, 'ночь — это всё и ещё ночной')

    def test_a_nightly_test_gets_the_nightly_ceiling_the_rest_the_common_one(self):
        from tests._support import runner
        self.assertGreater(runner.NIGHTLY_TEST_TIMEOUT, runner.DEFAULT_TEST_TIMEOUT)
        self.assertEqual(runner.timeout_for('tests.nightly.kernel.x.Test.test_y', 120), runner.NIGHTLY_TEST_TIMEOUT)
        self.assertEqual(runner.timeout_for('tests.soak.kernel.x.Test.test_y', 120), 120)
        self.assertEqual(runner.timeout_for('tests.contract.kernel.x.Test.test_y', 45), 45)

    def test_nightly_flag_and_environment(self):
        from tests._support import runner
        self.assertIn('--nightly', runner.USAGE)
        self.assertEqual(runner.NIGHTLY_ENV, 'FMAOS_TESTS_NIGHTLY')
