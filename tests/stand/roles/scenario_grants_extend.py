# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «Grant-API: умное расширение и отзыв» (арх модуля §8; канон v26.116–v26.117; решения
архитектора 27.10; ограничения предков — только для слабых прав, решение владельца 05.11–06.11).

Родословная стенда: агент `top` → инструментальная активность → агент `child` (и второй ребёнок `sibling`). Сильное
право цели проверяется только правами её ленты: расширение правит только цель, права предков не трогаются (туннелей
нет). У цели на тул только слабое право — расширение честно отказывает: потолок слабого — сильное право выше."""
import importlib.util

from kernel.entities.activity import AgentActivityParams, ToolLaunchParams
from kernel.entities.meta import AREA_SEMILOCAL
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


class ExtendValueTest(ExtendCase):
    async def test_a_new_right_and_the_ancestor_is_not_touched(self):
        top_before = self.constraint(self.top)
        edited_before = self.call('roles_get_tool_grant', self.top, TOOL).edited_by
        self.assertFalse(self.allowed(self.child, '/x/1'), 'до расширения: у ребёнка права нет')
        await self.extend(self.child, '/x/1')
        self.assertTrue(self.allowed(self.child, '/x/1'), 'ребёнку можно')
        self.assertFalse(self.allowed(self.child, '/x/2'), 'только это значение')
        self.assertFalse(self.allowed(self.top, '/x/1'), 'предку — нет')
        self.assertFalse(self.allowed(self.sibling, '/x/1'), 'соседу — нет')
        self.assertTrue(self.allowed(self.top, '/data/a'), 'прежнее у предка живо')
        grant = self.call('roles_get_tool_grant', self.child, TOOL)
        self.assertFalse(grant.extended, 'созданное право — сильное')
        self.assertIn('mode', grant.arguments, 'прочие аргументы — из словаря вызывающего')
        self.assertEqual(self.constraint(self.top), top_before, 'право предка не тронуто')
        self.assertEqual(self.call('roles_get_tool_grant', self.top, TOOL).edited_by, edited_before)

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

    async def test_the_role_right_of_the_ancestor_is_not_touched(self):
        self.allow_loud('roles.duplicate_tool_right')        # у предка вольное право и роль на shelf_read — нарочно
        tools = ('tools:\n  - tool: shelf_read\n    arguments:\n      path:\n        constraint: |\n'
                 '          assert: str.starts_with\n          prefix: /role\n      mode:\n        constraint: |\n'
                 '          assert: const.true\n')
        path = self.put_role('lead.md', role_text('lead', tools=tools))
        await self.call_async('roles_set', self.top, 'lead')
        before = self.constraint(self.top, {'role_filepath': path})
        await self.extend(self.child, '/x/1')
        self.assertTrue(self.allowed(self.child, '/x/1'), 'ролевое право предка ребёнку не помеха')
        self.assertEqual(self.constraint(self.top, {'role_filepath': path}), before)


class ExtendConditionTest(ExtendCase):
    async def test_a_condition_is_one_flat_branch(self):
        await self.extend(self.child, SKILLS)
        self.assertTrue(self.allowed(self.child, '/skills/a/SKILL.md'))
        self.assertFalse(self.allowed(self.top, '/skills/a/SKILL.md'))
        before = self.texts()
        await self.extend(self.child, SKILLS)
        self.assertEqual(self.texts(), before, 'условие уже стоит веткой — ничего')

    async def test_concurrent_extends_of_one_target_both_land(self):
        import asyncio
        await self.extend(self.child, '/x/0')                # право создано: дальше обе — правкой одного сообщения
        await asyncio.gather(self.extend(self.child, SKILLS), self.extend(self.child, '/x/1', module='graphs_like'))
        self.assertTrue(self.allowed(self.child, '/skills/a'))
        self.assertTrue(self.allowed(self.child, '/x/1'), 'CAS-петля: затёртая добавка легла повтором')


class WeakTargetTest(ExtendCase):
    """У цели на тул только слабое право: его потолок — сильное право выше; расширить у цели нельзя — честный отказ."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        spec = {'tool': TOOL, 'arguments': {'path': {'constraint': 'assert: str.starts_with\nprefix: /data/w\n'},
                                            'mode': {'constraint': 'assert: const.true\n'}}}
        await self.acall('roles_set_tool_grant', self.child, TOOL, spec, 'add', True)

    async def test_extending_a_weak_only_right_is_refused_and_writes_nothing(self):
        before = self.texts()
        reason = self.call('roles_check_extend_tool_argument_limit', self.child, TOOL, 'path', '/x/1')
        self.assertIsInstance(reason, str)
        self.assertIn('слаб', reason)
        with self.assertRaises(ValueError):
            await self.extend(self.child, '/x/1')
        self.assertEqual(self.texts(), before)
        self.assertFalse(self.allowed(self.child, '/x/1'))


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
    async def test_retract_value_removes_the_created_right(self):
        top_before = self.constraint(self.top)
        await self.extend(self.child, '/x/1')
        outcome = self.retract(self.child, '/x/1')
        self.assertEqual(outcome.status, 'retracted')
        self.assertIsNone(self.call('roles_get_tool_grant', self.child, TOOL), 'ограничений не осталось — права нет')
        self.assertEqual(self.tree_text(self.top), self.tree_text_of(top_before), 'предок не тронут')
        self.assertFalse(self.allowed(self.child, '/x/1'))

    async def test_retract_of_a_condition_keeps_the_neighbour(self):
        await self.extend(self.child, SKILLS)
        await self.extend(self.sibling, SKILLS)
        outcome = self.retract(self.child, SKILLS)
        self.assertEqual(outcome.status, 'retracted_no_guarantee', 'условие: гарантий итогового запрета нет')
        self.assertFalse(self.allowed(self.child, '/skills/a'))
        self.assertTrue(self.allowed(self.sibling, '/skills/a'), 'у соседа своё право')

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


