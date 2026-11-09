# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.8 §3 п.1–2 и поверхность API: префикс `kernel_` (регистронезависимо) — модулю запись запрещена, чтение
разрешено, ядру и `kernel_set_global_variable_atomic` — можно; ограничения значений концепта 040 — отказ на записи;
имена — casefold; семантика `try_get`/`delete`/`keys`/`pairs`/Interlocked как у `Meta` (возврат предыдущего)."""
import datetime
import decimal

from kernel.launch_config import system_root
from kernel.globals.errors import GlobalVariableAccessError, GlobalVariableNotFoundError, GlobalVariableValueError
from tests.contract.kernel.globals_manager._support import GlobalsContractCase, act, as_module

#: Ядерные переменные, записанные с порога, в порядке записи (число ядер, хеш ядра, среда, пауза, папка запуска, язык;
#: 1.8, 1.15 и 09.11).
KERNEL_KEYS = ('kernel_local_cpu_count', 'kernel_hash', 'kernel_local_environment', 'kernel_pause', 'kernel_local_launch_dir',
               'kernel_language')


def kernel_pairs(kernel):
    return [('kernel_local_cpu_count', kernel.cpu_count), ('kernel_hash', kernel.code_hash),
            ('kernel_local_environment', kernel.environment), ('kernel_pause', False),
            ('kernel_local_launch_dir', system_root()),
            ('kernel_language', kernel.language)]


class KernelPrefixTest(GlobalsContractCase):
    def test_module_cannot_write_kernel_names_in_any_case_but_can_read(self):
        kernel = self.make_globals_kernel()
        act(kernel, 'global.var.set', 'kernel_x', 1)              # ядро (немодульный контекст) — проходит
        for name in ('kernel_x', 'KERNEL_X', 'Kernel_x', 'kErNeL_new'):
            with as_module('intruder'):
                with self.assertRaises(GlobalVariableAccessError) as caught:
                    act(kernel, 'global.var.set', name, 2)
                self.assertIn('kernel_', str(caught.exception))
                with self.assertRaises(GlobalVariableAccessError):
                    act(kernel, 'global.var.delete', name)
                with self.assertRaises(GlobalVariableAccessError):
                    act(kernel, 'global.var.increment', name)
                with self.assertRaises(GlobalVariableAccessError):
                    act(kernel, 'global.var.compare_exchange', name, 1, 3)
        with as_module('reader'):
            self.assertEqual(act(kernel, 'global.var.get', 'KERNEL_X'), 1, 'читать ядерные — можно всем')
            self.assertTrue(act(kernel, 'global.var.exists', 'kernel_x'))
        self.assertIsInstance(GlobalVariableAccessError('x'), PermissionError)

    def test_kernel_set_bypasses_the_prefix_rule_even_from_a_module_context(self):
        kernel = self.make_globals_kernel()
        with as_module('bootstrap'):
            kernel.globals.kernel_set_global_variable_atomic('kernel_mirrored', 'v')
        self.assertEqual(kernel.globals.kernel_global_get_atomic('kernel_mirrored'), 'v')

    def test_kernel_and_ordinary_names_live_in_separate_stores(self):
        kernel = self.make_globals_kernel()
        act(kernel, 'global.var.set', 'kernel_flag', True)
        act(kernel, 'global.var.set', 'plain', 1)
        self.assertEqual(self.snapshot(kernel, 'kernel')['variables'], 7,
                         'kernel_flag, kernel_pause, kernel_language, kernel_local_cpu_count, kernel_hash, '
                         'kernel_local_environment и kernel_local_launch_dir (последние пять есть с порога)')
        self.assertEqual(self.snapshot(kernel, 'ordinary')['variables'], 1)
        self.assertNotEqual(self.snapshot(kernel, 'kernel')['segment'], self.snapshot(kernel, 'ordinary')['segment'])
        self.assertEqual(set(act(kernel, 'global.var.keys')), {'kernel_flag', 'kernel_pause', 'kernel_language', 'kernel_local_cpu_count', 'kernel_hash',
                          'kernel_local_environment', 'kernel_local_launch_dir', 'plain'})


class ValueRulesTest(GlobalsContractCase):
    def test_limits_of_the_concept_are_refused_on_write(self):
        kernel = self.make_globals_kernel()
        refused = ('x' * (2 ** 16 + 1), [1, [2]], (1, (2,)), {'a': [1]}, [{'a': 1}], b'bytes', [b'x'], {(1, 2)},
                   list(range(2 ** 16 + 1)), 2 ** 1024 + 1, -(2 ** 1024) - 1, decimal.Decimal('1' * 257),
                   object(), {('t',): 1})
        for value in refused:
            with self.subTest(value=repr(value)[:40]):
                with self.assertRaises((GlobalVariableValueError, TypeError)):
                    act(kernel, 'global.var.set', 'v', value)
        self.assertFalse(act(kernel, 'global.var.exists', 'v'), 'отказ — до записи: переменной не появилось')

    def test_every_allowed_value_round_trips(self):
        kernel = self.make_globals_kernel()
        allowed = (None, True, False, 0, -5, 2 ** 1024, -(2 ** 1024), 1.5, float('inf'), decimal.Decimal('1.10'),
                   '', 'текст', 'x' * 2 ** 16, [], [1, 'a', None, 2.5, True, decimal.Decimal('3')], (1, 'b'),
                   {'k': 1, 2: 'v', True: None}, list(range(2 ** 16)), {1, 'a', None}, set(),
                   # Время — через границу акта (вердикт 1.8, вопрос 3); aware приводится к UTC (078).
                   datetime.datetime(2026, 9, 26, 12, 0, 0, 5), datetime.timedelta(days=-1, microseconds=3),
                   [datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc), datetime.timedelta(0)])
        for value in allowed:
            with self.subTest(value=repr(value)[:40]):
                act(kernel, 'global.var.set', 'v', value)
                back = act(kernel, 'global.var.get', 'v')
                self.assertEqual(back, value)
                self.assertIs(type(back), type(value))


class SurfaceTest(GlobalsContractCase):
    def test_names_are_casefold_and_missing_is_diagnosable(self):
        kernel = self.make_globals_kernel()
        act(kernel, 'global.var.set', 'Straße', 1)
        self.assertEqual(act(kernel, 'global.var.get', 'STRASSE'), 1)
        self.assertEqual(act(kernel, 'global.var.keys'), ('strasse',) + KERNEL_KEYS,
                         'обычные, затем ядерные')
        with self.assertRaises(GlobalVariableNotFoundError):
            act(kernel, 'global.var.get', 'nope')
        self.assertIsInstance(GlobalVariableNotFoundError('x'), KeyError)
        self.assertEqual(act(kernel, 'global.var.try_get', 'nope'), (False, None))
        self.assertEqual(act(kernel, 'global.var.try_get', 'strasse'), (True, 1))
        for bad in ('', 5, None):
            with self.assertRaises((ValueError, TypeError)):
                act(kernel, 'global.var.set', bad, 1)

    def test_delete_keys_pairs(self):
        kernel = self.make_globals_kernel()
        act(kernel, 'global.var.set', 'a', 1)
        act(kernel, 'global.var.set', 'b', [2])
        self.assertEqual(sorted(act(kernel, 'global.var.pairs')), sorted([('a', 1), ('b', [2])] + kernel_pairs(kernel)))
        self.assertTrue(act(kernel, 'global.var.delete', 'a'))
        self.assertFalse(act(kernel, 'global.var.delete', 'a'), 'delete → было ли')
        self.assertEqual(act(kernel, 'global.var.keys'), ('b',) + KERNEL_KEYS)
        self.assertEqual(act(kernel, 'global.var.read_batch', ('b', 'a')), ((True, [2]), (False, None)))

    def test_interlocked_semantics_are_the_meta_ones(self):
        kernel = self.make_globals_kernel()
        self.assertIsNone(act(kernel, 'global.var.increment', 'n'), 'отсутствующая — предыдущее None, стало 1')
        self.assertEqual(act(kernel, 'global.var.get', 'n'), 1)
        self.assertEqual(act(kernel, 'global.var.add', 'n', 10), 1)
        self.assertEqual(act(kernel, 'global.var.decrement', 'n'), 11)
        self.assertEqual(act(kernel, 'global.var.add', 'n', 2.9), 10, 'нецелое усекается')
        self.assertEqual(act(kernel, 'global.var.get', 'n'), 12)
        act(kernel, 'global.var.set', 's', 'text')
        self.assertEqual(act(kernel, 'global.var.increment', 's'), 'text', 'не-число — 0')
        self.assertEqual(act(kernel, 'global.var.get', 's'), 1)
        self.assertEqual(act(kernel, 'global.var.exchange', 's', 'new'), 1)
        self.assertEqual(act(kernel, 'global.var.compare_exchange', 's', 'other', 'no'), 'new')
        self.assertEqual(act(kernel, 'global.var.get', 's'), 'new', 'не равно — без замены')
        self.assertEqual(act(kernel, 'global.var.compare_exchange', 's', 'new', 'yes'), 'new')
        self.assertEqual(act(kernel, 'global.var.get', 's'), 'yes')
        self.assertIsNone(act(kernel, 'global.var.compare_exchange', 'fresh', None, 7), 'None == отсутствует')
        self.assertEqual(act(kernel, 'global.var.get', 'fresh'), 7)

    def test_kernel_wrappers_call_the_acts(self):
        kernel = self.make_globals_kernel()
        manager = kernel.globals
        manager.kernel_global_set_atomic('w', 1)
        self.assertEqual(manager.kernel_global_get_atomic('w'), 1)
        self.assertEqual(manager.kernel_global_try_get_atomic('w'), (True, 1))
        self.assertTrue(manager.kernel_global_exists_atomic('w'))
        self.assertEqual(manager.kernel_global_increment_atomic('w'), 1)
        self.assertEqual(manager.kernel_global_decrement_atomic('w'), 2)
        self.assertEqual(manager.kernel_global_add_atomic('w', 5), 1)
        self.assertEqual(manager.kernel_global_exchange_atomic('w', 0), 6)
        self.assertEqual(manager.kernel_global_compare_exchange_atomic('w', 0, 9), 0)
        self.assertEqual(manager.kernel_global_get_keys_atomic(), ('w',) + KERNEL_KEYS)
        self.assertEqual(manager.kernel_global_get_pairs_atomic(), (('w', 9),) + tuple(kernel_pairs(kernel)))
        self.assertEqual(manager.kernel_global_read_batch_atomic(('w',)), ((True, 9),))
        self.assertTrue(manager.kernel_global_delete_atomic('w'))
        self.assertIsInstance(manager.segment_name, str)
