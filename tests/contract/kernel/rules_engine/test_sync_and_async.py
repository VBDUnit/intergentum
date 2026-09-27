# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.9 §3 п.6–8: принуждение `sync_allowed`, асинхронный вид, чистота тела под замком (концепт 042
«Синхронная безопасность»; арх 042 §5, §cb; арх 040 §2 З-10; записка §3).

Дерево с не-sync узлом из синхронного обработчика или атомарной операции → диагностируемая ошибка с именами;
вне их — проходит. Асинхронный вид: синхронный прогон на async-узле спрашивает `can_run_sync` — «да» → готовый
вердикт, «нет» → ошибка (не молчаливый пропуск); асинхронный прогон — полная проверка. Тело, зовущее
неатомарный акт, из-под замка ловится гейтом З-10 — исключение пролетает третьим исходом.
"""
from kernel.acts.model import KIND_BARE, SYNC
from kernel.atomic import KernelGateError, atomic_operation, sync_handler_scope
from kernel.rules import AssertionSyncViolationError, AsyncAssertionInSyncCheckError
from tests.contract.kernel.rules_engine._support import RulesAsyncContractCase, RulesContractCase


def _slow_leaf(argument):
    return True


class _Operation:
    """Атомарная операция теста: тело проверяется под замком ядра с флагом атомарной операции."""

    def __init__(self, kernel):
        self._kernel = kernel

    @atomic_operation('test.rules_check')
    def run_atomic(self, fn):
        return fn()


class SyncEnforcementTest(RulesContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_rules_kernel()
        self.register(self.kernel, 'test.slow', _slow_leaf, sync_allowed=False)
        self.slow = self.parse(self.kernel, {'assert': 'bool.all', 'inners': [
            {'assert': 'const.true'}, {'assert': 'test.slow'}]}, name='дерево прав')
        self.fast = self.parse(self.kernel, {'assert': 'str.contains', 'fragment': 'a'})

    def test_flag_is_the_and_of_all_nodes(self):
        self.assertFalse(self.slow.is_sync_allowed)
        self.assertTrue(self.fast.is_sync_allowed)

    def test_non_sync_tree_in_sync_handler_is_refused_with_names(self):
        with sync_handler_scope('права.перед_актом'):
            with self.assertRaises(AssertionSyncViolationError) as caught:
                self.slow.check('x')
            self.assertIs(self.fast.check('abc'), True)
        text = str(caught.exception)
        self.assertIn('дерево прав', text)
        self.assertIn('права.перед_актом', text)
        self.assertIn('test.slow', text)

    def test_non_sync_tree_in_atomic_operation_is_refused(self):
        operation = _Operation(self.kernel)
        with self.assertRaises(AssertionSyncViolationError) as caught:
            operation.run_atomic(lambda: self.slow.check('x'))
        self.assertIn('test.rules_check', str(caught.exception))
        self.assertIs(operation.run_atomic(lambda: self.fast.check('abc')), True)

    def test_outside_sync_contexts_any_tree_runs(self):
        self.assertIs(self.slow.check('x'), True)

    def test_body_calling_a_non_atomic_act_is_caught_under_the_lock(self):
        kernel = self.kernel

        def touch(value):
            return value
        kernel.acts.kernel_register_act_atomic('test.world.touch', touch, (), (), SYNC, 'трогает мир',
                                               kind=KIND_BARE)

        def impure(argument):
            return kernel.acts.kernel_get_act_atomic('test.world.touch').run(argument).value is True
        self.register(kernel, 'test.impure', impure)          # автор солгал про sync_allowed
        tree = self.parse(kernel, {'assert': 'test.impure'})
        with self.assertRaises(KernelGateError):
            _Operation(kernel).run_atomic(lambda: tree.check(True))
        self.assertIs(tree.check(True), True)                 # вне замка тот же акт легален


class _Verdicts:
    """Готовые вердикты асинхронного утверждения теста: есть — синхронный ответ возможен."""

    def __init__(self):
        self.ready = {}
        self.asked = []


def _register_async(case, kernel, verdicts, name='test.ask_human'):
    def can_run_sync(argument):
        return argument in verdicts.ready

    def body(argument):
        return verdicts.ready[argument]

    async def body_async(argument):
        verdicts.asked.append(argument)
        return argument == 'разрешено'
    return case.register(kernel, name, body, sync_allowed=True, can_run_sync=can_run_sync, body_async=body_async)


class AsyncViewSyncSideTest(RulesContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_rules_kernel()
        self.verdicts = _Verdicts()
        _register_async(self, self.kernel, self.verdicts)
        self.tree = self.parse(self.kernel, {'assert': 'bool.all', 'inners': [
            {'assert': 'str.length_in_range', 'min': 1, 'max': 100}, {'assert': 'test.ask_human'}]})

    def test_tree_knows_its_async_nodes(self):
        rules = self.kernel.rules
        self.assertTrue(self.tree.has_async_nodes)
        self.assertTrue(rules.kernel_assertion_tree_has_async_nodes_atomic(self.tree))
        self.assertFalse(self.tree.can_run_sync())
        plain = self.parse(self.kernel, {'assert': 'const.true'})
        self.assertFalse(rules.kernel_assertion_tree_has_async_nodes_atomic(plain))
        self.assertTrue(plain.can_run_sync())

    def test_sync_run_without_ready_verdict_is_an_error(self):
        with self.assertRaises(AsyncAssertionInSyncCheckError) as caught:
            self.tree.check('вопрос')
        self.assertIn('test.ask_human', str(caught.exception))

    def test_sync_run_with_ready_verdict_takes_it(self):
        self.verdicts.ready['вопрос'] = True
        self.assertIs(self.tree.check('вопрос'), True)
        self.verdicts.ready['вопрос'] = 'человек отказал'
        self.assertEqual(self.tree.check('вопрос')[1:], ['человек отказал'])

    def test_sync_run_passes_when_the_async_branch_decides_nothing(self):
        """Логика Клини (вердикт к отчёту 1.9, вопрос 2): `синх || асинх` синхронно — истина, если синхронная ветка
        верна; иначе ответ зависит от асинхронной, и без готового вердикта — ошибка. Порядок веток не важен."""
        for first, second in (('sync', 'async'), ('async', 'sync')):
            with self.subTest(order=(first, second)):
                branches = {'sync': {'assert': 'str.contains', 'fragment': 'ok'}, 'async': {'assert': 'test.ask_human'}}
                tree = self.parse(self.kernel, {'assert': 'bool.at_least_n', 'n': 1,
                                                'inners': [branches[first], branches[second]]})
                self.assertIs(tree.check('ok, вопрос'), True)
                with self.assertRaises(AsyncAssertionInSyncCheckError):
                    tree.check('вопрос')

    def test_async_nodes_replaced_by_a_constant(self):
        rules = self.kernel.rules
        denied = rules.kernel_assertion_tree_replace_async_nodes_non_atomic(self.tree, False)
        allowed = rules.kernel_assertion_tree_replace_async_nodes_non_atomic(self.tree, True)
        self.assertFalse(denied.has_async_nodes)
        self.assertIsNot(denied.check('вопрос'), True)
        self.assertIs(allowed.check('вопрос'), True)
        self.assertTrue(self.tree.has_async_nodes)            # исходное дерево не тронуто


class AsyncViewAsyncSideTest(RulesAsyncContractCase):
    async def test_async_run_does_the_full_check(self):
        kernel = self.make_rules_kernel()
        verdicts = _Verdicts()
        _register_async(self, kernel, verdicts)
        tree = self.parse(kernel, {'assert': 'bool.all', 'inners': [
            {'assert': 'str.length_in_range', 'min': 1, 'max': 100}, {'assert': 'test.ask_human'}]})
        self.assertIs(await tree.check_async('разрешено'), True)
        self.assertIsNot(await kernel.rules.kernel_check_assertion_tree_async(tree, 'запрещено'), True)
        self.assertEqual(verdicts.asked, ['разрешено', 'запрещено'])

    async def test_async_run_handles_plain_trees(self):
        kernel = self.make_rules_kernel()
        tree = self.parse(kernel, {'assert': 'str.contains', 'fragment': 'a'})
        self.assertIs(await tree.check_async('abc'), True)
        self.assertIsNot(await tree.check_async('xyz'), True)
