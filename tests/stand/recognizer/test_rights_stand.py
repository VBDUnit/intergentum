# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Машина прав (ТЗ 2.3 §2.9, арх модуля §5 п.2–4): запрет где угодно — отказ; сильное в своей ленте — можно; только
слабое — сильное по родословной или отказ, у `only_direct_resolution` — отказ сразу; право на алиас полноправно;
шапка без деревьев; без исключений для тулов каталога."""
from tests.stand.recognizer._support import RecognizerStandCase


class RightsTest(RecognizerStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.machine = self.code('rights.machine')
        self.state = self.code('state')
        self.register_tool('read_file', aliases=('cat',))
        self.register_tool('deliver', meta=(('only_direct_resolution', True),))
        self.register_tool('sub_agent', arguments=())
        self.parent = self.agent()

    def verdict(self, activity_id, name):
        ctx = self.state.CTX
        rights = self.machine.snapshot(ctx, activity_id)
        tool = self.tools.kernel_find_tool_atomic(name, True)[0]
        return self.machine.decide(ctx, tool, rights, True)

    def test_strong_in_own_feed_allows(self):
        self.right(self.parent, 'read_file')
        verdict = self.verdict(self.parent, 'read_file')
        self.assertTrue(verdict.allowed)
        self.assertEqual(len(verdict.rights), 1)

    def test_no_right_is_refused(self):
        self.assertEqual(self.verdict(self.parent, 'read_file').reason, self.machine.NO_RIGHT)

    def test_deny_anywhere_wins(self):
        self.right(self.parent, 'read_file', deny=True)
        child = self.child(self.parent)
        self.right(child, 'read_file')
        self.assertEqual(self.verdict(child, 'read_file').reason, self.machine.DENIED)

    def test_weak_needs_strong_in_lineage(self):
        child = self.child(self.parent)
        self.right(child, 'read_file', extended=True)
        self.assertEqual(self.verdict(child, 'read_file').reason, self.machine.NO_STRONG)
        self.right(self.parent, 'read_file')
        self.assertTrue(self.verdict(child, 'read_file').allowed)

    def test_strong_only_in_lineage_is_not_enough(self):
        self.right(self.parent, 'read_file')
        child = self.child(self.parent)
        self.assertEqual(self.verdict(child, 'read_file').reason, self.machine.NO_RIGHT)

    def test_only_direct_refuses_weak(self):
        self.right(self.parent, 'deliver')
        child = self.child(self.parent)
        self.right(child, 'deliver', extended=True)
        self.assertEqual(self.verdict(child, 'deliver').reason, self.machine.ONLY_DIRECT)

    def test_right_on_alias_counts(self):
        self.right(self.parent, 'cat')
        self.assertTrue(self.verdict(self.parent, 'read_file').allowed)

    def test_header_without_trees(self):
        parse = self.machine.parse_header
        self.assertEqual(parse('tool: read_file\ndeny: true\narguments:\n  path:\n    tool: x\n'), ('read_file', True))
        self.assertEqual(parse('tool: "cat"  # алиас\n'), ('cat', False))
        self.assertIsNone(parse('description: без имени\n'))

    def test_accessible_lists_allowed_tools(self):
        self.right(self.parent, 'read_file')
        self.right(self.parent, 'deliver', deny=True)
        ctx = self.state.CTX
        names = [tool.name for tool in self.machine.accessible(ctx, self.machine.snapshot(ctx, self.parent), True)]
        self.assertEqual(names, ['read_file'])

    def test_deny_of_all_tools_wins_over_any_right(self):
        """Запрет-маска `*` (решение владельца 30.10, «Заблокировать все права»): запрет всех тулов где угодно по
        родословной сильнее любого права; каталог пуст. Право на `*` (не запрет) ничего не даёт."""
        self.right(self.parent, 'read_file')
        self.right(self.parent, 'sub_agent')
        self.right(self.parent, '*', deny=True)
        self.assertEqual(self.verdict(self.parent, 'read_file').reason, self.machine.DENIED)
        child = self.child(self.parent)
        self.right(child, 'read_file')
        self.assertEqual(self.verdict(child, 'read_file').reason, self.machine.DENIED, 'и у потомков')
        ctx = self.state.CTX
        self.assertEqual(self.machine.accessible(ctx, self.machine.snapshot(ctx, self.parent), True), ())

    def test_a_right_on_all_tools_gives_nothing(self):
        self.right(self.parent, '*')
        self.assertEqual(self.verdict(self.parent, 'read_file').reason, self.machine.NO_RIGHT)
