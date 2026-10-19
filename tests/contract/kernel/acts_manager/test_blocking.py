# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Блокировка актов (ТЗ `TZ_kernel_act_blocking.md` §2–§4, §7; вердикты 19.10: блокировать можно всё, только видимое
вызывающему, отказ без имени держателя, WARNING «вызов заблокированного акта», блокировка — в своём процессе)."""
from kernel.acts import ACT_RUN_BEFORE, ActBlockedError, ActNotRegisteredError, PRIVATE
from kernel.events import FORM_SYNC
from tests.contract.kernel.acts_manager._support import (ASYNC, CALLS, ActsAsyncContractCase, ActsContractCase, as_module,
                                                         async_echo, echo)

ACT = 'test.thing.read'


def _shadow(value, original):
    CALLS.append('shadow')
    return original(value) * 2


class BlockingTest(ActsContractCase):
    def _blocked_act(self, kernel):
        act = self.register(kernel, ACT, echo)
        with as_module('guard'):
            token = kernel.acts.kernel_block_act_atomic(ACT)
        return act, token

    def test_blocked_act_refuses_before_events_and_body_without_naming_the_holder(self):
        kernel = self.make_acts_kernel()
        act, token = self._blocked_act(kernel)
        seen = []
        with as_module('spy'):
            kernel.events.kernel_subscribe_atomic(ACT_RUN_BEFORE, lambda payload: seen.append(payload.act) and None,
                                                  FORM_SYNC)
        with as_module('user'), self.assertRaises(ActBlockedError) as caught:
            act.run(1)
        text = str(caught.exception)
        self.assertIn(ACT, text)
        self.assertNotIn('guard', text, 'держатель в тексте отказа не называется')
        self.assertEqual(CALLS, [], 'тело не звалось')
        self.assertEqual(seen, [], 'события «перед» не было')
        warnings = self.notifications(kernel, 'acts.blocked_call')
        self.assertEqual(len(warnings), 1)
        self.assertIn('user', warnings[0].payload)
        self.assertNotIn('guard', warnings[0].payload)
        self.assertEqual(kernel.acts.kernel_get_act_blockers_atomic(ACT), ('guard',))

    def test_two_holders_and_two_tokens_of_one_holder(self):
        kernel = self.make_acts_kernel()
        act = self.register(kernel, ACT, echo)
        with as_module('alpha'):
            a1 = kernel.acts.kernel_block_act_atomic(ACT)
            a2 = kernel.acts.kernel_block_act_atomic(ACT)
        with as_module('beta'):
            b = kernel.acts.kernel_block_act_atomic(ACT)
        self.assertEqual(len({a1, a2, b}), 3)
        self.assertEqual(sorted(kernel.acts.kernel_get_act_blockers_atomic(ACT)), ['alpha', 'beta'])
        with as_module('alpha'):
            self.assertTrue(kernel.acts.kernel_unblock_act_atomic(a1))
        with self.assertRaises(ActBlockedError):
            act.run(1)
        self.assertEqual(sorted(kernel.acts.kernel_get_act_blockers_atomic(ACT)), ['alpha', 'beta'])
        with as_module('alpha'):
            self.assertTrue(kernel.acts.kernel_unblock_act_atomic(a2))
        self.assertEqual(kernel.acts.kernel_get_act_blockers_atomic(ACT), ('beta',))
        with self.assertRaises(ActBlockedError):
            act.run(1)
        with as_module('beta'):
            self.assertTrue(kernel.acts.kernel_unblock_act_atomic(b))
        self.assertEqual(kernel.acts.kernel_get_act_blockers_atomic(ACT), ())
        self.assertEqual(act.run(7).value, 7)

    def test_foreign_unknown_and_repeated_tokens_do_not_unblock(self):
        kernel = self.make_acts_kernel()
        act, token = self._blocked_act(kernel)
        with as_module('intruder'):
            self.assertFalse(kernel.acts.kernel_unblock_act_atomic(token), 'чужой жетон')
            self.assertFalse(kernel.acts.kernel_unblock_act_atomic('00' * 16), 'неизвестный жетон')
        with self.assertRaises(ActBlockedError):
            act.run(1)
        with as_module('guard'):
            self.assertTrue(kernel.acts.kernel_unblock_act_atomic(token))
            self.assertFalse(kernel.acts.kernel_unblock_act_atomic(token), 'повторное снятие')
        self.assertEqual(act.run(1).value, 1)

    def test_blockers_of_free_and_unknown_acts(self):
        kernel = self.make_acts_kernel()
        self.register(kernel, ACT, echo)
        self.assertEqual(kernel.acts.kernel_get_act_blockers_atomic(ACT), ())
        with self.assertRaises(ActNotRegisteredError):
            kernel.acts.kernel_get_act_blockers_atomic('test.nothing.read')
        with self.assertRaises(ActNotRegisteredError):
            kernel.acts.kernel_block_act_atomic('test.nothing.read')

    def test_invisible_private_act_cannot_be_blocked(self):
        kernel = self.make_acts_kernel()
        with as_module('owner'):
            act = self.register(kernel, 'owner.secret.read', echo, visibility=PRIVATE)
        with as_module('guard'), self.assertRaises(ActNotRegisteredError):
            kernel.acts.kernel_block_act_atomic('owner.secret.read')
        with as_module('guard'), self.assertRaises(ActNotRegisteredError):
            kernel.acts.kernel_get_act_blockers_atomic('owner.secret.read')
        with as_module('owner'):
            token = kernel.acts.kernel_block_act_atomic('owner.secret.read')      # свой приватный — можно
            with self.assertRaises(ActBlockedError):
                act.run(1)
            self.assertTrue(kernel.acts.kernel_unblock_act_atomic(token))

    def test_kernel_vital_acts_are_blockable_too(self):
        kernel = self.make_acts_kernel()
        act = kernel.acts.kernel_get_act_atomic('sys.pid')
        with as_module('guard'):
            token = kernel.acts.kernel_block_act_atomic('sys.pid')
        with self.assertRaises(ActBlockedError):
            act.run()
        with as_module('guard'):
            kernel.acts.kernel_unblock_act_atomic(token)
        self.assertIsInstance(act.run().value, int)

    def test_block_survives_shadowing_and_unshadowing(self):
        kernel = self.make_acts_kernel()
        act, token = self._blocked_act(kernel)
        with as_module('alpha'):
            kernel.acts.kernel_shadow_act_atomic(ACT, _shadow)
        with self.assertRaises(ActBlockedError):
            act.run(1)
        self.assertEqual(kernel.acts.kernel_get_act_blockers_atomic(ACT), ('guard',))
        with as_module('alpha'):
            kernel.acts.kernel_unshadow_act_atomic(ACT)
        with self.assertRaises(ActBlockedError):
            act.run(1)
        self.assertEqual(CALLS, [])
        # Блокировка, поставленная на затенённый, действует на тело затенителя.
        with as_module('guard'):
            kernel.acts.kernel_unblock_act_atomic(token)
        with as_module('alpha'):
            kernel.acts.kernel_shadow_act_atomic(ACT, _shadow)
        self.assertEqual(act.run(2).value, 4)
        with as_module('guard'):
            kernel.acts.kernel_block_act_atomic(ACT)
        with self.assertRaises(ActBlockedError):
            act.run(2)

    def test_deleting_the_act_drops_its_blocks(self):
        kernel = self.make_acts_kernel()
        with as_module('owner'):
            self.register(kernel, 'owner.thing.read', echo)
        with as_module('guard'):
            token = kernel.acts.kernel_block_act_atomic('owner.thing.read')
        with as_module('owner'):
            kernel.acts.kernel_delete_act_atomic('owner.thing.read')
            fresh = self.register(kernel, 'owner.thing.read', echo)
        self.assertEqual(kernel.acts.kernel_get_act_blockers_atomic('owner.thing.read'), ())
        self.assertEqual(fresh.run(3).value, 3)
        with as_module('guard'):
            self.assertFalse(kernel.acts.kernel_unblock_act_atomic(token), 'жетон умер вместе с актом')

    def test_unblock_all_of_module(self):
        kernel = self.make_acts_kernel()
        self.register(kernel, ACT, echo)
        self.register(kernel, 'test.other.read', echo)
        with as_module('guard'):
            kernel.acts.kernel_block_act_atomic(ACT)
            kernel.acts.kernel_block_act_atomic(ACT)
            kernel.acts.kernel_block_act_atomic('test.other.read')
        with as_module('beta'):
            kernel.acts.kernel_block_act_atomic(ACT)
        self.assertEqual(kernel.acts.kernel_unblock_acts_of_atomic('guard'), 3)
        self.assertEqual(kernel.acts.kernel_get_act_blockers_atomic(ACT), ('beta',))
        self.assertEqual(kernel.acts.kernel_get_act_blockers_atomic('test.other.read'), ())
        self.assertEqual(kernel.acts.kernel_unblock_acts_of_atomic('guard'), 0)

    def test_hot_path_cost_of_a_free_act_is_noise(self):
        """Незаблокированный акт: проверка — одно чтение поля; разница с прежним конвейером не измеряется, поэтому
        порог — абсолютный и щедрый: 20 000 вызовов за время, в которое укладывается и прежний конвейер."""
        from tests._support import world
        kernel = self.make_acts_kernel()
        act = self.register(kernel, ACT, echo)
        with as_module('guard'):
            token = kernel.acts.kernel_block_act_atomic(ACT)
            kernel.acts.kernel_unblock_act_atomic(token)       # словарь держателей создан и пуст — худший случай
        run = act.run
        started = world.perf_counter()
        for i in range(20_000):
            run(i)
        elapsed = world.perf_counter() - started
        self.assertLess(elapsed, 5.0, f'20 000 вызовов свободного акта — {elapsed:.2f} с')


class BlockingAsyncTest(ActsAsyncContractCase):
    async def test_running_execution_is_not_interrupted_and_async_act_refuses(self):
        import asyncio
        kernel = self.make_acts_kernel()
        act = self.register(kernel, 'test.slow.read', async_echo, sync=ASYNC)
        running = asyncio.ensure_future(act.run_async(5))
        await asyncio.sleep(0)
        with as_module('guard'):
            token = kernel.acts.kernel_block_act_atomic('test.slow.read')
        self.assertEqual((await running).value, 5, 'идущее исполнение доигрывает')
        with self.assertRaises(ActBlockedError):
            await act.run_async(6)
        with as_module('guard'):
            kernel.acts.kernel_unblock_act_atomic(token)
        self.assertEqual((await act.run_async(7)).value, 7)
