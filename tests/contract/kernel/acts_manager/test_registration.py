# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейты регистрации и реестр (арх 041 §2–§3; навык `acts-manager` §3; ТЗ §3 п.1–2)."""
from kernel.acts import (ActArgument, ActNotRegisteredError, ActRegistrationError, ExternalAct, WrappedExternalAct)
from kernel.lock import KernelGateError
from tests.contract.kernel.acts_manager._support import (ASYNC, CALLS, KIND_ATOMIC, KIND_WRAPPED, PRIVATE, SYNC,
                                                         ActsContractCase, as_module, async_echo, constant_one, echo)


def _closure_body():
    captured = []

    def body(value):
        captured.append(value)
        return value
    return body


def _wrapper(value, *, call_body, raise_external_touched):
    return call_body(value)


class RegistrationGatesTest(ActsContractCase):
    def test_closure_in_body_is_refused(self):
        kernel = self.make_acts_kernel()
        with as_module('alpha'), self.assertRaises(ActRegistrationError) as caught:
            self.register(kernel, 'test.thing.read', _closure_body())
        self.assertIn('test.thing.read', str(caught.exception))
        self.assertIn('замыкан', str(caught.exception))
        self.assertFalse(kernel.acts.kernel_act_exists_atomic('test.thing.read'))

    def test_async_def_body_for_sync_act_is_refused_and_vice_versa(self):
        kernel = self.make_acts_kernel()
        with as_module('alpha'):
            with self.assertRaises(ActRegistrationError):
                self.register(kernel, 'test.thing.read', async_echo, sync=SYNC)
            with self.assertRaises(ActRegistrationError):
                self.register(kernel, 'test.thing.read', echo, sync=ASYNC)
            # Обёрнутый синхронный: тело только синхронное.
            with self.assertRaises(ActRegistrationError):
                self.register(kernel, 'test.thing.read', async_echo, sync=SYNC, kind=KIND_WRAPPED, wrapper=_wrapper)

    def test_atomic_is_sync_and_bare_only(self):
        kernel = self.make_acts_kernel()
        with as_module('alpha'):
            with self.assertRaises(ActRegistrationError):
                self.register(kernel, 'test.thing.read', echo, kind=KIND_ATOMIC, wrapper=_wrapper)
        # Обёрнутый без обёртки — отказ; атомарный async — отказ.
        with as_module('alpha'):
            with self.assertRaises(ActRegistrationError):
                self.register(kernel, 'test.thing.read', echo, kind=KIND_WRAPPED)
            with self.assertRaises(ActRegistrationError):
                self.register(kernel, 'test.thing.read', async_echo, kind=KIND_ATOMIC, sync=ASYNC)
            act = self.register(kernel, 'test.thing.read', constant_one, kind=KIND_ATOMIC)
        self.assertIsInstance(act, ExternalAct)
        self.assertEqual((act.kind, act.sync, act.owner), (KIND_ATOMIC, SYNC, 'alpha'))

    def test_collision_including_foreign_private_without_disclosure(self):
        kernel = self.make_acts_kernel()
        with as_module('alpha'):
            self.register(kernel, 'test.hidden.read', echo, visibility=PRIVATE)
            with self.assertRaises(ActRegistrationError):
                self.register(kernel, 'test.hidden.read', echo)
        with as_module('beta'):
            with self.assertRaises(ActRegistrationError) as caught:
                self.register(kernel, 'Test.Hidden.Read', echo)          # casefold — то же имя
        text = str(caught.exception)
        self.assertIn('занято', text)
        for leak in ('alpha', 'private', 'приват'):
            self.assertNotIn(leak, text)
        # Для чужого — не существует, не находится, не достаётся.
        with as_module('beta'):
            self.assertFalse(kernel.acts.kernel_act_exists_atomic('test.hidden.read'))
            self.assertEqual(kernel.acts.kernel_find_acts_atomic('test.hidden.*', max_results=10), ())
            self.assertNotIn('test.hidden.read', [a.name for a in kernel.acts.kernel_get_acts_atomic()])
            with self.assertRaises(ActNotRegisteredError):
                kernel.acts.kernel_get_act_atomic('test.hidden.read')
        with as_module('alpha'):
            self.assertTrue(kernel.acts.kernel_act_exists_atomic('test.hidden.read'))
            self.assertEqual(len(kernel.acts.kernel_find_acts_atomic('test.hidden.*', max_results=10)), 1)
            self.assertIn('test.hidden.read', [a.name for a in kernel.acts.kernel_get_acts_atomic()])

    def test_identity_comes_from_context_not_argument(self):
        kernel = self.make_acts_kernel()
        with as_module('alpha'):
            with self.assertRaises(TypeError):
                kernel.acts.kernel_register_act_atomic('test.thing.read', echo, ('local',), (), SYNC, 'x',
                                                       owner='beta')
            act = self.register(kernel, 'test.thing.read', echo)
        self.assertEqual(act.owner, 'alpha')
        # Без кадра модуля регистрирует ядро — идентичность «ядро», акт ядра.
        kernel_act = self.register(kernel, 'test.kernel.read', echo)
        self.assertTrue(kernel_act.is_kernel_act)
        self.assertFalse(act.is_kernel_act)

    def test_invalid_descriptor_categories_and_name(self):
        kernel = self.make_acts_kernel()
        with as_module('alpha'):
            with self.assertRaises(ActRegistrationError):
                self.register(kernel, 'test.thing.read', echo, arguments=(ActArgument('a'), ActArgument('a')))
            with self.assertRaises(ActRegistrationError):
                self.register(kernel, 'test.thing.read', echo, arguments=(ActArgument('a', secret='да'),))
            with self.assertRaises(ActRegistrationError):
                self.register(kernel, 'test.thing.read', echo, arguments=(ActArgument('a', kind='объект'),))
            with self.assertRaises(ActRegistrationError):
                self.register(kernel, 'test.thing.read', echo, arguments=({'name': 'a'},))
            with self.assertRaises(ActRegistrationError):
                self.register(kernel, 'test.thing.read', echo, categories=('filesystem', 42))
            with self.assertRaises(ActRegistrationError):
                self.register(kernel, 'test.thing.read', echo, categories='filesystem')     # строка, не кортеж
            for bad in ('1test.read', 'test thing', 'test.thing-read', '', 'тест.чтение'):
                with self.assertRaises(ActRegistrationError, msg=bad):
                    self.register(kernel, bad, echo)
            with self.assertRaises(ActRegistrationError):
                self.register(kernel, 'test.thing.read', 'не функция')
            # Неизвестная категория — предупреждение, не отказ (конвенция расширяема).
            act = self.register(kernel, 'test.thing.read', echo, categories=('filesystem', 'weird_category'))
        self.assertEqual(act.categories, ('filesystem', 'weird_category'))
        self.assertEqual(len(self.notifications(kernel, code='acts.unknown_category')), 1)
        self.assert_no_warnings(kernel, allowed=('acts.unknown_category',))


