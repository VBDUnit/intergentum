# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.12 §4 п.16: движок деревьев и рендерер — замена асинхронных узлов функцией решения; плейсхолдер внутри
текста параметра при `rules_full_render_parameters` подставляет рендерер ядра (попыткой в синхронной проверке,
асинхронно — в асинхронной); такой узел снимает у дерева «можно синхронно», под замком — отказ (ТЗ §1 п.6, §2.5;
арх 042 §6)."""
from kernel.atomic import sync_handler_scope
from kernel.rules import AssertionSyncViolationError
from tests.contract.kernel.text_render_and_fs._support import RenderAsyncContractCase, RenderContractCase


def _register_async(case, kernel, asked):
    def can_run_sync(argument):
        return False

    def body(argument):
        return True

    async def body_async(argument):
        asked.append(argument)
        return True
    case.register(kernel, 'test.ask_human', body, sync_allowed=True, can_run_sync=can_run_sync,
                  body_async=body_async)


class ReplaceByDecisionTest(RenderContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel()
        _register_async(self, self.kernel, [])
        self.tree = self.parse(self.kernel, {'assert': 'bool.all', 'inners': [
            {'assert': 'const.true'}, {'assert': 'test.ask_human'}]})

    def test_decision_per_node(self):
        seen = []

        def decide(node):
            seen.append(node.assertion.name)
            return False
        replaced = self.kernel.rules.kernel_assertion_tree_replace_async_nodes_non_atomic(self.tree, decide)
        self.assertIsNot(replaced.check('x'), True)
        self.assertEqual(seen, ['test.ask_human'])
        self.assertFalse(replaced.has_async_nodes)
        self.assertTrue(self.tree.has_async_nodes)                       # исходное не тронуто

    def test_constant_still_works(self):
        replaced = self.kernel.rules.kernel_assertion_tree_replace_async_nodes_non_atomic(self.tree, True)
        self.assertIs(replaced.check('x'), True)

    def test_decision_must_answer_a_bool(self):
        with self.assertRaises(TypeError):
            self.kernel.rules.kernel_assertion_tree_replace_async_nodes_non_atomic(self.tree, lambda node: 'да')

    def test_decision_exception_propagates(self):
        def decide(node):
            raise LookupError('решать нечем')
        with self.assertRaises(LookupError):
            self.kernel.rules.kernel_assertion_tree_replace_async_nodes_non_atomic(self.tree, decide)


class FullRenderParametersTest(RenderContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel(rules_full_render_parameters=True)
        self.set_global(self.kernel, 'root', '/srv')
        self.tree = self.parse(self.kernel, {'assert': 'str.starts_with', 'prefix': '{{global.root}}/data'})

    def test_renderer_substitutes_inside_the_text(self):
        self.assertIs(self.tree.check('/srv/data/x'), True)
        self.assertIsNot(self.tree.check('/srv/other'), True)

    def test_tree_is_not_sync_allowed_and_refused_under_the_lock(self):
        self.assertFalse(self.tree.is_sync_allowed)
        with sync_handler_scope('watcher.on_message'):
            with self.assertRaises(AssertionSyncViolationError):
                self.tree.check('/srv/data/x')

    def test_parameter_world_is_only_globals(self):
        tree = self.parse(self.kernel, {'assert': 'str.value_in', 'values': ['{{global.root}}-{a|a}-{{x}}']})
        self.assertIs(tree.check('/srv-{a|a}-{{x}}'), True)


class FullRenderParametersAsyncTest(RenderAsyncContractCase):
    async def test_async_check_renders_asynchronously(self):
        kernel = self.make_render_kernel(rules_full_render_parameters=True)
        self.set_global(kernel, 'root', '/srv')
        tree = self.parse(kernel, {'assert': 'str.starts_with', 'prefix': '{{global.root}}/data'})
        self.assertIs(await kernel.rules.kernel_check_assertion_tree_async(tree, '/srv/data/y'), True)
