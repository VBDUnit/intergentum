# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «тулы» (ТЗ 2.5 §2.9; арх модуля §7, канон v26.69): `list_roles`, `set_role`,
`assign_role` / `assign_role_interroom`, `remove_role`, `revoke_role` / `revoke_role_interroom`, `get_role`,
`get_agent_role`, `find_agents_by_role`. Тексты ответов — по-английски (их читает модель); отказ по вине вызвавшего —
текстом ответа, не ошибкой тела; повтор той же роли с теми же параметрами — ничего не делать и пометить ответ
`tool_noop=true` (реестр 120); тулы без `_interroom` не видят за границу своей комнаты."""
from kernel.entities.activity import AgentActivityParams
from kernel.modules import FUNCTION_NON_ATOMIC
from kernel.tools.model import OUTCOME_RESULT, OUTCOME_VOID
from tests.stand.roles._support import MODULE, TESTER, RolesStandCase, as_module, role_text

ROLE_TOOLS = ('list_roles', 'set_role', 'assign_role', 'assign_role_interroom', 'remove_role', 'revoke_role',
              'revoke_role_interroom', 'get_role', 'get_agent_role', 'find_agents_by_role')
INTERROOM = ('assign_role', 'assign_role_interroom', 'revoke_role', 'revoke_role_interroom')


def noop(outcome):
    found, value = outcome.message.meta.find_visible('tool_noop')
    return found and value is True


class ToolsCase(RolesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.coding = self.put_role('coding.md', role_text('coding', prose='You code {{task|well}}.\n'))
        self.review = self.put_role('review.md', role_text('review', prose='You review.\n'))
        self.worker = self.agent(self.kernel, self.room_id)

    async def ok(self, emitter_id, name, arguments=()):
        outcome = await self.tool(emitter_id, name, arguments)
        self.assertIn(outcome.outcome, (OUTCOME_RESULT, OUTCOME_VOID), outcome.text)   # «уже было» — void: ответ кладёт тело
        self.assertIsNone(outcome.error_text)
        return outcome

    def identify(self, activity_id):
        return self.call_atomic('roles_identify', activity_id)

    def nested_agent(self):
        """Агент во вложенной комнате (комната — ребёнок корневой нашей)."""
        with as_module(TESTER):
            room_id = self.acts.kernel_create_agent_room_atomic(self.root, AgentActivityParams())
            return self.acts.kernel_get_activity_info_atomic(room_id).root_activity_id


class RegistrationTest(ToolsCase):
    async def test_agent_creators_do_not_send_the_caller_to_wait(self):
        """ТЗ контракта вызова §8.1: ответ агента приходит сам (пересылка) — описание не зовёт ждать его тулом
        ожидания, которого у роли может не быть."""
        for name in ('create_agent', 'create_agent_extended', 'create_agent_room'):
            with self.subTest(name):
                info, _alias = self.tools.kernel_find_tool_atomic(name, False)
                self.assertNotIn('wait_agent', info.description['en'])
                self.assertNotIn('wait_agent', info.description['ru'])
                self.assertIn('comes', info.description['en'])

    async def test_registered_with_flags_and_timeouts(self):
        for name in ROLE_TOOLS:
            with self.subTest(name):
                info, _alias = self.tools.kernel_find_tool_atomic(name, False)
                self.assertEqual(info.owner, MODULE)
                self.assertEqual(info.default_timeout, 600)
                self.assertEqual(info.group, 'roles')
                self.assertIn('ru', info.description)
                self.assertIn('en', info.description)
        for name in INTERROOM:
            with self.subTest(name):
                info, _alias = self.tools.kernel_find_tool_atomic(name, False)
                self.assertIn(('only_direct_resolution', True), info.meta)
        for name in ('assign_role_interroom', 'revoke_role_interroom'):
            self.assertTrue(self.tools.kernel_find_tool_atomic(name, False)[0].external, 'запрос покидает процесс')


class OwnRoleTest(ToolsCase):
    async def test_set_get_remove_own_role(self):
        outcome = await self.ok(self.worker, 'set_role', (('role', 'coding'),))
        self.assertIn('coding', outcome.text)
        self.assertFalse(noop(outcome))
        self.assertEqual(self.identify(self.worker), ('coding', self.coding))
        self.assertIn('coding', (await self.ok(self.worker, 'get_role')).text)
        self.assertFalse(noop(await self.ok(self.worker, 'remove_role')))
        self.assertIsNone(self.identify(self.worker))
        self.assertIn('no role', (await self.ok(self.worker, 'get_role')).text)

    async def test_same_role_same_params_is_noop(self):
        await self.ok(self.worker, 'set_role', (('role', 'coding'), ('params', 'task: tests')))
        again = await self.ok(self.worker, 'set_role', (('role', 'CODING'), ('params', 'task: tests')))
        self.assertTrue(noop(again))
        other = await self.ok(self.worker, 'set_role', (('role', 'coding'), ('params', 'task: docs')))
        self.assertFalse(noop(other), 'другие параметры — замена')
        self.assertIn('You code docs.\n', [m.chunks_non_atomic()[0].text
                                           for m in self.acts.kernel_get_feed_messages_non_atomic(self.worker)])

    async def test_remove_without_role_is_noop(self):
        self.assertTrue(noop(await self.ok(self.worker, 'remove_role')))

    async def test_refusals_are_answers(self):
        self.allow_loud('roles.role_not_found')
        outcome = await self.ok(self.worker, 'set_role', (('role', 'nobody'),))
        self.assertIn('nobody', outcome.text)
        bad = await self.ok(self.worker, 'set_role', (('role', 'coding'), ('params', '[not a dict]')))
        self.assertIn('params', bad.text)
        self.assertIsNone(self.identify(self.worker))


class OtherAgentTest(ToolsCase):
    async def test_assign_get_revoke_in_own_room(self):
        target = (('target_activity_id', self.worker.value),)
        await self.ok(self.root, 'assign_role', target + (('role', 'review'),))
        self.assertEqual(self.identify(self.worker), ('review', self.review))
        self.assertTrue(noop(await self.ok(self.root, 'assign_role', target + (('role', 'review'),))))
        self.assertIn('review', (await self.ok(self.root, 'get_agent_role', target)).text)
        await self.ok(self.root, 'revoke_role', target)
        self.assertIsNone(self.identify(self.worker))
        self.assertTrue(noop(await self.ok(self.root, 'revoke_role', target)))

    async def test_room_border_is_a_horizon(self):
        far = self.nested_agent()
        target = (('target_activity_id', far.value),)
        refused = await self.ok(self.root, 'assign_role', target + (('role', 'review'),))
        self.assertIn('_interroom', refused.text)
        self.assertIsNone(self.identify(far))
        await self.ok(self.root, 'assign_role_interroom', target + (('role', 'review'),))
        self.assertEqual(self.identify(far), ('review', self.review))
        self.assertTrue(noop(await self.ok(self.root, 'assign_role_interroom', target + (('role', 'review'),))))
        refused = await self.ok(self.root, 'revoke_role', target)
        self.assertEqual(self.identify(far), ('review', self.review))
        await self.ok(self.root, 'revoke_role_interroom', target)
        self.assertIsNone(self.identify(far))

    async def test_bad_target_is_an_answer(self):
        outcome = await self.ok(self.root, 'assign_role', (('target_activity_id', 'nonsense'), ('role', 'review')))
        self.assertIn('nonsense', outcome.text)

    async def test_target_must_be_an_agent(self):
        outcome = await self.ok(self.root, 'assign_role', (('target_activity_id', self.room_id.value), ('role', 'review')))
        self.assertIsNone(self.identify(self.root))
        self.assertTrue(outcome.text)


class ListAndFindTest(ToolsCase):
    async def test_list_roles(self):
        text = (await self.ok(self.worker, 'list_roles')).text
        self.assertIn('coding', text)
        self.assertIn('Description of review', text)

    async def test_find_agents_by_role_in_own_room_only(self):
        other = self.agent(self.kernel, self.room_id)
        far = self.nested_agent()
        for agent in (self.worker, other, far):
            await self.call_async('roles_set', agent, 'coding')
        text = (await self.ok(self.root, 'find_agents_by_role', (('role', 'coding'),))).text
        self.assertIn(self.worker.value, text)
        self.assertIn(other.value, text)
        self.assertNotIn(far.value, text, 'вложенная комната — горизонт')
        limited = (await self.ok(self.root, 'find_agents_by_role', (('role', 'coding'), ('max_results', '1')))).text
        self.assertEqual(sum(agent.value in limited for agent in (self.worker, other)), 1)

    def find_by(self, *args):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_non_atomic(MODULE, 'roles_find_by', *args)

    async def test_roles_find_by_modes(self):
        """ТЗ 2.5 §2.11: `current` — жильцы комнаты; `nested` — и вложенных комнат процесса; `all` — всё дерево
        комнат процесса, в котором эта комната; имя роли без учёта регистра или путь; лимит; без роли — мимо."""
        far = self.nested_agent()
        bare = self.agent(self.kernel, self.room_id)
        for agent in (self.worker, far):
            await self.call_async('roles_set', agent, 'coding')
        far_room = self.acts.kernel_find_activity_atomic(far).room_id
        self.assertEqual(self.find_by('coding', self.room_id, 'current', 10), (self.worker,))
        self.assertEqual(set(self.find_by('CODING', self.room_id, 'nested', 10)), {self.worker, far})
        self.assertEqual(self.find_by(self.coding, far_room, 'current', 10), (far,), 'путь к файлу роли')
        self.assertEqual(set(self.find_by('coding', far_room, 'all', 10)), {self.worker, far}, 'от верха дерева')
        self.assertEqual(len(self.find_by('coding', self.room_id, 'nested', 1)), 1)
        self.assertNotIn(bare, self.find_by('coding', self.room_id, 'nested', 10))
        with self.assertRaises(ValueError):
            self.find_by('coding', self.room_id, 'everywhere', 10)
        functions = {item.name: item for item in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        self.assertEqual(functions['roles_find_by'].function_class, FUNCTION_NON_ATOMIC)


class UnloadTest(ToolsCase):
    async def test_unload_removes_tools_without_warnings(self):
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())