class RegistryTest(ActsContractCase):
    def test_deleted_act_is_not_registered_and_owner_only_deletes(self):
        kernel = self.make_acts_kernel()
        with as_module('alpha'):
            act = self.register(kernel, 'test.thing.read', echo)
        self.assertEqual(act.run('x').value, 'x')
        with as_module('beta'), self.assertRaises(ActRegistrationError):
            kernel.acts.kernel_delete_act_atomic('test.thing.read')
        with as_module('alpha'):
            kernel.acts.kernel_delete_act_atomic('test.thing.read')
        with self.assertRaises(ActNotRegisteredError) as caught:
            act.run('x')
        self.assertIn('test.thing.read', str(caught.exception))
        self.assertIn('не зарегистрирован', str(caught.exception))
        self.assertEqual(CALLS, ['echo'])
        with self.assertRaises(ActNotRegisteredError) as caught:
            kernel.acts.kernel_get_act_atomic('test.nothing.read')
        self.assertIn('поставщик', str(caught.exception))

    def test_unloading_a_module_removes_all_its_acts(self):
        # Найдено в заходе 1.9: снятие актов модуля падало на любом вызове (снимок реестра — кортеж пар, не словарь).
        kernel = self.make_acts_kernel()
        with as_module('alpha'):
            self.register(kernel, 'test.thing.read', echo)
            self.register(kernel, 'test.thing.write', echo)
        with as_module('beta'):
            self.register(kernel, 'test.other.read', echo)
        self.assertEqual(kernel.acts.kernel_delete_all_acts_of_atomic('alpha'), 2)
        self.assertFalse(kernel.acts.kernel_act_exists_atomic('test.thing.read'))
        self.assertFalse(kernel.acts.kernel_act_exists_atomic('test.thing.write'))
        with as_module('beta'):
            self.assertTrue(kernel.acts.kernel_act_exists_atomic('test.other.read'))
        self.assertEqual(kernel.acts.kernel_delete_all_acts_of_atomic('nobody'), 0)

    def test_get_or_register_find_and_wrapped_class(self):
        kernel = self.make_acts_kernel()
        with as_module('alpha'):
            first = kernel.acts.kernel_get_or_register_act_atomic('test.thing.read', echo, ('local',), (), SYNC, 'x')
            second = kernel.acts.kernel_get_or_register_act_atomic('test.thing.read', constant_one, ('irreversible',), (),
                                                                   SYNC, 'y')
            wrapped = self.register(kernel, 'test.thing.write', echo, kind=KIND_WRAPPED, wrapper=_wrapper)
        self.assertIs(first, second)
        self.assertEqual(first.categories, ('local',))
        self.assertIsInstance(wrapped, WrappedExternalAct)
        self.assertIsInstance(wrapped, ExternalAct)
        names = sorted(a.name for a in kernel.acts.kernel_find_acts_atomic('test.thing.*', max_results=10))
        self.assertEqual(names, ['test.thing.read', 'test.thing.write'])
        self.assertEqual(len(kernel.acts.kernel_find_acts_atomic('test.thing.*')), 1)       # max_results=1
        self.assertEqual(kernel.acts.kernel_find_acts_atomic('test.thing.?ead', max_results=5)[0].name,
                         'test.thing.read')
        self.assertIs(kernel.acts.kernel_get_act_atomic('TEST.THING.READ'), first)
        self.assert_no_warnings(kernel)

    def test_gate_z10_non_atomic_act_from_atomic_operation(self):
        kernel = self.make_acts_kernel()
        with as_module('alpha'):
            bare = self.register(kernel, 'test.thing.read', echo)
            atomic = self.register(kernel, 'test.thing.count', constant_one, kind=KIND_ATOMIC)
        probe = kernel.subsystem('probe')
        with self.assertRaises(KernelGateError) as caught:
            probe.run_act_atomic(bare, 'x')
        self.assertIn('probe.run_act', str(caught.exception))
        self.assertIn('test.thing.read', str(caught.exception))
        self.assertEqual(CALLS, [])
        self.assertEqual(probe.run_act_atomic(atomic).value, 1)
        self.assertEqual(CALLS, ['constant_one'])
        # Встроенный атомарный акт ядра из-под замка — проходит.
        pid = probe.run_act_atomic(kernel.acts.kernel_get_act_atomic('sys.pid')).value
        self.assertIsInstance(pid, int)
        self.assert_no_warnings(kernel)
