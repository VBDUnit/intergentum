# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Идентичность вызывающего — одна на ядро (ревизия 1.1–1.10, этап 1; арх 040 §2.1, арх 060 «Имя модуля»).

Владелец подписки, акта, ключа меты, утверждения и тула, зарегистрированных из одного кадра, — одна и та же
строка: каноническое имя модуля в casefold, вне кадров — константа `KERNEL_IDENTITY` из `kernel.action_context`.
"""
from kernel.acts import KIND_BARE, PUBLIC, SYNC
from kernel.entities.meta import DOOR_DETACHED, AREA_LOCAL, Meta
from kernel.events import FORM_SYNC
from kernel.rules import AssertionParameter
from kernel.tools import ToolArgument
from tests.contract.kernel.data_units._support import UnitsContractCase, as_module

EVENT = 'identity_probe_seen_non_atomic'


def act_body():
    return 1


def assertion_body(argument, value):
    return True


async def tool_body(**kwargs):
    return None


def _handler(payload):
    return None


class IdentityTest(UnitsContractCase):
    def _kernel(self):
        kernel = self.make_units_kernel(kernel_language='en')
        kernel.events.kernel_register_event_kind_atomic(EVENT, 'тестовый тип', 'outside_lock')
        return kernel

    def _owners(self, kernel, module):
        """Зарегистрировать по одной сущности каждого вида из кадра `module` и вернуть владельцев пятёрки."""
        meta = Meta(DOOR_DETACHED)
        scope = as_module(module) if module is not None else _NoFrame()
        with scope:
            sub_id = kernel.events.kernel_subscribe_atomic(EVENT, _handler, FORM_SYNC)
            act = kernel.acts.kernel_register_act_atomic('probe.identity.act', act_body, ('filesystem', 'local'),
                                                         (), SYNC, 'тестовый акт', kind=KIND_BARE,
                                                         visibility=PUBLIC)
            meta.set(AREA_LOCAL, 'probe', 1)
            kernel.rules.kernel_register_assertion_atomic(
                'probe.identity', assertion_body, (AssertionParameter('value', 'value'),), True, 'тест',
                prose={'ru': lambda params: 'проба', 'en': lambda params: 'probe'})
            kernel.tools.kernel_register_tool_atomic('probe_identity', tool_body,
                                                     {'ru': 'тул', 'en': 'tool'},
                                                     (ToolArgument('x', 'text', {'ru': 'х', 'en': 'x'},
                                                                   optional=True),),
                                                     visible=False, default_timeout=0)
        assertion = next(a for a in kernel.rules.kernel_get_assertions_atomic() if a.name == 'probe.identity')
        (key, _), = meta.all_pairs_raw()
        sub = next(s for s in kernel.events.kernel_get_subscriptions_atomic(EVENT) if s.id == sub_id)
        return act.owner, key.owner, assertion.owner, sub.owner

    def test_identity_is_one_casefolded_string_across_five_managers(self):
        kernel = self._kernel()
        act_owner, meta_owner, assertion_owner, sub_owner = self._owners(kernel, 'Files')
        self.assertEqual({sub_owner, act_owner, meta_owner, assertion_owner}, {'files'})
        # Невидимый тул читает только владелец: из кадра `files` — виден, из чужого — нет.
        with as_module('files'):
            self.assertEqual(kernel.tools.kernel_get_tool_info_atomic('probe_identity').name, 'probe_identity')
        with as_module('other'):
            from kernel.tools import ToolNotFoundError
            with self.assertRaises(ToolNotFoundError):
                kernel.tools.kernel_get_tool_info_atomic('probe_identity')

    def test_outside_frames_identity_is_the_single_kernel_constant(self):
        from kernel import action_context
        kernel = self._kernel()
        act_owner, meta_owner, assertion_owner, sub_owner = self._owners(kernel, None)
        constant = action_context.KERNEL_IDENTITY
        self.assertEqual({sub_owner, act_owner, meta_owner, assertion_owner}, {constant})
        self.assertEqual(kernel.tools.kernel_get_tool_info_atomic('probe_identity').name, 'probe_identity')
        with as_module('other'):
            from kernel.tools import ToolNotFoundError
            with self.assertRaises(ToolNotFoundError):
                kernel.tools.kernel_get_tool_info_atomic('probe_identity')
        self.assertIs(action_context.current_identity(), constant)

    def test_subscription_made_as_Files_is_removed_as_files(self):
        kernel = self._kernel()
        with as_module('Files'):
            sub_id = kernel.events.kernel_subscribe_atomic(EVENT, _handler, FORM_SYNC)
        with as_module('files'):
            self.assertTrue(kernel.events.kernel_unsubscribe_atomic(sub_id))


class _NoFrame:
    def __enter__(self):
        return None

    def __exit__(self, *exc):
        return False
