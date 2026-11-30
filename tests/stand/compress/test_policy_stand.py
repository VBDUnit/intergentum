# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""С1 ТЗ `module_compress`: модель политики и дополнения, разбор YAML/TOML, обобщения с клампами, сборка
эффективной политики с дополнениями `.compress`, стоковая политика (концепт и арх справки §3, §3а, §4)."""
import copy
import decimal

from tests._support.world import seeded_random
from tests.stand.compress._support import CompressStandCase, code

#: Наименьшее корректное действие для тестов разбора.
ACTION = {'kind': 'DELETE', 'chunk_assertion': {'assert': 'const.true'},
          'batch_limits': [{'analyzer': 'analyzer_any_constant', 'parameters': {'value': 1},
                            'aggregator': {'kind': 'SUM', 'type': 'int'},
                            'overflow_assertion': {'assert': 'num.greater_than', 'value': 10}}]}
POLICY = {'meta': {'name': 't'}, 'phases': [{'max_iterations': 1, 'actions': [ACTION]}]}


def _action(**fields):
    action = copy.deepcopy(ACTION)
    action.update(fields)
    return action


class ModuleTest(CompressStandCase):
    async def test_loads_with_settings_and_unloads_clean(self):
        state = code('state')
        self.assertEqual(state.SETTINGS.policies.default, 'default')
        self.assertEqual(state.SETTINGS.transaction.on_lost_anchor, 'retry_once')
        self.assertEqual(state.SETTINGS.limits.max_duration_sec, 600)
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notices('modules.registration_auto_removed'), [])


class DefaultPolicyTest(CompressStandCase):
    async def test_stock_policy_is_text_only_extensible_and_resilient(self):
        catalog, model = code('catalog'), code('policy')
        policy = await catalog.resolve_async(self.ctx, None)
        self.assertEqual(policy.name, 'default')
        self.assertTrue(policy.extensible)
        self.assertEqual(policy.on_missing, model.POLICY_MISSING_DEFAULT)
        self.assertEqual(len(policy.phases), 3, 'канон-шкала: замены, дайджест, потери')
        self.assertEqual(catalog.resolve(self.ctx, 'default'), policy, 'синхронный и асинхронный обход — одно')
        for phase in policy.phases:
            for action in phase.actions:
                if action.effector == 'converter_any_llm':
                    self.assertEqual(action.on_missing.processor, model.SKIP_ACTION,
                                     'без LLM действие пропускается, а не заменяет весь текст заглушками')

    async def test_every_tree_of_the_stock_policy_parses_without_issues(self):
        policy = await code('catalog').resolve_async(self.ctx, None)
        trees = [target.chunk_assertion for target in policy.targets]
        for phase in policy.phases:
            for action in phase.actions:
                trees.append(action.chunk_assertion)
                trees.extend(limit.overflow_assertion for limit in action.batch_limits)
        for source in trees:
            tree = self.ctx.kernel_parse_assertion_tree_non_atomic(source, 'structure')
            self.assertEqual(tree.issues, (), source)

    async def test_stock_effectors_named_by_the_policy_exist_except_the_llm(self):
        policy = await code('catalog').resolve_async(self.ctx, None)
        self.assertEqual([target.tokens for target in policy.targets], [True], 'цель — токены любого чанка дверью ядра')
        named = {target.analyzer for target in policy.targets if not target.tokens}
        for phase in policy.phases:
            for action in phase.actions:
                named.add(action.effector)
                named.update(limit.analyzer for limit in action.batch_limits if not limit.tokens)
        missing = {name for name in named if not self.ctx.kernel_effector_exists_atomic(name)}
        self.assertEqual(missing, {'converter_any_llm'})

    async def test_unknown_policy_name(self):
        catalog = code('catalog')
        with self.assertRaises(catalog.PolicyNotFoundError):
            await catalog.resolve_async(self.ctx, 'nope')
        with self.assertRaises(catalog.PolicyNotFoundError):
            await catalog.resolve_async(self.ctx, '../default')


class ParseTest(CompressStandCase):
    MODULES = ('compress',)

    def bad(self, value, fragment):
        model = code('policy')
        with self.assertRaises(model.PolicyError) as caught:
            model.parse_policy(value)
        self.assertIn(fragment, str(caught.exception))

    async def test_minimal_policy_and_defaults(self):
        model = code('policy')
        policy = model.parse_policy(POLICY)
        self.assertFalse(policy.extensible)
        self.assertEqual(policy.phases[0].max_useless_iterations, 5)
        action = policy.phases[0].actions[0]
        self.assertEqual((action.kind, action.effector, action.priority), ('DELETE', None, 100.0))
        self.assertFalse(action.keep_if_meta)
        self.assertIn('|', action.keep_if_meta_template, 'плашка вариативная')

    async def test_structural_errors_name_the_field(self):
        self.bad({'phases': []}, 'хотя бы одна фаза')
        self.bad({**POLICY, 'phasez': []}, 'незнакомые поля')
        self.bad({'phases': [{'actions': [ACTION]}]}, 'phases[0].max_iterations')
        self.bad({'phases': [{'max_iterations': 0, 'actions': [ACTION]}]}, 'не меньше 1')
        self.bad({'phases': [{'max_iterations': 1, 'actions': [_action(batch_limits=[])]}]}, 'хотя бы один триплет')
        self.bad({'phases': [{'max_iterations': 1, 'actions': [_action(kind='MERGE_TO_ONE')]}]}, 'эффектор обязателен')
        self.bad({'phases': [{'max_iterations': 1, 'actions': [_action(kind='SQUASH')]}]}, 'phases[0].actions[0].kind')
        self.bad({'phases': [{'max_iterations': 1, 'actions': [_action(priority='high')]}]}, 'приоритет')
        self.bad({'phases': [{'max_iterations': 1, 'actions': [_action(meta_merge='careful')]}]}, 'незнакомые поля')
        self.bad({'phases': [{'max_iterations': 1, 'actions': [_action(model_selector=5)]}]}, 'model_selector')
        self.bad({**POLICY, 'on_missing': {'assertion': 'assume_zero'}}, 'on_missing.assertion')
        limit = copy.deepcopy(ACTION['batch_limits'][0])
        limit['aggregator'] = {'kind': 'AVG'}
        self.bad({'phases': [{'max_iterations': 1, 'actions': [_action(batch_limits=[limit])]}]}, 'вид обобщения')

    async def test_measure_is_an_analyzer_or_the_kernel_tokens_door(self):
        """Решение архитектора 28.10: цель и триплет мерят анализатором либо дверью ядра «токены чанка» — ровно одно."""
        model = code('policy')
        target = {'chunk_assertion': 'const.true', 'tokens': True, 'aggregator': {'kind': 'SUM'}, 'target_value': 10}
        policy = model.parse_policy({**POLICY, 'targets': [target]})
        self.assertEqual((policy.targets[0].tokens, policy.targets[0].analyzer), (True, None))
        limit = {'tokens': True, 'aggregator': {'kind': 'SUM'}, 'overflow_assertion': ACTION['batch_limits'][0][
            'overflow_assertion']}
        policy = model.parse_policy({'phases': [{'max_iterations': 1, 'actions': [_action(batch_limits=[limit])]}]})
        self.assertTrue(policy.phases[0].actions[0].batch_limits[0].tokens)
        self.bad({**POLICY, 'targets': [{**target, 'analyzer': 'analyzer_text_tokens'}]}, 'ровно одно из двух')
        self.bad({**POLICY, 'targets': [{key: value for key, value in target.items() if key != 'tokens'}]},
                 'ровно одно из двух')
        self.bad({**POLICY, 'targets': [{**target, 'parameters': {'x': 1}}]}, 'параметров нет')
        self.bad({**POLICY, 'targets': [{**target, 'tokens': 'yes'}]}, 'targets[0].tokens')

    async def test_registries_are_not_consulted_when_parsing(self):
        model = code('policy')
        action = _action(kind='REPLACE_EACH', effector='no_such_effector', chunk_assertion={'assert': 'no.such'})
        policy = model.parse_policy({'phases': [{'max_iterations': 1, 'actions': [action]}]})
        self.assertEqual(policy.phases[0].actions[0].effector, 'no_such_effector')

    async def test_target_values_by_type_including_strings(self):
        model = code('policy')

        def target(value, number_type):
            policy = model.parse_policy({**POLICY, 'targets': [{
                'chunk_assertion': 'const.true', 'analyzer': 'analyzer_text_tokens',
                'aggregator': {'kind': 'SUM', 'type': number_type}, 'target_value': value}]})
            return policy.targets[0].target_value

        self.assertEqual(target('2_000', 'int'), 2000)
        self.assertEqual(target(str(2 ** 200), 'int'), 2 ** 200, 'целое больше 64 бит — строкой (TOML)')
        self.assertEqual(target(str(2 ** 300), 'int'), 2 ** 256, 'кламп')
        self.assertEqual(target('1e50', 'decimal'), decimal.Decimal('1e50'))
        self.assertEqual(target('1e500', 'decimal'), decimal.Decimal(10) ** 100)
        self.assertEqual(target(1.5, 'float'), 1.5)
        with self.assertRaises(model.PolicyError):
            target('много', 'int')
        with self.assertRaises(model.PolicyError):
            target('NaN', 'decimal')

    async def test_target_as_a_share_of_the_context_window(self):
        """Решение архитектора 29.10: цель — доля окна контекста; число выходит в прогоне."""
        model = code('policy')
        target = {'chunk_assertion': 'const.true', 'tokens': True, 'aggregator': {'kind': 'SUM'},
                  'target_value': {'of_context_window': 0.1}}
        policy = model.parse_policy({**POLICY, 'targets': [target]})
        self.assertEqual(policy.targets[0].target_value, model.ContextShare(0.1))
        for share in (0, -0.5, 'много', True, None):
            self.bad({**POLICY, 'targets': [{**target, 'target_value': {'of_context_window': share}}]},
                     'of_context_window')
        self.bad({**POLICY, 'targets': [{**target, 'target_value': {'of_context_window': 0.1, 'min': 5}}]},
                 'незнакомые поля')
        self.bad({**POLICY, 'targets': [{**target, 'target_value': {}}]}, 'обязательное поле')

    async def test_input_share_checks_metric_and_bounds(self):
        model = code('policy')
        bounds = {'of_input_tokens': 0.125, 'min_tokens': 2048, 'max_tokens': 16384}
        target = {'chunk_assertion': 'const.true', 'tokens': True, 'aggregator': {'kind': 'SUM'},
                  'target_value': bounds}
        policy = model.parse_policy({**POLICY, 'targets': [target]})
        self.assertEqual(policy.targets[0].target_value, model.InputTokensShare(0.125, 2048, 16384))
        for field, invalid in (('of_input_tokens', float('nan')), ('of_input_tokens', 1.5),
                               ('min_tokens', True), ('max_tokens', 1024)):
            self.bad({**POLICY, 'targets': [{**target, 'target_value': {**bounds, field: invalid}}]}, field)
        self.bad({**POLICY, 'targets': [{**target, 'aggregator': {'kind': 'MAX'}}]}, 'of_input_tokens')

    async def test_missing_behavior_overrides_field_by_field(self):
        model = code('policy')
        action = _action(on_missing={'processor': 'skip_action'})
        policy = model.parse_policy({'on_missing': {'assertion': 'fail_policy'}, 'phases': [
            {'max_iterations': 1, 'on_missing': {'analyzer': 'skip_phase'}, 'actions': [action]}]})
        phase = policy.phases[0]
        effective = policy.missing_for(phase, phase.actions[0])
        self.assertEqual((effective.assertion, effective.analyzer, effective.processor),
                         ('fail_policy', 'skip_phase', 'skip_action'))
        self.assertEqual(effective.stub_template, model.DEFAULT_STUB)
        self.assertEqual(policy.missing_for(phase).processor, 'replace_with_stub', 'без действия — фаза и политика')

    async def test_addition_has_no_policy_floors(self):
        model = code('policy')
        for key in ('phases', 'on_missing', 'max_iterations', 'max_useless_iterations', 'extensible'):
            with self.assertRaises(model.PolicyError) as caught:
                model.parse_addition({'contributions': [{'phase': 1, 'action': ACTION}], key: 1})
            self.assertIn('не политика', str(caught.exception))
        with self.assertRaises(model.PolicyError):
            model.parse_addition({'meta': {'name': 'empty'}})
        with self.assertRaises(model.PolicyError):
            model.parse_addition({'contributions': [{'phase': 0, 'action': ACTION}]})

    async def test_fuzz_only_structural_errors(self):
        """Порча корректной политики — либо разбор, либо `PolicyError`; никаких других исключений."""
        model = code('policy')
        generator = seeded_random(20261027)
        junk = [None, 0, -1, 1.5, '', 'x', [], {}, [1], {'a': 1}, True]
        for _ in range(3000):
            value = copy.deepcopy(POLICY)
            node, spot = value, None
            for _ in range(generator.randint(1, 6)):
                if isinstance(node, dict) and node:
                    key = generator.choice(sorted(node, key=str))
                elif isinstance(node, list) and node:
                    key = generator.randrange(len(node))
                else:
                    break
                spot = (node, key)
                if generator.random() < 0.3 or not isinstance(node[key], (dict, list)):
                    break
                node = node[key]
            if spot is not None:
                spot[0][spot[1]] = generator.choice(junk)
            try:
                model.parse_policy(value)
            except model.PolicyError:
                pass


class MergeTest(CompressStandCase):
    MODULES = ('compress',)

    def policy(self, extensible=True):
        model = code('policy')
        return model.parse_policy({'extensible': extensible, 'targets': [{
            'chunk_assertion': 'const.true', 'analyzer': 'analyzer_text_tokens',
            'aggregator': {'kind': 'SUM'}, 'target_value': 10}], 'phases': [
            {'max_iterations': 1, 'actions': [_action(meta={'name': 'base1'}), _action(meta={'name': 'base2'},
                                                                                         priority=50)]},
            {'max_iterations': 2, 'actions': [_action(meta={'name': 'base3'})]}]})

    def addition(self, *contributions, targets=0):
        model = code('policy')
        return model.parse_addition({'contributions': [
            {'phase': phase, 'action': _action(meta={'name': name}, priority=priority)}
            for phase, name, priority in contributions], 'targets': [{
                'chunk_assertion': 'const.true', 'analyzer': 'x', 'aggregator': {'kind': 'MAX'}, 'target_value': 0}
            for _ in range(targets)]})

    @staticmethod
    def names(phase):
        return [(action.meta['name'], action.source) for action in phase.actions]

    async def test_order_priority_then_base_then_sources_alphabetically(self):
        model = code('policy')
        zeta = self.addition((1, 'z1', 100), (1, 'z2', 200), targets=1)
        alpha = self.addition((1, 'a1', 100), (9, 'a9', 100))
        effective = model.merge(self.policy(), [('zeta', 'z.yaml', zeta), ('alpha', 'a.toml', alpha)])
        self.assertEqual(self.names(effective.phases[0]),
                         [('z2', 'zeta'), ('base1', None), ('a1', 'alpha'), ('z1', 'zeta'), ('base2', None)])
        self.assertEqual(self.names(effective.phases[1]), [('base3', None), ('a9', 'alpha')],
                         'номер фазы больше числа фаз — в последнюю')
        self.assertEqual([target.source for target in effective.targets], [None, 'zeta'], 'цели — конкатенация')
        self.assertEqual([(item.source, item.actions_by_phase, item.targets) for item in effective.composition],
                         [('alpha', (1, 1), 0), ('zeta', (2, 0), 1)])
        again = model.merge(self.policy(), [('alpha', 'a.toml', alpha), ('zeta', 'z.yaml', zeta)])
        self.assertEqual(again, effective, 'порядок сканирования на сборку не влияет')
        self.assertEqual(effective.phases[1].max_iterations, 2, 'лимиты политики не тронуты')

    async def test_not_extensible_is_executed_as_written(self):
        model = code('policy')
        policy = self.policy(extensible=False)
        self.assertIs(model.merge(policy, [('alpha', 'a', self.addition((1, 'a1', 100)))]), policy)


class AdditionsCatalogTest(CompressStandCase):
    async def test_images_addition_is_picked_up_from_its_module(self):
        found = await code('catalog').additions_async(self.ctx)
        sources = [(module, name) for module, name, _addition in found]
        self.assertIn(('images', 'images.compress.toml'), sources)
        images = next(addition for module, _name, addition in found if module == 'images')
        # Цепочки действий по фазам (арх images §6, v26.150): декоды, операция, кодирование — в фазах 1 и 2.
        self.assertEqual(sorted({phase for phase, _action in images.contributions}), [1, 2])
        effective = code('policy').merge(await code('catalog').resolve_async(self.ctx, None), found)
        self.assertIn('images', [item.source for item in effective.composition])

    async def test_broken_addition_is_skipped_with_one_warning(self):
        catalog = code('catalog')
        self.write('.compress/broken.yaml', 'phases: [1]\n')
        self.write('.compress/garbage.toml', 'this is = = not toml\n')
        first = await catalog.additions_async(self.ctx)
        await catalog.additions_async(self.ctx)
        self.assertNotIn('broken.yaml', [name for _m, name, _a in first])
        warned = self.notices(catalog.INVALID)
        self.assertEqual(len(warned), 2, 'по одному на файл, повтор прогона не шумит')
        self.assertTrue(any('broken.yaml' in str(notice.payload) for notice in warned))

    async def test_fragile_addition_warns_but_is_used(self):
        catalog = code('catalog')
        self.write('.compress/fragile.yaml', 'contributions:\n  - phase: 1\n    action:\n      kind: DELETE\n'
                   '      chunk_assertion: const.true\n      on_missing: { assertion: fail_policy }\n'
                   '      batch_limits:\n        - analyzer: analyzer_any_constant\n'
                   '          aggregator: { kind: SUM }\n          overflow_assertion: const.false\n')
        found = await catalog.additions_async(self.ctx)
        self.assertIn('fragile.yaml', [name for _m, name, _a in found])
        self.assertEqual(len(self.notices(catalog.NOT_RESILIENT)), 1)


class AggregatorsTest(CompressStandCase):
    MODULES = ('compress',)

    async def test_clamps_and_types(self):
        agg = code('aggregators')
        D = decimal.Decimal
        self.assertEqual(agg.coerce(2 ** 300, agg.INT), 2 ** 256)
        self.assertEqual(agg.coerce(-2 ** 300, agg.INT), -2 ** 256)
        self.assertEqual(agg.coerce(True, agg.INT), 1)
        self.assertEqual(agg.coerce(2.9, agg.INT), 2)
        self.assertEqual(agg.coerce(float('inf'), agg.INT), 2 ** 256)
        self.assertEqual(agg.coerce(float('nan'), agg.FLOAT), agg.FLOAT_LIMIT, 'неизмеримое — недостигнутое')
        self.assertEqual(agg.coerce(1e300, agg.FLOAT), agg.FLOAT_LIMIT)
        self.assertEqual(agg.coerce(-1e300, agg.FLOAT), -agg.FLOAT_LIMIT)
        self.assertEqual(agg.coerce(D('1e200'), agg.DECIMAL), D(10) ** 100)
        self.assertEqual(agg.coerce(D('1e-150'), agg.DECIMAL), 0)
        self.assertGreaterEqual(agg.coerce(D('1.23e-120'), agg.DECIMAL).as_tuple().exponent, -100)
        self.assertEqual(agg.coerce(0.1, agg.DECIMAL), D('0.1'))
        with self.assertRaises(agg.MetricValueError):
            agg.coerce(None, agg.INT)
        with self.assertRaises(agg.MetricValueError):
            agg.coerce('5', agg.INT)

    async def test_sum_and_max(self):
        agg = code('aggregators')
        total = agg.Aggregator(agg.SUM, agg.INT)
        self.assertEqual(total.aggregate([]), 0)
        self.assertEqual(total.aggregate([1, 2, True]), 4)
        self.assertEqual(total.aggregate([2 ** 255, 2 ** 255, 2 ** 255]), 2 ** 256, 'кламп на каждом шаге')
        biggest = agg.Aggregator(agg.MAX, agg.INT)
        self.assertEqual(biggest.aggregate([]), 0, 'максимум единичек: 0 — чанков нет')
        self.assertEqual(biggest.aggregate([1, 1]), 1)
        self.assertEqual(biggest.aggregate([-5, -3]), -3)
        accumulated = None
        for value in (3, 4):
            accumulated = total.fold(accumulated, value)
        self.assertEqual(total.result(accumulated), 7)
        self.assertEqual(agg.Aggregator(agg.SUM, agg.FLOAT).aggregate([3e38, 3e38]), agg.FLOAT_LIMIT)
        self.assertEqual(agg.Aggregator(agg.SUM, agg.DECIMAL).aggregate([decimal.Decimal('0.1')] * 3),
                         decimal.Decimal('0.3'))
