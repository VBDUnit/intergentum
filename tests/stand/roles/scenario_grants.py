# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «Grant-API» (арх модуля §8; решения архитектора 27.10): базовый слой прав — право в ленте
адресуется парой «тул + метки» (`markers`), вольное — без меток; `roles_get_tool_grant` — право с ограничениями «как
есть», силой, метками, носителем и историей правок; `roles_set_tool_grant` — `add` / `replace` / `upsert`, правка
`replace` — чанки того же сообщения (id тот же), `grant_edited_by` — дописывается вызывающий модуль; запрет —
`{tool, deny: true}`; `roles_remove_tool_grant`; `roles_get_tool_grants_list` — все права ленты с метками. Служебные
метки (`type`, `extended_tool`, `grant_edited_by`, `role`, …) через `markers` не задать; `role_filepath` — только
путь текущей роли; ролевую пачку правит только установка роли."""
from kernel.entities.activity import AgentActivityParams
from tests.stand.roles._support import RolesStandCase, as_module, role_text

READ = {'tool': 'shelf_read', 'arguments': {'path': {'constraint': 'assert: str.starts_with\nprefix: /data\n'}}}
READ_WIDE = {'tool': 'shelf_read', 'arguments': {'path': {'constraint': 'assert: const.true\n'}}}
ROLE_RIGHTS = 'tools:\n  - tool: shelf_plain\n'


class GrantsCase(RolesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        with as_module('tester'):
            self.agent_id = self.acts.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams())

    def call(self, function, *args, module='skills_like'):
        with as_module(module):
            return self.kernel.modules.kernel_call_module_function_non_atomic('roles', function, *args)

    async def acall(self, function, *args, module='skills_like'):
        with as_module(module):
            return await self.kernel.modules.kernel_call_module_function_async('roles', function, *args)

    def rights(self):
        return [message for _id, message in self.acts.kernel_find_messages_atomic(self.agent_id, 'type', 'tool', False)]


class ReadWriteTest(GrantsCase):
    async def test_add_then_get_returns_the_right_as_is(self):
        await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', READ, 'add')
        grant = self.call('roles_get_tool_grant', self.agent_id, 'shelf_read')
        self.assertEqual(grant.tool, 'shelf_read')
        self.assertFalse(grant.deny)
        self.assertFalse(grant.extended, 'сильное по умолчанию')
        constraint = grant.arguments['path']['constraint']
        self.assertTrue(constraint.startswith('assert: str.starts_with\nprefix: /data\n'), 'как лежит в праве: сборщик '
                        'прав (общий с ролями) дописывает параметры по умолчанию')
        self.assertEqual(grant.markers, {})
        self.assertEqual(grant.edited_by, ('skills_like',))
        self.assertIsNotNone(grant.message_id)
        self.assertIsNone(self.call('roles_get_tool_grant', self.agent_id, 'shelf_plain'), 'права нет — None')

    async def test_replace_edits_the_same_message_and_appends_the_editor(self):
        await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', READ, 'add')
        first = self.call('roles_get_tool_grant', self.agent_id, 'shelf_read')
        await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', READ_WIDE, 'replace', True,
                         module='graphs_like')
        second = self.call('roles_get_tool_grant', self.agent_id, 'shelf_read')
        self.assertEqual(second.message_id, first.message_id, 'правка — того же сообщения')
        self.assertEqual(second.arguments['path']['constraint'], 'assert: const.true\n')
        self.assertTrue(second.extended)
        self.assertEqual(second.edited_by, ('skills_like', 'graphs_like'), 'история правок — вся')
        await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', READ, 'replace', False)
        self.assertFalse(self.call('roles_get_tool_grant', self.agent_id, 'shelf_read').extended, 'сила снимается')

    async def test_modes(self):
        with self.assertRaises(ValueError):
            await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', READ, 'replace')
        await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', READ, 'upsert')
        with self.assertRaises(ValueError):
            await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', READ, 'add')
        await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', READ_WIDE, 'upsert')
        self.assertEqual(len(self.rights()), 1, 'upsert второй раз — правка, не второе право')
        with self.assertRaises(ValueError):
            await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', READ, 'merge')

    async def test_deny(self):
        await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_plain', {'tool': 'shelf_plain', 'deny': True},
                         'add')
        grant = self.call('roles_get_tool_grant', self.agent_id, 'shelf_plain')
        self.assertTrue(grant.deny)
        self.assertEqual(grant.arguments, {})

    async def test_remove(self):
        await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', READ, 'add')
        self.assertTrue(self.call('roles_remove_tool_grant', self.agent_id, 'shelf_read'))
        self.assertIsNone(self.call('roles_get_tool_grant', self.agent_id, 'shelf_read'))
        self.assertFalse(self.call('roles_remove_tool_grant', self.agent_id, 'shelf_read'), 'нечего снимать')

    async def test_bad_spec_and_unknown_tool_write_nothing(self):
        for spec in ({'tool': 'shelf_net'}, {'tool': 'shelf_read', 'arguments': 'path'}, 'tool: shelf_read'):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', spec, 'add')
        with self.assertRaises(ValueError):
            await self.acall('roles_set_tool_grant', self.agent_id, 'no_such_tool', {'tool': 'no_such_tool'}, 'add')
        self.assertEqual(self.rights(), [])


class MarkersTest(GrantsCase):
    async def test_rights_on_one_tool_are_addressed_by_markers(self):
        self.allow_loud('roles.duplicate_tool_right')        # вольное и право навыка на shelf_read — повтор нарочно
        await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', READ, 'add')
        await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', READ_WIDE, 'add', False,
                         {'skill_name': 'reports'})
        free = self.call('roles_get_tool_grant', self.agent_id, 'shelf_read')
        skill = self.call('roles_get_tool_grant', self.agent_id, 'shelf_read', {'skill_name': 'reports'})
        self.assertNotEqual(free.message_id, skill.message_id)
        self.assertEqual(skill.markers, {'skill_name': 'reports'})
        self.assertEqual(skill.arguments['path']['constraint'], 'assert: const.true\n')
        listed = self.call('roles_get_tool_grants_list', self.agent_id)
        self.assertEqual(sorted((g.tool, tuple(sorted(g.markers.items()))) for g in listed),
                         [('shelf_read', ()), ('shelf_read', (('skill_name', 'reports'),))])
        self.assertTrue(self.call('roles_remove_tool_grant', self.agent_id, 'shelf_read', {'skill_name': 'reports'}))
        self.assertIsNotNone(self.call('roles_get_tool_grant', self.agent_id, 'shelf_read'), 'вольное — живо')

    async def test_service_markers_are_refused(self):
        for key in ('type', 'extended_tool', 'grant_edited_by', 'role', 'roles.params'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', READ, 'add', False, {key: 'x'})
        self.assertEqual(self.rights(), [])

    async def test_role_filepath_only_of_the_current_role_and_the_pack_dies_with_the_role(self):
        with self.assertRaises(ValueError):
            await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', READ, 'add', False,
                             {'role_filepath': '/x/y.md'})
        path = self.put_role('worker.md', role_text('worker', tools=ROLE_RIGHTS))
        await self.call_async('roles_set', self.agent_id, 'worker')
        with self.assertRaises(ValueError):
            await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', READ, 'add', False,
                             {'role_filepath': '/x/other.md'})
        await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', READ, 'add', False,
                         {'skill_name': 'reports', 'role_filepath': path})
        self.assertIsNotNone(self.call('roles_get_tool_grant', self.agent_id, 'shelf_read',
                                       {'skill_name': 'reports', 'role_filepath': path}))
        self.call_atomic('roles_remove', self.agent_id)
        self.assertIsNone(self.call('roles_get_tool_grant', self.agent_id, 'shelf_read',
                                    {'skill_name': 'reports', 'role_filepath': path}), 'пачка навыка ушла с ролью')

    async def test_an_empty_role_filepath_lives_until_the_first_role_change(self):
        """Арх ролей §8, арх навыков §7, v26.122: пустой `role_filepath` — всегда законен; пачка с ним ролью не
        опознаётся и уходит с первой установкой или снятием роли."""
        await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', READ, 'add', False,
                         {'skill_name': 'reports', 'role_filepath': ''})
        markers = {'skill_name': 'reports', 'role_filepath': ''}
        self.assertIsNotNone(self.call('roles_get_tool_grant', self.agent_id, 'shelf_read', markers))
        self.put_role('worker.md', role_text('worker', tools=ROLE_RIGHTS))
        self.assertIsNone(self.call_atomic('roles_identify', self.agent_id), 'пустой путь — не роль')
        await self.call_async('roles_set', self.agent_id, 'worker')
        self.assertIsNone(self.call('roles_get_tool_grant', self.agent_id, 'shelf_read', markers),
                          'пачка ушла с первой установкой роли')
        await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', READ, 'add', False, markers)
        self.call_atomic('roles_remove', self.agent_id)
        self.assertIsNone(self.call('roles_get_tool_grant', self.agent_id, 'shelf_read', markers),
                          'и со снятием роли')

    async def test_the_role_pack_is_read_only_for_clients(self):
        path = self.put_role('worker.md', role_text('worker', tools=ROLE_RIGHTS))
        await self.call_async('roles_set', self.agent_id, 'worker')
        role_right = self.call('roles_get_tool_grant', self.agent_id, 'shelf_plain', {'role_filepath': path})
        self.assertIsNotNone(role_right, 'ролевое право видно чтению')
        self.assertTrue(role_right.from_role)
        with self.assertRaises(ValueError):
            await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_plain', {'tool': 'shelf_plain'},
                             'replace', False, {'role_filepath': path})
        with self.assertRaises(ValueError):
            self.call('roles_remove_tool_grant', self.agent_id, 'shelf_plain', {'role_filepath': path})
        self.assertIsNotNone(self.call('roles_get_tool_grant', self.agent_id, 'shelf_plain', {'role_filepath': path}))


class PlacementTest(GrantsCase):
    async def test_a_new_right_goes_after_the_rights_at_the_start_of_the_feed(self):
        path = self.put_role('worker.md', role_text('worker', tools=ROLE_RIGHTS))
        await self.call_async('roles_set', self.agent_id, 'worker')
        self.say(self.agent_id, 'hello')
        await self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', READ, 'add')
        feed = self.acts.kernel_get_feed_messages_non_atomic(self.agent_id)
        texts = [''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text')) for message in feed]
        self.assertEqual(texts[-1], 'hello', 'право — не в конец ленты, а к правам в её начале')
        self.assertTrue(any('shelf_read' in text for text in texts[:-1]))
        self.assertTrue(path)

    def say(self, activity_id, text):
        from kernel.entities.chunks import TextChunk
        from kernel.entities.message import Message
        with as_module('tester'):
            return self.acts.kernel_add_message_atomic(activity_id, Message((TextChunk(text),), author=self.root))


class RaceTest(GrantsCase):
    async def test_two_concurrent_upserts_give_one_right(self):
        import asyncio
        await asyncio.gather(self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', READ, 'upsert'),
                             self.acall('roles_set_tool_grant', self.agent_id, 'shelf_read', READ_WIDE, 'upsert',
                                        module='graphs_like'))
        self.assertEqual(len(self.rights()), 1, 'вставка «сравнить и вставить»: проигравший перечитал и поправил')
        self.assertEqual(len(self.call('roles_get_tool_grant', self.agent_id, 'shelf_read').edited_by), 2)
