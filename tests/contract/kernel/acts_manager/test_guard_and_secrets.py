# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сторож честности атомарных актов и секретные аргументы (арх 041 §2, §10; ТЗ §3 п.8–9)."""
from kernel.acts import ACT_RUN_BEFORE, SECRET_MASK
from kernel.events import FORM_SYNC, HandlerResult
from tests.contract.kernel.acts_manager._support import (CALLS, KIND_ATOMIC, SEEN, SYS_MONOTONIC, SYS_PID,
                                                         ActsContractCase, as_module, secret_args, see_secret,
                                                         slow_body)


class HonestyGuardTest(ActsContractCase):
    def test_single_exceed_is_silent_n_in_window_warns(self):
        kernel = self.make_acts_kernel(atomic_act_threshold=0.001, atomic_act_lies_count=3,
                                       atomic_act_lies_window=60.0)
        with as_module('alpha'):
            act = self.register(kernel, 'test.thing.count', slow_body, kind=KIND_ATOMIC)
        act.run()
        self.assertEqual(self.notifications(kernel, code='acts.atomic_lies'), ())
        act.run()
        self.assertEqual(self.notifications(kernel, code='acts.atomic_lies'), ())
        act.run()
        lies = self.notifications(kernel, code='acts.atomic_lies', severity='WARNING')
        self.assertEqual(len(lies), 1)
        self.assertIn('test.thing.count', str(lies[0].payload))
        self.assertIn('alpha', str(lies[0].payload))
        self.assert_no_warnings(kernel, allowed=('acts.atomic_lies',))
        self.assertGreaterEqual(len(self.notifications(kernel, code='acts.world_stalled', severity='INFO')), 1)

    def test_clock_act_itself_is_not_measured(self):
        """Порог ничтожен: любой замеренный атомарный акт «лжёт», кроме акта монотонных часов — он не замеряется."""
        kernel = self.make_acts_kernel(atomic_act_threshold=1e-12, atomic_act_lies_count=2)
        clock = kernel.acts.kernel_get_act_atomic(SYS_MONOTONIC)
        for _ in range(10):
            self.assertIsInstance(clock.run().value, float)
        pid = kernel.acts.kernel_get_act_atomic(SYS_PID)
        for _ in range(3):
            pid.run()
        lies = [str(n.payload) for n in self.notifications(kernel, code='acts.atomic_lies')]
        self.assertTrue(any(SYS_PID in text for text in lies))
        self.assertFalse(any(SYS_MONOTONIC in text for text in lies), lies)


class SecretArgumentsTest(ActsContractCase):
    def test_masked_in_payload_real_in_body_not_substitutable(self):
        kernel = self.make_acts_kernel()
        seen = []

        def before(payload):
            seen.append(payload.arguments)
            return HandlerResult.substitute(arguments=('other', 'подмена секрета'))

        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic(ACT_RUN_BEFORE, before, FORM_SYNC)
        with as_module('alpha'):
            act = self.register(kernel, 'test.thing.login', see_secret, arguments=secret_args())
        outcome = act.run('user', 'p@ssw0rd-very-long-secret')
        self.assertEqual(seen, [('user', SECRET_MASK)])
        self.assertIs(seen[0][1], SECRET_MASK)
        self.assertNotIn('p@ssw0rd', repr(SECRET_MASK))
        self.assertNotIn(str(len('p@ssw0rd-very-long-secret')), repr(SECRET_MASK))
        self.assertEqual(SEEN['token'], 'p@ssw0rd-very-long-secret')      # тело получило настоящее
        self.assertEqual(outcome.value, 'other')                            # несекретный подменён
        self.assertEqual(CALLS, ['see_secret'])
        # Запись акта для кадра/трассы — тоже с заглушкой.
        self.assertEqual(act.describe_call(('user', 'p@ssw0rd-very-long-secret')), ('user', SECRET_MASK))
