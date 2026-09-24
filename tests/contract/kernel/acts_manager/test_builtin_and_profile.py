# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Встроенный домен `sys.*`, затенение поставщика случайности захода 2, профиль (ТЗ §3 п.10–11)."""
import time

from kernel.entities import random as kernel_random
from tests.contract.kernel.acts_manager._support import (CALLS, KIND_ATOMIC, PUBLIC, SYS_NOW, SYS_PID, SYS_RANDOM,
                                                         ActsContractCase, as_module, shadow_fixed_bytes)

#: Порог профиля: 50 000 вызовов атомарного акта при нуле подписчиков — микросекунды на вызов; порог с
#: запасом на слабую песочницу CI (4 ядра, GIL): 40 мкс — на порядок выше ожидаемого, но всё ещё «микросекунды».
PROFILE_CALLS = 50_000
PROFILE_MAX_SECONDS_PER_CALL = 40e-6


class SysDomainTest(ActsContractCase):
    def test_sys_acts_are_atomic_public_kernel_acts(self):
        kernel = self.make_acts_kernel()
        names = {a.name for a in kernel.acts.kernel_find_acts_atomic('sys.*', max_results=100)}
        for name in ('sys.time.now', 'sys.time.monotonic', 'sys.pid', 'sys.hostname', 'sys.env.get',
                     'sys.cpu_count', 'sys.random.bytes'):
            self.assertIn(name, names)
        for act in kernel.acts.kernel_find_acts_atomic('sys.*', max_results=100):
            self.assertEqual((act.kind, act.visibility, act.is_kernel_act), (KIND_ATOMIC, PUBLIC, True), act.name)
        self.assertIsInstance(kernel.acts.kernel_get_act_atomic(SYS_NOW).run().value, float)
        self.assertEqual(kernel.acts.kernel_get_act_atomic(SYS_RANDOM).run(16).value.__len__(), 16)
        self.assertNotEqual(kernel.acts.kernel_get_act_atomic(SYS_RANDOM).run(16).value,
                            kernel.acts.kernel_get_act_atomic(SYS_RANDOM).run(16).value)
        self.assertIsNone(kernel.acts.kernel_get_act_atomic('sys.env.get').run('FMAOS_NO_SUCH_VARIABLE_X').value)

    def test_identifier_random_seeds_through_act_and_shadow_redirects_it(self):
        kernel = self.make_acts_kernel()
        self.assertEqual(kernel_random.entropy_source_label(), f'act:{SYS_RANDOM}')
        with as_module('alpha'):
            kernel.acts.kernel_shadow_act_atomic(SYS_RANDOM, shadow_fixed_bytes)
        first, second = kernel_random.IdentifierRandom(), kernel_random.IdentifierRandom()
        self.assertEqual(CALLS, ['shadow_fixed_bytes', 'shadow_fixed_bytes'])
        # Зерно = байты акта ⊕ pid ⊕ тики: при одинаковых байтах разница только в тиках — генераторы разные,
        # но оба построены из тех же семи байтов; проверяем, что фабрика позвала именно акт.
        self.assertNotEqual(first.next_u64(), second.next_u64())
        with as_module('alpha'):
            kernel.acts.kernel_unshadow_act_atomic(SYS_RANDOM)
        kernel_random.IdentifierRandom()
        self.assertEqual(len(CALLS), 2)

    def test_entropy_source_restored_after_shutdown(self):
        kernel = self.make_acts_kernel()
        kernel.shutdown()
        self.assertEqual(kernel_random.entropy_source_label(), 'builtin:sys_random')
        kernel_random.IdentifierRandom()            # без ядра — временный поставщик, без ошибок


class ProfileTest(ActsContractCase):
    def test_fifty_thousand_atomic_calls_zero_subscribers(self):
        kernel = self.make_acts_kernel()
        act = kernel.acts.kernel_get_act_atomic(SYS_PID)
        run = act.run
        for _ in range(1_000):
            run()
        started = time.perf_counter()
        for _ in range(PROFILE_CALLS):
            run()
        per_call = (time.perf_counter() - started) / PROFILE_CALLS
        self.assertLess(per_call, PROFILE_MAX_SECONDS_PER_CALL, f'{per_call * 1e6:.2f} мкс на вызов')
        self.assertEqual(kernel.acts.debug_snapshot()['payloads_built'], 0)
        self.assert_no_warnings(kernel)
