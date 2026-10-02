# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обёртка (тело ≤ 1 раза, `external_touched`) и карантин с талонами (арх 041 §2.1, §5; ТЗ §3 п.5–6)."""
from kernel.acts import PRIVATE, ActProtocolError, TalonError
from tests.contract.kernel.acts_manager._support import (CALLS, KIND_WRAPPED, ActsContractCase, as_module, echo,
                                                         issue_talon, redeem_talon, revoke_talon)


def _wrapper_calls_once(value, *, call_body, raise_external_touched):
    return call_body(value + 1)


def _wrapper_calls_twice(value, *, call_body, raise_external_touched):
    call_body(value)
    return call_body(value)


def _wrapper_skips_body(value, *, call_body, raise_external_touched):
    return value * 10


def _wrapper_raises_flag(value, *, call_body, raise_external_touched):
    raise_external_touched()
    return value


class WrapperTest(ActsContractCase):
    def test_second_body_call_is_protocol_error(self):
        kernel = self.make_acts_kernel()
        with as_module('alpha'):
            act = self.register(kernel, 'test.thing.read', echo, kind=KIND_WRAPPED, wrapper=_wrapper_calls_twice)
        with self.assertRaises(ActProtocolError) as caught:
            act.run(1)
        self.assertIn('второй', str(caught.exception))
        self.assertEqual(CALLS, ['echo'])

    def test_external_touched_false_true_raised_never_lowered(self):
        kernel = self.make_acts_kernel()
        with as_module('alpha'):
            skip = self.register(kernel, 'test.thing.skip', echo, kind=KIND_WRAPPED, wrapper=_wrapper_skips_body)
            once = self.register(kernel, 'test.thing.once', echo, kind=KIND_WRAPPED, wrapper=_wrapper_calls_once)
            flag = self.register(kernel, 'test.thing.flag', echo, kind=KIND_WRAPPED, wrapper=_wrapper_raises_flag)
            bare = self.register(kernel, 'test.thing.bare', echo)
        skipped = skip.run(2)
        self.assertEqual((skipped.value, skipped.external_touched), (20, False))
        called = once.run(2)
        self.assertEqual((called.value, called.external_touched), (3, True))
        raised = flag.run(2)
        self.assertEqual((raised.value, raised.external_touched), (2, True))
        self.assertTrue(bare.run(1).external_touched)          # голый — всегда истина
        with self.assertRaises(AttributeError):
            raised.external_touched = False                    # сведения неизменяемы: опускания нет
        self.assertEqual(CALLS, ['echo', 'echo'])


class QuarantineTest(ActsContractCase):
    def _acts(self, kernel):
        with as_module('provider'):
            begin = self.register(kernel, 'test.session.begin', issue_talon)
            read = self.register(kernel, 'test.session.read', redeem_talon)
            finish = self.register(kernel, 'test.session.finish', revoke_talon)
        return begin, read, finish

    def test_talon_is_random_and_opaque(self):
        kernel = self.make_acts_kernel()
        begin, read, finish = self._acts(kernel)
        with as_module('caller'):
            talons = [begin.run(f'ресурс {i}').value for i in range(8)]
        self.assertEqual(len(set(talons)), 8)
        for talon in talons:
            self.assertIsInstance(talon, str)
            self.assertGreaterEqual(len(talon), 32)                    # ≥ 128 бит
            self.assertNotIn('ресурс', talon)
        as_ints = [int(t, 16) for t in talons]
        diffs = {b - a for a, b in zip(as_ints, as_ints[1:])}
        self.assertGreater(len(diffs), 1)                              # не последовательные
        with as_module('caller'):
            self.assertEqual(read.run(talons[3]).value, 'ресурс 3')
            self.assertEqual(finish.run(talons[3]).value, 'ресурс 3')
            with self.assertRaises(TalonError):
                read.run(talons[3])                                    # забрано — талон погашен
            with self.assertRaises(TalonError):
                read.run('00' * 16)                                    # выдуманный талон

    def test_foreign_talon_is_refused(self):
        kernel = self.make_acts_kernel()
        begin, read, finish = self._acts(kernel)
        with as_module('caller'):
            talon = begin.run('моё').value
        with as_module('intruder'):
            with self.assertRaises(TalonError):
                read.run(talon)
            with self.assertRaises(TalonError):
                finish.run(talon)
        with as_module('caller'):
            self.assertEqual(read.run(talon).value, 'моё')

    def test_quarantine_gone_after_drop(self):
        kernel = self.make_acts_kernel()
        begin, read, finish = self._acts(kernel)
        self.assertFalse(kernel.acts.has_quarantine('provider'))
        with as_module('caller'):
            talon = begin.run('моё').value
        self.assertTrue(kernel.acts.has_quarantine('provider'))
        kernel.acts.kernel_drop_quarantine_atomic('provider')
        self.assertFalse(kernel.acts.has_quarantine('provider'))
        with as_module('caller'), self.assertRaises(TalonError):
            read.run(talon)                                            # новый пустой карантин талона не знает
        self.assertEqual(len(self.notifications(kernel, code='acts.quarantine_dropped')), 1)


class PrivateActTalonTest(QuarantineTest):
    """Талон приватного акта принадлежит владельцу акта, не инициатору на стеке (заход 1.11а: диагноз по талону
    наблюдения менеджера блоков, выданному при старте и предъявленному при создании чанка-ссылки модулем)."""

    def test_private_act_talon_survives_a_change_of_initiator(self):
        kernel = self.make_acts_kernel()
        with as_module('provider'):
            begin = self.register(kernel, 'test.private.begin', issue_talon, visibility=PRIVATE)
            read = self.register(kernel, 'test.private.read', redeem_talon, visibility=PRIVATE)
            finish = self.register(kernel, 'test.private.finish', revoke_talon, visibility=PRIVATE)
        with as_module('first_initiator'):
            talon = begin.run('ресурс владельца').value
        with as_module('second_initiator'):
            self.assertEqual(read.run(talon).value, 'ресурс владельца', 'приватный акт: талон владельца, не инициатора')
        talon_kernel = begin.run('без инициатора').value
        with as_module('third_initiator'):
            self.assertEqual(finish.run(talon_kernel).value, 'без инициатора')
        with as_module('first_initiator'):
            self.assertEqual(finish.run(talon).value, 'ресурс владельца')
            with self.assertRaises(TalonError):
                read.run(talon)

    def test_public_act_talons_stay_bound_to_the_caller(self):
        kernel = self.make_acts_kernel()
        begin, read, _finish = self._acts(kernel)
        with as_module('caller'):
            talon = begin.run('моё').value
        with as_module('intruder'), self.assertRaises(TalonError):
            read.run(talon)
