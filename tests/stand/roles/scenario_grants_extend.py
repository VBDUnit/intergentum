# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «Grant-API: умное расширение, отзыв, туннели, сборщик» (арх модуля §8, §11; канон
v26.116–v26.117; решения архитектора 27.10).

Родословная стенда: агент `top` → инструментальная активность → агент `child` (и второй ребёнок `sibling`). Права на
один тул пересекаются по «И» по всей родословной: расширить ограничение только у ребёнка мало — предок со своим
правом на тот же тул отрежет новое. Поэтому у предков расширение ложится туннелем «(наше И вызывающий — этот
ребёнок)» (`roles.activity_id_is`): ребёнку можно, самому предку — нет."""
from kernel.entities.activity import AgentActivityParams, ToolLaunchParams
from kernel.rules import AssertionContextError, CheckContext
from tests.stand.roles._support import RolesStandCase, as_activity, as_module, role_text

TOOL = 'shelf_read'
TOP_RIGHT = {'tool': TOOL, 'arguments': {'path': {'constraint': 'assert: str.starts_with\nprefix: /data\n'},
                                         'mode': {'constraint': 'assert: const.true\n'}}}
SKILLS = {'assert': 'str.starts_with', 'prefix': '/skills'}


#: Ограничения прочих аргументов нового права — их семантику знает вызывающий (здесь — «режим любой»); словарь, а не
#: функция: функцию в публичную функцию передать нельзя (правило пультов, ТЗ 2.7 §4 Р).
OTHERS = {'mode': {'assert': 'const.true'}}


class ExtendCase(RolesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.top = self.agent()
        self.child = self.descendant(self.top)
        self.sibling = self.descendant(self.top)
        await self.acall('roles_set_tool_grant', self.top, TOOL, TOP_RIGHT, 'add')

    def agent(self):
        with as_module('tester'):
            return self.acts.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams())

    def descendant(self, parent):
        """Агент-потомок: под инструментальной активностью родителя (эмиттер — она)."""
        with as_module('tester'):
            tool = self.acts.kernel_create_tool_activity_atomic(parent, ToolLaunchParams('shelf_plain', ()))
        with as_activity('tester', tool, self.room_id):
            return self.acts.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams())

    def call(self, function, *args, module='skills_like'):
        with as_module(module):
            return self.kernel.modules.kernel_call_module_function_non_atomic('roles', function, *args)

    async def acall(self, function, *args, module='skills_like'):
        with as_module(module):
            return await self.kernel.modules.kernel_call_module_function_async('roles', function, *args)

    async def extend(self, activity_id, allow, argument='path', module='skills_like'):
        return await self.acall('roles_extend_tool_argument_limit', activity_id, TOOL, argument, allow, OTHERS,
                                module=module)

    def retract(self, activity_id, allow, argument='path'):
        return self.call('roles_retract_tool_argument_limit', activity_id, TOOL, argument, allow)

    def allowed(self, activity_id, path):
        with as_module('tester'):
            verdict = self.kernel.modules.kernel_call_module_function_non_atomic(
                'recognizer', 'recognizer_check_tool_call', activity_id, TOOL, {'path': path})
        self.assertTrue(verdict['checked'], verdict)
        return verdict['allowed']

    def constraint(self, activity_id, markers=()):
        grant = self.call('roles_get_tool_grant', activity_id, TOOL, markers)
        return None if grant is None else grant.arguments['path']['constraint']

    def tree(self, activity_id):
        text = self.constraint(activity_id)
        return self.kernel.rules.kernel_serialize_assertion_tree_non_atomic(
            self.kernel.rules.kernel_parse_assertion_tree_non_atomic(text, 'yaml', strict=True), 'structure')

    def texts(self):
        return {activity_id: self.constraint(activity_id) for activity_id in (self.top, self.child, self.sibling)}


class TunnelAssertionTest(ExtendCase):
    def test_the_caller_must_be_one_of_the_ids(self):
        rules = self.kernel.rules
        tree = rules.kernel_parse_assertion_tree_non_atomic(
            {'assert': 'roles.activity_id_is', 'ids': [self.child.value]}, 'structure', strict=True)
        self.assertIs(tree.check('anything', CheckContext(caller=self.child)), True)
        self.assertIsNot(tree.check('anything', CheckContext(caller=self.top)), True, 'другой вызывающий — ложь')
        with self.assertRaises(AssertionContextError, msg='нет вызывающего — ошибка проверки, не ложь'):
            tree.check('anything', CheckContext())


class ExtendValueTest(ExtendCase):
    async def test_a_new_right_and_a_tunnel_at_the_ancestor(self):
        self.assertFalse(self.allowed(self.child, '/x/1'), 'до расширения: у ребёнка права нет')
        await self.extend(self.child, '/x/1')
        self.assertTrue(self.allowed(self.child, '/x/1'), 'ребёнку можно')
        self.assertFalse(self.allowed(self.child, '/x/2'), 'только это значение')
        self.assertFalse(self.allowed(self.top, '/x/1'), 'личная узда предка не мягчеет')
        self.assertFalse(self.allowed(self.sibling, '/x/1'), 'туннель адресен: соседу — нет')
        self.assertTrue(self.allowed(self.top, '/data/a'), 'прежнее у предка живо')
        grant = self.call('roles_get_tool_grant', self.child, TOOL)
        self.assertFalse(grant.extended, 'созданное право — сильное')
        self.assertIn('mode', grant.arguments, 'прочие аргументы — из словаря вызывающего')
        self.assertIn('skills_like', self.call('roles_get_tool_grant', self.top, TOOL).edited_by)

    async def test_others_is_a_dictionary_not_a_function(self):
        grants = self.code('grants')
        for bad in ((lambda name: {'assert': 'const.true'}), 'mode'):
            with self.subTest(bad=bad), self.assertRaises(grants.GrantError):
                await self.acall('roles_extend_tool_argument_limit', self.child, TOOL, 'path', '/x/1', bad)

    async def test_idempotent_and_the_ladder(self):
        await self.extend(self.child, '/x/1')
        before = self.texts()
        await self.extend(self.child, '/x/1')
        self.assertEqual(self.texts(), before, 'уже пропускает — ничего не трогаем')
        await self.extend(self.child, '/x/2')
        tree = self.tree(self.child)
        self.assertEqual(tree['assert'], 'any.value_in', 'лесенка: множество значений, не матрёшка')
        self.assertEqual(sorted(tree['values']), ['/x/1', '/x/2'])
        self.assertTrue(self.allowed(self.child, '/x/2'))

    async def test_an_existing_right_keeps_its_other_arguments(self):
        spec = {'tool': TOOL, 'arguments': {'path': {'constraint': 'assert: str.starts_with\nprefix: /data/own\n'},
                                            'mode': {'constraint': 'assert: any.value_in\nvalues: [fast]\n'}}}
        await self.acall('roles_set_tool_grant', self.child, TOOL, spec, 'add')
        await self.extend(self.child, '/x/1')
        grant = self.call('roles_get_tool_grant', self.child, TOOL)
        self.assertIn('fast', grant.arguments['mode']['constraint'], 'остальные аргументы не тронуты')
        tree = self.tree(self.child)
        self.assertEqual((tree['assert'], tree['n']), ('bool.at_least_n', 1), 'прежнее ИЛИ наше — плоский список')
        self.assertTrue(self.allowed(self.child, '/x/1'))
        self.assertTrue(self.allowed(self.child, '/data/own/a'))

    async def test_the_role_right_of_the_ancestor_is_extended_too(self):
        self.allow_loud('roles.duplicate_tool_right')        # у предка вольное право и роль на shelf_read — нарочно
        tools = ('tools:\n  - tool: shelf_read\n    arguments:\n      path:\n        constraint: |\n'
                 '          assert: str.starts_with\n          prefix: /role\n      mode:\n        constraint: |\n'
                 '          assert: const.true\n')
        path = self.put_role('lead.md', role_text('lead', tools=tools))
        await self.call_async('roles_set', self.top, 'lead')
        await self.extend(self.child, '/x/1')
        self.assertTrue(self.allowed(self.child, '/x/1'), 'ролевое право предка тоже несёт туннель')
        self.assertIn('roles.activity_id_is', self.constraint(self.top, {'role_filepath': path}))


class ExtendConditionTest(ExtendCase):
    async def test_a_condition_is_one_flat_branch(self):
        await self.extend(self.child, SKILLS)
        self.assertTrue(self.allowed(self.child, '/skills/a/SKILL.md'))
        self.assertFalse(self.allowed(self.top, '/skills/a/SKILL.md'))
        before = self.texts()
        await self.extend(self.child, SKILLS)
        self.assertEqual(self.texts(), before, 'условие уже стоит веткой — ничего')

    async def test_tunnels_are_compacted(self):
        await self.extend(self.child, SKILLS)
        await self.extend(self.sibling, SKILLS)
        tree = self.tree(self.top)
        tunnels = [branch for branch in tree['inners'] if branch['assert'] == 'bool.all']
        self.assertEqual(len(tunnels), 1, 'тот же туннель, множество id')
        self.assertEqual(sorted(tunnels[0]['inners'][1]['ids']), sorted((self.child.value, self.sibling.value)))
        self.assertTrue(self.allowed(self.sibling, '/skills/b'))

    async def test_concurrent_extends_of_one_ancestor_both_land(self):
        import asyncio
        await asyncio.gather(self.extend(self.child, SKILLS), self.extend(self.sibling, SKILLS, module='graphs_like'))
        self.assertTrue(self.allowed(self.child, '/skills/a'))
        self.assertTrue(self.allowed(self.sibling, '/skills/a'), 'CAS-петля: затёртая добавка легла повтором')


class RefusalTest(ExtendCase):
    async def test_a_deny_up_the_chain_refuses_and_writes_nothing(self):
        await self.acall('roles_set_tool_grant', self.top, TOOL, {'tool': TOOL, 'deny': True}, 'add', False,
                         {'note': 'deny'})
        before = self.texts()
        reason = self.call('roles_check_extend_tool_argument_limit', self.child, TOOL, 'path', '/x/1')
        self.assertIsInstance(reason, str)
        with self.assertRaises(ValueError):
            await self.extend(self.child, '/x/1')
        self.assertEqual(self.texts(), before)

    async def test_dry_run_writes_nothing(self):
        before = self.texts()
        self.assertIsNone(self.call('roles_check_extend_tool_argument_limit', self.child, TOOL, 'path', '/x/1'))
        self.assertEqual(self.texts(), before)

    async def test_unknown_argument_and_uses_are_refused(self):
        with self.assertRaises(ValueError):
            await self.extend(self.child, '/x/1', argument='nope')
        spec = {'tool': TOOL, 'arguments': {'path': {'constraint': 'assert: const.true\n', 'uses': ['mode']},
                                            'mode': {'constraint': 'assert: const.true\n'}}}
        await self.acall('roles_set_tool_grant', self.child, TOOL, spec, 'add')
        self.assertIsInstance(self.call('roles_check_extend_tool_argument_limit', self.child, TOOL, 'path', '/x/1'),
                              str, 'ограничение со ссылками на другие аргументы — честный отказ')


class RetractTest(ExtendCase):
    async def test_retract_value_removes_the_created_right_and_the_tunnel(self):
        top_before = self.constraint(self.top)
        await self.extend(self.child, '/x/1')
        outcome = self.retract(self.child, '/x/1')
        self.assertEqual(outcome.status, 'retracted')
        self.assertIsNone(self.call('roles_get_tool_grant', self.child, TOOL), 'ограничений не осталось — права нет')
        self.assertEqual(self.tree_text(self.top), self.tree_text_of(top_before), 'туннель снят')
        self.assertFalse(self.allowed(self.child, '/x/1'))

    async def test_retract_of_a_compacted_tunnel_keeps_the_neighbour(self):
        await self.extend(self.child, SKILLS)
        await self.extend(self.sibling, SKILLS)
        outcome = self.retract(self.child, SKILLS)
        self.assertEqual(outcome.status, 'retracted_no_guarantee', 'условие: гарантий итогового запрета нет')
        self.assertFalse(self.allowed(self.child, '/skills/a'))
        self.assertTrue(self.allowed(self.sibling, '/skills/a'), 'сосед по туннелю цел')

    async def test_a_handwritten_branch_is_not_ours(self):
        spec = {'tool': TOOL, 'arguments': {'path': {'constraint': 'assert: str.starts_with\nprefix: /x\n'},
                                            'mode': {'constraint': 'assert: const.true\n'}}}
        await self.acall('roles_set_tool_grant', self.child, TOOL, spec, 'add')
        await self.acall('roles_set_tool_grant', self.top, TOOL, dict(TOP_RIGHT, arguments=dict(
            TOP_RIGHT['arguments'], path={'constraint': 'assert: const.true\n'})), 'replace')
        await self.extend(self.child, '/y/1')
        outcome = self.retract(self.child, '/x/1')
        self.assertEqual(outcome.status, 'refused', 'не наша форма — реверсить не умеем')
        await self.extend(self.child, '/x/1')                # уже пропускает — не пишется ничего
        self.assertEqual(self.retract(self.child, '/x/1').status, 'refused')
        self.assertEqual(self.retract(self.child, '/y/1').status, 'retracted')
        self.assertTrue(self.allowed(self.child, '/x/a'), 'рукописная ветка жива')

    async def test_still_allowed_outcome(self):
        await self.extend(self.child, '/x/1')
        await self.extend(self.child, {'assert': 'str.starts_with', 'prefix': '/x'})
        outcome = self.retract(self.child, '/x/1')
        self.assertEqual(outcome.status, 'still_allowed', 'другая ветка разрешает то же')

    async def test_nothing_to_retract(self):
        self.assertEqual(self.retract(self.child, '/x/1').status, 'refused')

    def tree_text(self, activity_id):
        return self.tree_text_of(self.constraint(activity_id))

    def tree_text_of(self, text):
        rules = self.kernel.rules
        return rules.kernel_serialize_assertion_tree_non_atomic(
            rules.kernel_parse_assertion_tree_non_atomic(text, 'yaml', strict=True), 'yaml')


class CollectorTest(ExtendCase):
    async def test_dead_tunnels_are_cleaned_only_past_the_threshold(self):
        gc = self.code('tunnel_gc')
        await self.extend(self.child, SKILLS)
        await self.extend(self.sibling, SKILLS)
        self.assertTrue(gc.running(), 'первый туннель запустил тикер')
        with as_module('tester'):
            self.acts.kernel_delete_activity_atomic(self.child)
        settings = self.code('state').SETTINGS.gc
        settings.suspects_threshold = 64
        report = await gc.tick_async()
        self.assertEqual(report.suspects, 1)
        self.assertFalse(report.checked, 'подозреваемых не больше порога — мирового чека нет')
        self.assertIn(self.child.value, self.constraint(self.top))
        settings.suspects_threshold = 0
        report = await gc.tick_async()
        self.assertTrue(report.checked)
        self.assertEqual(report.cleaned, 1)
        text = self.constraint(self.top)
        self.assertNotIn(self.child.value, text, 'мёртвый id вынут из туннеля')
        self.assertIn(self.sibling.value, text, 'живой сосед цел')
        self.assertTrue(self.allowed(self.sibling, '/skills/a'))

    async def test_without_tunnels_there_is_no_ticker(self):
        self.assertFalse(self.code('tunnel_gc').running())
