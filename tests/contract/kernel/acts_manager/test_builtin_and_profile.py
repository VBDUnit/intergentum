# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Встроенный домен `sys.*`, затенение поставщика случайности захода 2, профиль (ТЗ §3 п.10–11)."""

from kernel import system_acts
from kernel.acts import names as act_names
from kernel.acts.model import KIND_BARE
from kernel.entities import random as kernel_random
from kernel.entities.identifiers import MessageId
from tests._support import world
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
        # Обход процессов машины — ввод-вывод, акт обычный с асинхронным близнецом (ТЗ 1.15ж, пакет 6.10).
        bare = {act_names.PROCESS_LIST_ACT_NAME, act_names.async_twin(act_names.PROCESS_LIST_ACT_NAME)}
        for act in kernel.acts.kernel_find_acts_atomic('sys.*', max_results=100):
            kind = KIND_BARE if act.name in bare else KIND_ATOMIC
            self.assertEqual((act.kind, act.visibility, act.is_kernel_act), (kind, PUBLIC, True), act.name)
        self.assertTrue(bare <= names, names)
        self.assertIsInstance(kernel.acts.kernel_get_act_atomic(SYS_NOW).run().value, float)
        self.assertEqual(kernel.acts.kernel_get_act_atomic(SYS_RANDOM).run(16).value.__len__(), 16)
        self.assertNotEqual(kernel.acts.kernel_get_act_atomic(SYS_RANDOM).run(16).value,
                            kernel.acts.kernel_get_act_atomic(SYS_RANDOM).run(16).value)
        self.assertIsNone(kernel.acts.kernel_get_act_atomic('sys.env.get').run('FMAOS_NO_SUCH_VARIABLE_X').value)

    def test_identifier_random_seeds_through_act_and_shadow_redirects_it(self):
        """Зерно генератора — актами через дверь ядра: затенение акта случайности перенаправляет зерно."""
        kernel = self.make_acts_kernel()
        self.assertTrue(system_acts.is_bound())
        with as_module('alpha'):
            kernel.acts.kernel_shadow_act_atomic(SYS_RANDOM, shadow_fixed_bytes)
        kernel_random.IdentifierRandom()
        self.assertEqual(CALLS, ['shadow_fixed_bytes'])
        with as_module('alpha'):
            kernel.acts.kernel_unshadow_act_atomic(SYS_RANDOM)
        kernel_random.IdentifierRandom()
        self.assertEqual(CALLS, ['shadow_fixed_bytes'])
        self.assertIsInstance(MessageId.generate(), MessageId)

    def test_no_kernel_no_time_no_randomness(self):
        """После завершения ядра дверь закрыта: время и случайность без актов не выдаются."""
        kernel = self.make_acts_kernel()
        kernel.shutdown()
        self.assertFalse(system_acts.is_bound())
        with self.assertRaises(system_acts.KernelActsNotReadyError):
            kernel_random.IdentifierRandom()
        with self.assertRaises(system_acts.KernelActsNotReadyError):
            MessageId.generate()
        self.assertEqual(system_acts.wall_clock_text_or_dash(), '--:--:--.---')


class ProfileTest(ActsContractCase):
    def test_fifty_thousand_atomic_calls_zero_subscribers(self):
        """Профиль рабочего режима `off`: сторожа не зовут акт часов, конвейер — микросекунды на вызов."""
        kernel = self.make_acts_kernel(debug='off')
        act = kernel.acts.kernel_get_act_atomic(SYS_PID)
        run = act.run
        for _ in range(1_000):
            run()
        started = world.perf_counter()
        for _ in range(PROFILE_CALLS):
            run()
        per_call = (world.perf_counter() - started) / PROFILE_CALLS
        self.assertLess(per_call, PROFILE_MAX_SECONDS_PER_CALL, f'{per_call * 1e6:.2f} мкс на вызов')
        self.assertEqual(kernel.acts.debug_snapshot()['payloads_built'], 0)
        self.assert_no_warnings(kernel)