class NoTunnelsTest(ExtendCase):
    """Туннелей нет: ни утверждения `roles.activity_id_is`, ни сборщика, ни его настроек."""

    def test_no_tunnel_assertion_collector_or_settings(self):
        self.assertFalse(self.kernel.rules.kernel_assertion_exists_atomic('roles.activity_id_is'))
        self.assertIsNone(importlib.util.find_spec('modules.roles.tunnel_gc'))
        self.assertFalse(hasattr(self.code('state').SETTINGS, 'gc'))


SCOPE = 'shelf_scope'
SCOPE_RIGHT = {'tool': SCOPE, 'arguments': {'path': {'constraint': 'assert: str.starts_with\nprefix: /data\n'}}}
#: Тул с секретным аргументом: по его праву видно, что дописку модуля переживает пересборка (`DescriptionRefreshTest`).
SECRET = 'shelf_secret'
SECRET_RIGHT = {'tool': SECRET, 'arguments': {
    'path': {'constraint': 'assert: str.starts_with\nprefix: /data\n'},
    'password': {'constraint': 'assert: str.length_in_range\nmin: 1\nmax: 1992\n'}}}


class DescriptionRefreshTest(ExtendCase):
    """Письмо сессии модулей 10.11 (решение владельца): после расширения и отзыва права описание тула и описания
    аргументов пересобираются тем же рендером, что при сборке роли, с новыми деревьями и с той же детализацией —
    ключи `{{…}}`, зависящие от прав, не застывают на моменте сборки."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.acall('roles_set_tool_grant', self.top, SCOPE, SCOPE_RIGHT, 'add')

    def grant_text(self, tool=SCOPE):
        with as_module('tester'):
            for message in self.acts.kernel_get_feed_snapshot_non_atomic(self.top).messages:
                text = ''.join(chunk.text for chunk in message.chunks if hasattr(chunk, 'text'))
                if text.startswith(f'tool: {tool}\n'):
                    return message, text
        self.fail(f'права на тул {tool} нет')

    def description(self, tool=SCOPE):
        _message, text = self.grant_text(tool)
        return self.kernel.kernel_parse_strict_yaml_non_atomic(text)[0]

    async def extend_scope(self):
        return await self.acall('roles_extend_tool_argument_limit', self.top, SCOPE, 'path', SKILLS, None)

    def notice(self):
        return self.code('state').SETTINGS.descriptions.secret_notice

    async def test_the_secret_notice_survives_the_rerender(self):
        """Пересборка права после расширения ограничения идёт тем же `right_async`, что и сборка роли, — дописка
        модуля о секретных аргументах появляется заново, а не застывает и не теряется (ТЗ
        `TZ_secret_placeholder_single_source` §5, решение владельца 15.11)."""
        await self.acall('roles_set_tool_grant', self.top, SECRET, SECRET_RIGHT, 'add')
        self.assertIn(self.notice(), self.description(SECRET)['description'])
        await self.acall('roles_extend_tool_argument_limit', self.top, SECRET, 'path', SKILLS, None)
        after = self.description(SECRET)
        self.assertIn('/skills', after['arguments']['path']['description'], 'описание аргумента пересобрано')
        self.assertIn(self.notice(), after['description'], 'напоминание дописано снова')

    async def test_extend_rerenders_the_tool_and_argument_descriptions(self):
        before = self.description()
        self.assertIn('/data', before['description'])
        self.assertNotIn('/skills', before['description'])
        await self.extend_scope()
        after = self.description()
        self.assertIn('/skills', after['description'], 'описание тула пересобрано по новому дереву')
        self.assertIn('/data', after['description'])
        self.assertIn('/skills', after['arguments']['path']['description'], 'и описание аргумента')

    async def test_retract_rerenders_back(self):
        await self.extend_scope()
        self.assertIn('/skills', self.description()['description'])
        self.call('roles_retract_tool_argument_limit', self.top, SCOPE, 'path', SKILLS)
        await self.wait_for(lambda: '/skills' not in self.description()['description'], 5)
        self.assertNotIn('/skills', self.description()['arguments']['path']['description'])

    async def test_the_detail_level_of_the_message_is_kept(self):
        snapshot, _text = self.grant_text()
        with as_module('roles'):
            self.acts.kernel_get_message_atomic(self.top, snapshot.id).meta.set(AREA_SEMILOCAL, 'roles.lod', 0.0)
        await self.extend_scope()
        description = self.description()['description']
        self.assertNotIn('in full', description, 'детализация сообщения — прежняя (наименьшая)')
        self.assertIn('/skills', description)
