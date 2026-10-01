# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Кто» в ядре — одна сущность (второе ревью, S-05…S-07, вердикт архитектора; арх 040 §2.1, арх 060 «Имя модуля»):
идентичность выводится одной функцией `identity_of` из канонического имени модуля; на ней стоят владение, карантин
актов, границы выгрузки, инициатор события и источник оповещения (у ядра — `kernel`). Поле «модуль» кадра — только
структурный факт «чей код исполняется»: у задачи ядра его нет, в нагрузки оно само не попадает."""
from kernel.acts import TalonError
from kernel.acts.quarantine import QuarantineStore
from kernel.action_context import KERNEL_IDENTITY, identity_of, module_of_identity
from kernel.events import FORM_SYNC
from kernel.rules import AssertionParameter
from tests.contract.kernel.acts_manager._support import echo
from tests.contract.kernel.rules_engine._support import RulesContractCase, phrase
from tests.contract.kernel.acts_manager._support import ActsContractCase


class IdentityFunctionsTest(RulesContractCase):
    def test_identity_of_and_module_of_identity_are_inverse_on_canonical_names(self):
        self.assertEqual(identity_of('Alpha'), 'alpha')
        self.assertEqual(identity_of('alpha'), 'alpha')
        self.assertEqual(identity_of(None), KERNEL_IDENTITY)
        self.assertIsNone(module_of_identity(KERNEL_IDENTITY), 'ядро — не модуль: в кадре модуля нет')
        self.assertEqual(module_of_identity('alpha'), 'alpha')

    def test_initiator_and_source_are_the_same_identity(self):
        from tests.contract.kernel.data_units._support import as_module
        kernel = self.make_rules_kernel()
        seen = []
        kernel.events.kernel_register_event_kind_atomic('identity_probe_seen_non_atomic', 'проба', 'outside_lock')
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic('identity_probe_seen_non_atomic',
                                                  lambda payload: seen.append(payload.initiator) and None, FORM_SYNC)
        from kernel.events import EventPayload
        kernel.events.kernel_emit_non_atomic('identity_probe_seen_non_atomic', EventPayload())
        with as_module('alpha'):
            kernel.events.kernel_emit_non_atomic('identity_probe_seen_non_atomic', EventPayload())
            entry = kernel.notifications.kernel_notify_atomic('INFO', 'alpha.probe', 'x')
        self.assertEqual(seen, [KERNEL_IDENTITY, 'alpha'])
        self.assertEqual(entry.source, 'alpha')
        self.assertEqual(kernel.notifications.kernel_notify_atomic('INFO', 'kernel.probe', 'x').source, KERNEL_IDENTITY)

    def test_quarantine_talons_use_the_ownership_identity(self):
        from tests.contract.kernel.data_units._support import as_module
        store = QuarantineStore('tester', lambda count: bytes(range(count)))
        with as_module('Tester'):
            talon = store.issue_talon('secret')
        with as_module('tester'):
            self.assertEqual(store.by_talon(talon), 'secret', 'одна идентичность — casefold канонического имени')
        with as_module('other'):
            with self.assertRaises(TalonError):
                store.by_talon(talon)

    def test_unload_boundaries_compare_canonical_identity(self):
        from tests.contract.kernel.data_units._support import as_module
        kernel = self.make_rules_kernel()
        with as_module('tester'):
            self.register(kernel, 'test.identity.probe', lambda argument, value: True, (AssertionParameter('value', 'value'),),
                          module='tester')
            kernel.events.kernel_subscribe_atomic('after_kernel_add_message_atomic', lambda payload: None, FORM_SYNC)
        self.assertEqual(kernel.rules.kernel_delete_all_assertions_of_atomic('Tester'), 1)
        self.assertEqual(kernel.events.kernel_unsubscribe_all_of_atomic('Tester'), 1)


class ActsUnloadIdentityTest(ActsContractCase):
    def test_acts_of_a_module_are_removed_by_canonical_identity(self):
        from tests.contract.kernel.acts_manager._support import as_module
        kernel = self.make_acts_kernel()
        with as_module('tester'):
            self.register(kernel, 'test.identity.echo', echo)
        self.assertEqual(kernel.acts.kernel_delete_all_acts_of_atomic('Tester'), 1)
        self.assertFalse(kernel.acts.kernel_act_exists_atomic('test.identity.echo'))
