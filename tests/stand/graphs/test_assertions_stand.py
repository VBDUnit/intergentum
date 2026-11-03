# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения над описанием графа (письма головной сессии 03.11): образец ограничения роли консьержа пропускает
годный граф и отвергает полный Python, роль concierge у агента и связь программа↔программа; не граф — провал с
причиной разбора; короткие формы равносильны композиции `as_graph` + `list.*`; у каждого — проза ru и en."""
from tests.stand.graphs._support import GraphsStandCase

GOOD = '''
nodes:
  - name: writer
    role: writer
  - name: length
    node: script_node_python_simple
    script: "'ok'"
links:
  - between: ["{{self}}", writer]
    direction: both
    description: задача и ответ
  - between: [writer, length]
    direction: both
    description: проверка длины
'''
CONCIERGE_LIMIT = '''
assert: bool.all
inners:
  - assert: graphs.nodes_count_in_range
    kind: any
    min: 1
    max: 16
  - assert: graphs.each_node
    kind: program
    inner:
      assert: dict.value_asserts
      key: tool
      inner:
        assert: str.value_in
        values: [script_node_python_simple, script_node_python]
  - assert: graphs.each_node
    kind: agent
    inner:
      assert: dict.value_asserts
      key: role
      inner:
        assert: "[not] str.value_in"
        values: [concierge]
  - assert: graphs.links_count_in_range
    from_kind: program
    to_kind: program
    mutual: any
    min: 0
    max: 0
'''


class GraphAssertionsTest(GraphsStandCase):
    def tree(self, source):
        return self.kernel.rules.kernel_parse_assertion_tree_non_atomic(source, 'yaml', strict=True)

    def test_concierge_sample_limit(self):
        tree = self.tree(CONCIERGE_LIMIT)
        self.assertTrue(tree.is_sync_allowed)
        self.assertIs(tree.check(GOOD), True)
        full = GOOD.replace('script_node_python_simple', 'script_node_python_full')
        self.assertIsNot(tree.check(full), True)
        self.assertIsNot(tree.check(GOOD.replace('role: writer', 'role: concierge')), True)
        loop = GOOD + '''  - between: [length, other]
    direction: both
    description: петля
'''.replace('other', 'length2') + ''
        loop = loop.replace('''links:''', '''  - name: length2
    node: script_node_python_simple
    script: "'x'"
links:''')
        self.assertIsNot(tree.check(loop), True)

    def test_not_a_graph_fails_with_the_parse_reason(self):
        tree = self.tree('assert: graphs.is_graph')
        self.assertIs(tree.check(GOOD), True)
        reason = tree.check('nodes:\n  - name: a\n  - name: a\n    role: x\n')
        self.assertIsNot(reason, True)
        self.assertIn('a', str(reason))
        self.assertIsNot(tree.check('nodes: [{name: a, node: run_shell}]'), True)
        self.assertIsNot(tree.check(12), True)

    def test_short_forms_equal_the_composition(self):
        short = self.tree('assert: graphs.nodes_count_in_range\nkind: program\nmin: 1\nmax: 1')
        long = self.tree('''
assert: graphs.as_graph
inner:
  assert: dict.value_asserts
  key: nodes
  inner:
    assert: list.filtered_asserts
    filter_inner:
      assert: dict.value_asserts
      key: kind
      inner:
        assert: str.value_in
        values: [program]
    inner:
      assert: list.size_in_range
      min: 1
      max: 1
''')
        for text in (GOOD, GOOD.replace("node: script_node_python_simple\n    script: \"'ok'\"", 'role: x')):
            with self.subTest(text=text[:40]):
                self.assertEqual(short.check(text) is True, long.check(text) is True)

    def test_view_fields_for_role_authors(self):
        tree = self.tree('''
assert: graphs.as_graph
inner:
  assert: dict.value_asserts
  key: program_cycle
  inner:
    assert: any.value_in
    values: [false]
''')
        self.assertIs(tree.check(GOOD), True)
        each_reaches = self.tree('''
assert: graphs.each_node
kind: any
inner:
  assert: dict.value_asserts
  key: reaches_graph
  inner:
    assert: any.value_in
    values: [true]
''')
        self.assertIs(each_reaches.check(GOOD), True)
        mutual = self.tree('assert: graphs.links_count_in_range\nfrom_kind: graph\nto_kind: agent\nmutual: "yes"\n'
                           'min: 1\nmax: 1')
        self.assertIs(mutual.check(GOOD), True)

    def test_every_assertion_has_both_proses(self):
        names = self.code('assertions.graph').PROSES
        for assertion in self.kernel.rules.kernel_get_assertions_atomic():
            if assertion.name in names:
                self.assertEqual(set(assertion.languages) >= {'ru', 'en'}, True, assertion.name)
        self.assertTrue(self.tree(CONCIERGE_LIMIT).prose('ru'))
        self.assertTrue(self.tree(CONCIERGE_LIMIT).prose('en'))

    async def test_right_on_static_graph_uses_the_limit(self):
        """Право на `static_graph` с образцом ограничения: распознаватель пропускает годный граф и отказывает в полном
        Python — граница безопасности роли (письмо головной сессии 03.11)."""
        await self.call_module_async('roles', 'roles_set_tool_grant', self.root, 'static_graph', {
            'tool': 'static_graph', 'arguments': {
                'graph': {'constraint': CONCIERGE_LIMIT.strip()},
                'task': {'constraint': 'assert: str.length_in_range\nmin: 0\nmax: 2000'}}}, 'add')
        self.assertTrue(self.allowed(self.root, 'static_graph', {'graph': GOOD, 'task': 'x'}))
        full = GOOD.replace('script_node_python_simple', 'script_node_python_full')
        self.assertFalse(self.allowed(self.root, 'static_graph', {'graph': full, 'task': 'x'}))
