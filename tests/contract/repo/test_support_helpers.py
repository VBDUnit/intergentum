# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, этап 0.3: единый дом помощников тестов (`tests/_support/` и `FmaosHelpers`).

Помощники — оснастка, на которую опираются все новые тесты захода; у каждого — свой контракт: `assert_no_warnings`
падает на WARNING и выше и пропускает перечисленные коды; `race` стартует потоки по одним воротам и поднимает ошибку
потока; `wait_until` возвращает ложь по дедлайну, а не висит; лестница дедлайнов монотонна и укладывается в потолок
раннера; `write_settings` даёт файл, который читает `tomllib`; `process_alive` отвечает актом ядра.
"""
import os
import tomllib

from sync.atomic import Atomic
from tests import __main__ as runner
from tests._support import fixtures, frames, messages, processes, waiting
from tests._support.gates import race
from tests.base import FmaosHelpers
from tests.contract.kernel.kernel_lock_and_context._support import (KernelAsyncContractCase, KernelContractCase,
                                                                     settings)


class HelpersWithoutKernelTest(KernelContractCase):
    def test_tmp_dir_exists_and_is_removed_after_test(self):
        class Probe(FmaosHelpers):
            cleanups = []

            def addCleanup(self, fn, *args, **kwargs):
                self.cleanups.append((fn, args, kwargs))
        probe = Probe()
        path = probe.tmp_dir()
        self.assertTrue(os.path.isdir(path))
        self.assertEqual(len(probe.cleanups), 1)
        fn, args, kwargs = probe.cleanups[0]
        fn(*args, **kwargs)
        self.assertFalse(os.path.exists(path), 'уборка снимает каталог')
        fn(*args, **kwargs)                                                 # повторная уборка — не ошибка

    def test_tmp_dir_prefix_is_honoured(self):
        path = self.tmp_dir(prefix='probe-1992-')
        self.assertTrue(os.path.basename(path).startswith('probe-1992-'))

    def test_deadline_ladder_is_monotone_and_below_runner_timeout(self):
        self.assertLess(waiting.DEADLINE, waiting.CHILD_DEADLINE)
        self.assertLess(waiting.CHILD_DEADLINE, waiting.TREE_DEADLINE)
        self.assertLess(waiting.TREE_DEADLINE, runner.DEFAULT_TEST_TIMEOUT,
                        'самое долгое законное ожидание теста короче потолка сторожа раннера')

    def test_wait_until_returns_false_on_deadline_and_true_when_satisfied(self):
        self.assertFalse(waiting.wait_until(lambda: False, 0.05))
        counter = Atomic(0)
        self.assertTrue(waiting.wait_until(lambda: counter.increment() >= 5, 1.0))

    def test_deadline_sanity_expires(self):
        sanity = waiting.deadline_sanity(0.0)
        self.assertFalse(sanity())
        self.assertTrue(waiting.deadline_sanity(waiting.DEADLINE)())

    def test_race_starts_all_threads_behind_one_gate_and_returns_results_by_index(self):
        started = Atomic(0)
        seen_before_gate = []

        def body(index):
            # Ни один поток не выполняет тело, пока ворота закрыты: счётчик растёт только после `gate.set()`.
            seen_before_gate.append(started.increment())
            return index * 1992

        results = race(9, body)
        self.assertEqual(results, tuple(i * 1992 for i in range(9)))
        self.assertEqual(sorted(seen_before_gate), list(range(9)))

    def test_race_raises_thread_error_in_caller(self):
        def body(index):
            if index == 5:
                raise RuntimeError('поток пять')
            return index
        with self.assertRaisesRegex(RuntimeError, 'поток пять'):
            race(9, body)

    def test_write_settings_is_readable_by_tomllib(self):
        folder = self.tmp_dir()
        path = fixtures.write_settings(folder, kernel_language='en', block_swap_start_bytes=1992, flag=True,
                                       ratio=0.5, nested={'a': 9, 'b': 'c"d'})
        self.assertEqual(os.path.basename(path), 'global_settings.toml')
        with open(path, 'rb') as stream:
            data = tomllib.load(stream)
        self.assertEqual(data, {'kernel_language': 'en', 'block_swap_start_bytes': 1992, 'flag': True,
                                'ratio': 0.5, 'nested': {'a': 9, 'b': 'c"d'}})

    def test_set_dir_requires_existing_group_and_set(self):
        path = fixtures.set_dir('modules_manager', 'zoo')
        self.assertTrue(os.path.isdir(path))
        with self.assertRaises(FileNotFoundError):
            fixtures.set_dir('modules_manager', 'no-such-set-1992')

    def test_token_bytes_are_random_and_sixteen_bytes(self):
        a, b = messages.token_bytes(), messages.token_bytes()
        self.assertEqual((len(a), len(b)), (16, 16))
        self.assertNotEqual(a, b)



class HelpersWithKernelTest(KernelContractCase):
    def quiet_kernel(self):
        """Ядро с каталогом свопа: без него менеджер блоков предупреждает `blocks.swap_disabled` при старте."""
        return self.make_kernel(settings=settings(block_swap_dir=self.tmp_dir()))

    def test_text_builds_message_of_text_chunks(self):
        self.quiet_kernel()
        message = messages.text('раз', 'два')
        self.assertEqual(tuple(c.text for c in message.chunks_non_atomic()), ('раз', 'два'))
        self.assertIsNone(message.author)

    def test_assert_no_warnings_passes_on_silence_and_info(self):
        kernel = self.quiet_kernel()
        kernel.notifications.kernel_notify_atomic('INFO', 'kernel.probe.info', 'тихо')
        self.assert_no_warnings(kernel)

    def test_assert_no_warnings_fails_on_warning_and_passes_when_allowed(self):
        kernel = self.quiet_kernel()
        kernel.notifications.kernel_notify_atomic('WARNING', 'kernel.probe.loud', 'громко')
        with self.assertRaises(AssertionError):
            self.assert_no_warnings(kernel)
        self.assert_no_warnings(kernel, allowed=('kernel.probe.loud',))
        self.assertEqual(len(self.notifications(kernel, code='kernel.probe.loud')), 1)
        self.assertEqual(len(self.notifications(kernel, severity='WARNING')), 1)
        self.assertEqual(self.notifications(kernel, code='kernel.probe.none'), ())

    def test_process_alive_answers_through_kernel_act_and_without_kernel_through_world(self):
        kernel = self.make_kernel()
        self.assertTrue(processes.process_alive(os.getpid(), kernel=kernel))
        self.assertTrue(processes.process_alive(os.getpid()))
        with frames.as_module('tester'):
            self.assertEqual(kernel.acts.kernel_get_act_atomic('sys.process.alive').run(os.getpid()).value, True)

    def test_as_module_puts_module_frame_into_context(self):
        from kernel.action_context import current_module
        with frames.as_module('probe'):
            self.assertEqual(current_module(), 'probe')


class HelpersAsyncTest(KernelAsyncContractCase):
    async def test_within_bounds_a_coroutine(self):
        import asyncio

        async def slow():
            await asyncio.sleep(5)
        with self.assertRaises(asyncio.TimeoutError):
            await waiting.within(slow(), 0.05)
        self.assertEqual(await waiting.within(asyncio.sleep(0, result=1992)), 1992)

    async def test_wait_until_async_keeps_loop_alive(self):
        import asyncio
        flag = []
        asyncio.get_running_loop().call_later(0.02, flag.append, 1)
        self.assertTrue(await waiting.wait_until_async(lambda: bool(flag), 1.0))
        self.assertFalse(await waiting.wait_until_async(lambda: False, 0.05))
