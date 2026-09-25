# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стресс менеджера актов (ТЗ 1.5 §1 «гейт»; навык `acts-manager` §14) — только под `--slow`.

Стадо потоков регистрирует, удаляет, ищет и зовёт акты, пока другое стадо крутит талоны карантина: реестр
цел, ни одного исключения, счётчик вызовов сходится.
"""
from sync.atomic import Atomic
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests.contract.kernel.acts_manager._support import (ActsContractCase, as_module, echo, issue_talon,
                                                         redeem_talon, revoke_talon)
from tests.contract.kernel.kernel_lock_and_context._support import settings
from tests.contract.sync._support import QUANTUM, deadline_sanity

REGISTRARS, CALLERS, ROUNDS, CALLS_PER_ROUND = 32, 32, 100, 50
STRESS_DEADLINE = 180.0
STRESS_HOLD_THRESHOLD = 1.0


class ActsStressTest(ActsContractCase):
    def test_registry_churn_under_calls_and_talons(self):
        self._configure_mass()
        kernel = self.make_acts_kernel(long_hold_threshold=STRESS_HOLD_THRESHOLD)
        gate = ManualResetEvent(name='gate')
        calls = Atomic(0)
        errors = []
        with as_module('provider'):
            begin = self.register(kernel, 'stress.session.begin', issue_talon)
            read = self.register(kernel, 'stress.session.read', redeem_talon)
            finish = self.register(kernel, 'stress.session.finish', revoke_talon)

        def registrar(i):
            name = f'stress.thing.op{i:03d}'
            gate.wait(deadline_sanity(STRESS_DEADLINE), QUANTUM)
            with as_module(f'm{i:03d}'):
                for _ in range(ROUNDS):
                    act = kernel.acts.kernel_register_act_atomic(name, echo, ('local',), (), 'sync', 'x')
                    act.run(1)
                    calls.increment()
                    kernel.acts.kernel_find_acts_atomic('stress.thing.*', max_results=8)
                    kernel.acts.kernel_delete_act_atomic(name)
                    try:
                        act.run(1)
                    except Exception as error:
                        if type(error).__name__ != 'ActNotRegisteredError':
                            errors.append(error)
                    else:
                        errors.append(AssertionError('удалённый акт исполнился'))

        def caller(i):
            gate.wait(deadline_sanity(STRESS_DEADLINE), QUANTUM)
            with as_module(f'c{i:03d}'):
                for _ in range(CALLS_PER_ROUND):
                    talon = begin.run(i).value
                    if read.run(talon).value != i:
                        errors.append(AssertionError('чужое значение по талону'))
                    finish.run(talon).value
                    calls.increment()

        threads = [spawn_thread(registrar, sanity=deadline_sanity(STRESS_DEADLINE), name=f'reg-{i}', args=(i,))
                   for i in range(REGISTRARS)]
        threads += [spawn_thread(caller, sanity=deadline_sanity(STRESS_DEADLINE), name=f'call-{i}', args=(i,))
                    for i in range(CALLERS)]
        gate.set()
        for thread in threads:
            thread.join(deadline_sanity(STRESS_DEADLINE), QUANTUM)
        self.assertEqual(errors, [])
        self.assertEqual(calls.get(), REGISTRARS * ROUNDS + CALLERS * CALLS_PER_ROUND)
        self.assertEqual(kernel.acts.kernel_find_acts_atomic('stress.thing.*', max_results=8), ())
        self.assert_no_warnings(kernel)
