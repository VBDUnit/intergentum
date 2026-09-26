# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Unit-тесты захода 1.5: граница (измерение, клон), модель, настройки сторожа и лимитов, сторож честности."""
from decimal import Decimal
from fractions import Fraction

from kernel.acts import ActArgument, ActOutcome, ActProtocolError, SECRET_MASK
from kernel.acts.boundary import MAX_NUMBER_BYTES, clone, measure, pass_boundary
from kernel.acts.guard import HonestyGuard
from kernel.settings import KernelSettings
from tests.base import FmaosTestCase


class MeasureTest(FmaosTestCase):
    def test_counts_objects_and_payload_bytes(self):
        self.assertEqual(measure(None, 10, 10, where='t'), (1, 1))
        self.assertEqual(measure(b'abc', 10, 10, where='t'), (1, 3))
        self.assertEqual(measure('абв', 10, 10, where='t'), (1, 3))
        self.assertEqual(measure([1, 'ab', b'xyz'], 10, 100, where='t'), (4, 1 + 2 + 3))
        self.assertEqual(measure({'k': (1, 2)}, 10, 100, where='t'), (5, 1 + 1 + 1))
        shared = [1]
        self.assertEqual(measure([shared, shared], 10, 100, where='t')[0], 4)      # общий контейнер — один раз
        node = []
        node.append(node)
        self.assertEqual(measure(node, 10, 100, where='t'), (2, 0))

    def test_limits_and_types(self):
        with self.assertRaises(ActProtocolError):
            measure([0] * 11, 10, 100, where='t')
        with self.assertRaises(ActProtocolError):
            measure(b'x' * 11, 100, 10, where='t')
        with self.assertRaises(ActProtocolError):
            measure(1 << (8 * MAX_NUMBER_BYTES + 8), 10, 10**6, where='t')
        for bad in (object(), bytearray(), frozenset(), 1j, {'k': object()}, [(object(),)]):
            with self.assertRaises(ActProtocolError, msg=repr(bad)):
                measure(bad, 100, 100, where='t')
        for good in (True, 1.5, Decimal('1.5'), Fraction(1, 2), {1: {2: [3, (4, {5})]}}):
            measure(good, 100, 100, where='t')


class CloneTest(FmaosTestCase):
    def test_topology_cycles_and_readonly_copies(self):
        shared = [1, 2]
        value = {'a': shared, 'b': shared, 't': (shared, 'text', b'blob'), 's': {1, 2}}
        out = clone(value)
        self.assertEqual(out, value)
        self.assertIsNot(out, value)
        self.assertIs(out['a'], out['b'])
        self.assertIs(out['a'], out['t'][0])
        self.assertIsNot(out['a'], shared)
        self.assertIsNot(out['t'][2], value['t'][2])
        self.assertIsNot(out['t'][1], value['t'][1])
        node = []
        node.append(node)
        cloned = clone(node)
        self.assertIs(cloned[0], cloned)
        self.assertIsNot(cloned, node)
        self.assertEqual(clone(''), '')
        self.assertIs(clone(None), None)
        self.assertEqual(pass_boundary((1, 'a', b'b'), 10, 10, where='t'), (1, 'a', b'b'))
        self.assertEqual(pass_boundary(([1], {'k': 'v'}), 10, 10, where='t'), ([1], {'k': 'v'}))
        with self.assertRaises(ActProtocolError):
            pass_boundary((object(),), 10, 10, where='t')


class ModelTest(FmaosTestCase):
    def test_secret_mask_and_outcome_are_opaque_and_frozen(self):
        self.assertEqual(repr(SECRET_MASK), '<secret>')
        outcome = ActOutcome('v', True)
        with self.assertRaises(AttributeError):
            outcome.value = 'w'
        self.assertEqual((outcome.substituted_by, outcome.duration, outcome.tasks), ((), 0.0, ()))
        self.assertEqual(ActArgument('token', secret=True).kind, 'any')


class SettingsTest(FmaosTestCase):
    def test_defaults_and_validation(self):
        s = KernelSettings()
        self.assertEqual((s.atomic_act_threshold, s.atomic_act_lies_count, s.atomic_act_lies_window),
                         (0.3, 3, 60.0))
        self.assertEqual((s.act_max_objects, s.act_max_bytes), (10**6, 10**12))
        for bad in (dict(atomic_act_threshold=0), dict(atomic_act_lies_count=0), dict(atomic_act_lies_count=True),
                    dict(atomic_act_lies_window=-1), dict(act_max_objects=0), dict(act_max_bytes='много')):
            with self.assertRaises(ValueError, msg=bad):
                KernelSettings(**bad)


class _Act:
    def __init__(self, name):
        self.name = name
        self.owner = 'kernel'


class GuardTest(FmaosTestCase):
    def test_window_counting(self):
        notes = []
        guard = HonestyGuard(0.1, 3, 10.0, lambda severity, code, text: notes.append((severity, code)))
        act = _Act('a.b')
        self.assertFalse(guard.record(act, 0.05, 100.0))
        self.assertTrue(guard.record(act, 0.5, 100.0))
        self.assertTrue(guard.record(act, 0.5, 101.0))
        self.assertEqual([c for _, c in notes], ['acts.world_stalled'])
        self.assertTrue(guard.record(act, 0.5, 120.0))       # окно уехало: старые превышения не считаются
        self.assertEqual([c for _, c in notes], ['acts.world_stalled', 'acts.world_stalled'])
        guard.record(act, 0.5, 121.0)
        guard.record(act, 0.5, 122.0)
        self.assertEqual(notes[-1], ('WARNING', 'acts.atomic_lies'))
        guard.record(act, 0.5, 123.0)                        # счётчик сброшен после предупреждения
        self.assertEqual(sum(1 for _, c in notes if c == 'acts.atomic_lies'), 1)


class BoundaryTimeTest(FmaosTestCase):
    def test_datetime_and_timedelta_cross_the_boundary_as_new_equal_objects(self):
        """Вердикт архитектора (вопрос 3 отчёта 1.8): время — скаляр границы; клон — новый равный объект."""
        import datetime
        from kernel.acts.boundary import pass_boundary
        moment = datetime.datetime(2026, 9, 26, 12, 0, 0, 7, tzinfo=datetime.timezone.utc)
        span = datetime.timedelta(days=2, microseconds=5)
        out = pass_boundary(([moment], {'span': span}), 10 ** 6, 10 ** 12, where='тест')
        self.assertEqual(out, ([moment], {'span': span}))
        self.assertIsNot(out[0][0], moment)
        self.assertIsNot(out[1]['span'], span)
