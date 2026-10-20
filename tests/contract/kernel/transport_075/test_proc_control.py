# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Управление произвольным процессом по ручке «pid + жетон старта» (ТЗ `TZ_kernel_proc_control`; письмо №4 пачки A
сессии модулей, вердикты 20.10 В1–В4): снятие мягкое и жёсткое, приоритет, привязка к ядрам, командная строка в
перечне. Процессы — чужие для ядра (запущены тестом, не `proc.spawn`): талона у ядра нет, только ручка."""
import unittest

from kernel.acts import names as act_names
from kernel.acts import results
from kernel.acts.model import KIND_BARE
from tests._support import world
from tests.contract.kernel.transport_075._support import TransportAsyncContractCase, TransportContractCase, as_module
from tests.contract.sync._support import DEADLINE

SLEEPER = [world.PYTHON, '-c', 'import time; time.sleep(60)', 'marker-1992']
SIGTERM = 15
SIGKILL = 9


class _ForeignProcess:
    def setUp(self):
        super().setUp()
        self.kernel = self.make_transport_kernel()
        self.child = world.start_process(SLEEPER)
        self.addCleanup(self._reap)

    def _reap(self):
        if self.child.poll() is None:
            self.child.kill()
        self.child.wait(DEADLINE)

    def act(self, name, *args):
        with as_module('process_manager'):
            return self.kernel.acts.kernel_get_act_atomic(name).run(*args).value

    def handle(self):
        token = self.act(act_names.PROCESS_START_TOKEN_ACT_NAME, self.child.pid)
        self.assertIsNotNone(token)
        return self.child.pid, token


class TerminateTest(_ForeignProcess, TransportContractCase):
    def test_soft_and_hard(self):
        pid, token = self.handle()
        self.assertTrue(self.act(act_names.PROC_TERMINATE_ACT_NAME, pid, token))
        self.assertEqual(self.child.wait(DEADLINE), -SIGTERM)
        self.child = world.start_process(SLEEPER)
        pid, token = self.handle()
        self.assertTrue(self.act(act_names.PROC_TERMINATE_ACT_NAME, pid, token, True))
        self.assertEqual(self.child.wait(DEADLINE), -SIGKILL)

    def test_stale_handle_is_false_and_the_process_lives(self):
        pid, token = self.handle()
        self.assertFalse(self.act(act_names.PROC_TERMINATE_ACT_NAME, pid, token + 1, True),
                         'чужой жетон — ручка устарела: ответ «процесса нет», не убийство')
        self.assertIsNone(self.child.poll())

    def test_dead_process_is_false(self):
        pid, token = self.handle()
        self.child.kill()
        self.child.wait(DEADLINE)
        self.assertFalse(self.act(act_names.PROC_TERMINATE_ACT_NAME, pid, token))

    def test_arguments_are_checked(self):
        pid, token = self.handle()
        for args in (('1992', token), (pid, None), (pid, token, 'да')):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.act(act_names.PROC_TERMINATE_ACT_NAME, *args)


@unittest.skipIf(world.PLATFORM == 'win32', 'nice — POSIX')
class PriorityTest(_ForeignProcess, TransportContractCase):
    def test_lower_priority_is_visible(self):
        pid, token = self.handle()
        self.assertTrue(self.act(act_names.PROC_PRIORITY_ACT_NAME, pid, token, results.PRIORITY_BELOW_NORMAL))
        self.assertEqual(world.process_nice(pid), 10)
        self.assertTrue(self.act(act_names.PROC_PRIORITY_ACT_NAME, pid, token, results.PRIORITY_IDLE))
        self.assertEqual(world.process_nice(pid), 19)

    def test_unknown_level_and_stale_handle(self):
        pid, token = self.handle()
        with self.assertRaises(ValueError):
            self.act(act_names.PROC_PRIORITY_ACT_NAME, pid, token, 'turbo')
        self.assertFalse(self.act(act_names.PROC_PRIORITY_ACT_NAME, pid, token + 1, results.PRIORITY_IDLE))
        self.assertEqual(world.process_nice(pid), 0)

    def test_levels_are_named(self):
        self.assertEqual(results.PRIORITY_LEVELS, ('idle', 'below_normal', 'normal', 'above_normal', 'high'))


@unittest.skipUnless(world.PLATFORM.startswith('linux'), 'проверка привязки через sched_getaffinity — Linux')
class AffinityTest(_ForeignProcess, TransportContractCase):
    def test_bind_to_one_core_is_visible(self):
        pid, token = self.handle()
        core = min(world.process_affinity(pid))
        self.assertTrue(self.act(act_names.PROC_AFFINITY_ACT_NAME, pid, token, [core]))
        self.assertEqual(world.process_affinity(pid), {core})

    def test_bad_cores_and_stale_handle(self):
        pid, token = self.handle()
        for cpus in ([], [-1], ['0'], 'abc'):
            with self.subTest(cpus=cpus), self.assertRaises(ValueError):
                self.act(act_names.PROC_AFFINITY_ACT_NAME, pid, token, cpus)
        before = world.process_affinity(pid)
        self.assertFalse(self.act(act_names.PROC_AFFINITY_ACT_NAME, pid, token + 1, [min(before)]))
        self.assertEqual(world.process_affinity(pid), before)


class CommandLineTest(_ForeignProcess, TransportContractCase):
    def test_command_line_is_on_request(self):
        plain = {item.pid: item for item in self.act(act_names.PROCESS_LIST_ACT_NAME, ())}
        self.assertIsNone(plain[self.child.pid].command_line)
        wanted = {item.pid: item for item in self.act(act_names.PROCESS_LIST_ACT_NAME, ('command_line',))}
        line = wanted[self.child.pid].command_line
        if world.PLATFORM.startswith('linux'):
            self.assertEqual(line[-1], 'marker-1992')
            self.assertIsInstance(line, list)


class RegistrationTest(_ForeignProcess, TransportAsyncContractCase):
    def test_shape(self):
        acts = self.kernel.acts
        expected = {act_names.PROC_TERMINATE_ACT_NAME: ('process', 'local', 'irreversible'),
                    act_names.PROC_PRIORITY_ACT_NAME: ('process', 'local'),
                    act_names.PROC_AFFINITY_ACT_NAME: ('process', 'local')}
        for name, categories in expected.items():
            for variant in (name, act_names.async_twin(name)):
                with self.subTest(act=variant):
                    act = acts.kernel_get_act_atomic(variant)
                    self.assertEqual(act.kind, KIND_BARE)
                    self.assertEqual(tuple(act.categories), categories)

    async def test_async_twin(self):
        pid, token = self.handle()
        with as_module('process_manager'):
            act = self.kernel.acts.kernel_get_act_atomic(act_names.async_twin(act_names.PROC_TERMINATE_ACT_NAME))
            self.assertTrue((await act.run_async(pid, token, True)).value)
        self.assertEqual(self.child.wait(DEADLINE), -SIGKILL)
