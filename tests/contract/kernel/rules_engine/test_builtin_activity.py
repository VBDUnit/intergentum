# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Встроенные `activity.*` (каталог 042_builtin §11а; канон v26.128–v26.129): «активность — предок / потомок
вызывающего по родословной». Сам вызывающий — ни то ни другое. Предок комнаты — и сама комната (она эмиттер корня).
По умолчанию — в пределах комнаты вызывающего; `across_rooms = true` — и сквозь границы комнат этого мира. Мёртвый
предок остаётся предком (родословная хранит его карточку); мёртвого потомка проверить нельзя — провал «активности нет».
Нет вызывающего в контексте — ошибка проверки, не ложь. Не id активности — провал с причиной. Синхронные.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.entities.activity import AgentActivityParams
from kernel.rules import CheckContext
from kernel.rules.errors import AssertionContextError
from tests._support.frames import as_activity
from tests.contract.kernel.rules_engine._support import RulesContractCase

ANCESTOR = 'activity.is_ancestor_of_caller'
DESCENDANT = 'activity.is_descendant_of_caller'


class ActivityAssertionsTest(RulesContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_rules_kernel()
        self.acts = self.kernel.activities
        self.room_id, self.root = self.room(self.kernel)
        self.child = self.agent(self.root, self.room_id)
        self.grand = self.agent(self.child, self.room_id)
        with as_activity('tester', self.grand, self.room_id):
            self.inner_room = self.acts.kernel_create_agent_room_atomic(self.grand, AgentActivityParams())
        self.inner_root = self.acts.kernel_get_activity_atomic(self.inner_room).root_id
        self.inner_agent = self.agent(self.inner_root, self.inner_room)

    def agent(self, emitter, room_id):
        with as_activity('tester', emitter, room_id):
            created = self.acts.kernel_create_agent_activity_atomic(room_id, AgentActivityParams())
        return getattr(created, 'id', created)

    def holds(self, name, argument, caller, **params):
        return self.check(self.kernel, {'assert': name, **params}, argument, CheckContext(caller=caller))

    def test_ancestor_within_the_room(self):
        for ancestor in (self.child, self.root, self.room_id):
            with self.subTest(ancestor=ancestor):
                self.assertIs(self.holds(ANCESTOR, ancestor, self.grand), True)
                self.assertIs(self.holds(ANCESTOR, ancestor.value, self.grand), True, 'видимая форма строкой')
        self.assertIsNot(self.holds(ANCESTOR, self.grand, self.grand), True, 'сам вызывающий — не предок')
        self.assertIsNot(self.holds(ANCESTOR, self.grand, self.child), True, 'потомок — не предок')

    def test_descendant_within_the_room(self):
        self.assertIs(self.holds(DESCENDANT, self.grand, self.root), True)
        self.assertIs(self.holds(DESCENDANT, self.child, self.root), True)
        self.assertIs(self.holds(DESCENDANT, self.grand, self.room_id), True, 'жилец комнаты — потомок комнаты')
        self.assertIsNot(self.holds(DESCENDANT, self.root, self.grand), True)
        self.assertIsNot(self.holds(DESCENDANT, self.child, self.child), True)

    def test_room_boundary_needs_across_rooms(self):
        self.assertIsNot(self.holds(ANCESTOR, self.grand, self.inner_agent), True, 'по умолчанию — своя комната')
        self.assertIs(self.holds(ANCESTOR, self.grand, self.inner_agent, across_rooms=True), True)
        self.assertIs(self.holds(ANCESTOR, self.root, self.inner_agent, across_rooms=True), True)
        self.assertIs(self.holds(ANCESTOR, self.room_id, self.inner_agent, across_rooms=True), True)
        self.assertIsNot(self.holds(DESCENDANT, self.inner_agent, self.grand), True)
        self.assertIs(self.holds(DESCENDANT, self.inner_agent, self.grand, across_rooms=True), True)

    def test_dead_ancestor_stays_and_dead_descendant_is_unknown(self):
        with as_activity('tester', self.root, self.room_id):
            self.acts.kernel_delete_activity_atomic(self.child)
        self.assertIs(self.holds(ANCESTOR, self.child, self.grand), True, 'карточка родословной переживает предка')
        reason = self.holds(DESCENDANT, self.child, self.root)
        self.assertIsNot(reason, True)
        self.assertIn(self.child.value, str(reason))

    def test_not_an_activity_id_fails_with_a_reason(self):
        for argument in ('not an id', 1992, ''):
            with self.subTest(argument=argument):
                self.assertIsNot(self.holds(ANCESTOR, argument, self.grand), True)

    def test_without_a_caller_it_is_an_error_not_a_false(self):
        tree = self.parse(self.kernel, {'assert': ANCESTOR})
        with self.assertRaises(AssertionContextError):
            tree.check(self.root, CheckContext())

    def test_both_are_sync(self):
        for name in (ANCESTOR, DESCENDANT):
            with self.subTest(name=name):
                found = [a for a in self.kernel.rules.kernel_get_assertions_atomic() if a.name == name]
                self.assertEqual(len(found), 1)
                self.assertTrue(found[0].sync_allowed)
