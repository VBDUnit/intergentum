# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей: повтор права на тул в одной ленте (канон v26.178). Два права на один тул распознаватель
пересекает по «И» — право молча сужается; после записи прав Grant-API — WARNING `roles.duplicate_tool_right` с тулом и
источниками, один раз на (активность, тул, набор источников). Не считается только право с меткой
`grant_intended_narrowing` — задуманное сужение. Пачек прав больше нет (решение владельца 05.11): строка `@путь` в
шапке роли ничего не подключает."""
from tests.stand.roles._support import RolesStandCase, role_text

CODE = 'roles.duplicate_tool_right'


class DuplicateRightTest(RolesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.agent_id = self.agent(self.kernel, self.room_id)

    def warned(self):
        return self.notifications(self.kernel, code=CODE)

    async def test_role_and_an_additional_role(self):
        self.allow_loud(CODE)
        self.put_role('main.md', role_text('main', tools='tools:\n  - tool: shelf_plain\n'))
        self.put_role('extra.md', role_text('extra', tools='tools:\n  - tool: shelf_plain\n'))
        await self.call_async('roles_set', self.agent_id, 'main', None, ['extra'])
        [warning] = self.warned()
        self.assertIn('shelf_plain', str(warning.payload))
        await self.call_async('roles_set', self.agent_id, 'main', None, ['extra'])
        self.assertEqual(len(self.warned()), 1, 'тот же повтор — одно предупреждение')

    async def test_role_and_a_free_grant(self):
        self.allow_loud(CODE)
        self.put_role('main.md', role_text('main', tools='tools:\n  - tool: shelf_plain\n'))
        await self.call_async('roles_set', self.agent_id, 'main')
        self.assertFalse(self.warned())
        await self.call_async('roles_set_tool_grant', self.agent_id, 'shelf_plain', {'tool': 'shelf_plain'}, 'add')
        [warning] = self.warned()
        self.assertIn('free', str(warning.payload))

    async def test_different_tools_are_silent(self):
        self.put_role('main.md', role_text('main', tools='tools:\n  - tool: shelf_plain\n'))
        self.put_role('extra.md', role_text('extra', tools='tools:\n  - tool: shelf_lod\n'))
        await self.call_async('roles_set', self.agent_id, 'main', None, ['extra'])
        self.assertFalse(self.warned())

    async def test_a_rights_pack_directive_is_not_a_mechanism_any_more(self):
        """Строка `@путь` в секции `tools:` — не YAML: роль не ставится, её ничего не разворачивает."""
        path = self.put_role('packed.md', role_text('packed', tools='tools:\n@parts/plain.yaml\n  - tool: shelf_lod\n'))
        with self.assertRaises(ValueError):
            await self.call_async('roles_set', self.agent_id, path)
        self.assertFalse(hasattr(self.code('public.api'), 'roles_expand_rights_packs'))


class IntendedNarrowingTest(RolesStandCase):
    """Канон v26.178: повтор права на тул считается и у навыка (источник `skill_name`); не считается только право с
    меткой `grant_intended_narrowing` — задуманное сужение (её ставит модуль, который кладёт такое право)."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.agent_id = self.agent(self.kernel, self.room_id)
        self.put_role('main.md', role_text('main', tools='tools:\n  - tool: shelf_plain\n'))
        await self.call_async('roles_set', self.agent_id, 'main')

    def warned(self):
        return self.notifications(self.kernel, code=CODE)

    async def test_a_skill_right_repeating_the_role_is_a_warning(self):
        self.allow_loud(CODE)
        await self.call_async('roles_set_tool_grant', self.agent_id, 'shelf_plain', {'tool': 'shelf_plain'}, 'upsert',
                              False, (('skill_name', 'reports'),))
        [warning] = self.warned()
        self.assertIn('skill reports', str(warning.payload))

    async def test_an_intended_narrowing_is_silent(self):
        await self.call_async('roles_set_tool_grant', self.agent_id, 'shelf_plain', {'tool': 'shelf_plain'}, 'upsert',
                              False, (('skill_name', 'reports'), ('grant_intended_narrowing', True)))
        self.assertFalse(self.warned())
