# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`CheckContext.caller` (арх 042 §5, канон v26.116): вызывающая активность — id активности или `None`; кладёт
проверяющий (распознаватель — при проверке прав и аргументов тулов), утверждения, которым нужен вызывающий, читают её
через уровень прогона (`ctx.caller`); менеджер активностей — `ctx.activities`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.rules import CheckContext
from tests.contract.kernel.rules_engine._support import RulesContractCase


class CheckContextCallerTest(RulesContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_rules_kernel()
        self.room_id, self.root = self.room(self.kernel)

    def test_caller_is_an_activity_id_or_none(self):
        self.assertIsNone(CheckContext().caller)
        self.assertEqual(CheckContext(caller=self.root).caller, self.root)
        self.assertEqual(CheckContext(caller=self.room_id).caller, self.room_id)
        for bad in ('agent_text', 1992, object()):
            with self.subTest(bad=bad), self.assertRaises(TypeError):
                CheckContext(caller=bad)

    def test_assertion_body_sees_the_caller_and_the_activities(self):
        seen = []

        def body(argument, ctx):
            seen.append((ctx.caller, ctx.activities.kernel_find_activity_atomic(ctx.caller) is not None))
            return True
        self.register(self.kernel, 'test.sees_caller', body)
        tree = self.parse(self.kernel, {'assert': 'test.sees_caller'})
        self.assertIs(tree.check('x', CheckContext(caller=self.root)), True)
        self.assertEqual(seen, [(self.root, True)])
