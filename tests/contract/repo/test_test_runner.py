# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Раннер тестов: зависание обнаруживается вовремя (просьба архитектора после 1.14: CI на свободно-поточной
сборке шёл двадцать минут, и зависший тест было бы видно только по таймауту CI через часы).

Каждый тест — под сторожем: не уложился в потолок — имя теста, стеки всех потоков и асинхронных задач в stderr и
выход с кодом 3; имя теста — ещё и в `tests/_out/current_test.txt`. Проверка — подпроцессом: сторож завершает
процесс, в котором стоит."""
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

from tests.base import ROOT, FmaosTestCase

HANGING = textwrap.dedent('''
    import asyncio, sys, unittest
    sys.path.insert(0, {root!r})
    import tests.__main__ as runner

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
        folder = tempfile.mkdtemp(prefix='runner-watchdog-')
        self.addCleanup(shutil.rmtree, folder, True)
        current = os.path.join(folder, 'current_test.txt')               # свой файл: соседний прогон его не тронет
        environment = dict(os.environ, FMAOS_CURRENT_TEST=current)
        started = time.monotonic()
        done = subprocess.run([sys.executable, '-c', HANGING.format(root=ROOT)], capture_output=True, text=True,
                              timeout=60, cwd=ROOT, env=environment)
        self.assertLess(time.monotonic() - started, 30, 'зависание остановлено за секунды, не за минуты')
        self.assertNotEqual(done.returncode, 0)
        self.assertNotIn('сторож не сработал', done.stdout)
        self.assertEqual(done.returncode, 3, 'код зависания отличим от обычного красного прогона')
        self.assertIn('[ЗАВИСАНИЕ] тест __main__.Hang.test_waits_forever', done.stderr, 'имя зависшего теста')
        self.assertIn('Thread 0x', done.stderr, 'стеки всех потоков')
        self.assertIn('test_waits_forever', done.stderr.split('асинхронные задачи')[-1],
                      'стек асинхронной задачи показывает, где тест ждёт')
        with open(current, encoding='utf-8') as stream:
            self.assertIn('test_waits_forever', stream.read())

    def test_timeout_comes_from_the_environment_and_must_be_positive(self):
        import tests.__main__ as runner
        saved = os.environ.get(runner.TIMEOUT_ENV)
        try:
            os.environ[runner.TIMEOUT_ENV] = '45'
            self.assertEqual(runner._timeout(), 45)
            os.environ[runner.TIMEOUT_ENV] = '0'
            with self.assertRaises(ValueError):
                runner._timeout()
            del os.environ[runner.TIMEOUT_ENV]
            self.assertEqual(runner._timeout(), runner.DEFAULT_TEST_TIMEOUT)
        finally:
            if saved is not None:
                os.environ[runner.TIMEOUT_ENV] = saved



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
        import tests.__main__ as runner
        names = [f'tests.contract.m{i // 7}.T.test_{i}' for i in range(50)]
        shards = [[t.id() for t in runner._shard(self._suite(names), k, 3)] for k in (1, 2, 3)]
        flat = [name for shard in shards for name in shard]
        self.assertEqual(sorted(flat), sorted(names), 'вместе — весь набор, без повторов')
        self.assertTrue(all(abs(len(a) - len(b)) <= 1 for a in shards for b in shards), 'поровну по числу')
        heavy = [f'tests.contract.matrix.T.test_part_{i}' for i in range(3)]
        spread = [{t.id() for t in runner._shard(self._suite(heavy), k, 3)} for k in (1, 2, 3)]
        self.assertTrue(all(len(part) == 1 for part in spread), 'соседние части — в разных шардах')

    def test_shard_argument_is_checked(self):
        import tests.__main__ as runner
        self.assertEqual(runner._parse_shard('2/3'), (2, 3))
        for bad in ('0/3', '4/3', '1/0', 'x', '1-3'):
            with self.assertRaises(ValueError):
                runner._parse_shard(bad)


if __name__ == '__main__':
    unittest.main()
