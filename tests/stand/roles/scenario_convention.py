# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «конвенция ролей» (решения архитектора 23.10 и 27.10): вопросы идут вверх по лестнице —
у каждой роли, и у верхней тоже, право узнать родителя (`get_alive_parent_id*`; писать ему — `send_message`, у верхней
родитель — активность интерфейса); кто создаёт агентов (`create_agent*`), тот и пишет детям (`send_message*`) — парой.
«Пишет, но не создаёт» — не нарушение: `send_message` — общий тул. Это конвенция, не закон: при сборке роли — мягкое
WARNING `roles.convention`, роль ставится; раз на состав прав роли. Имена тулов — в настройках `[convention]`."""
from tests.stand.roles._support import RolesStandCase, role_text

CONVENTION = 'roles.convention'


def tools(*names):
    return ('tools:\n' + ''.join(f'  - tool: {name}\n' for name in names)) if names else None


class ConventionTest(RolesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        settings = self.code('state').SETTINGS.convention
        settings.parent_tools = ['shelf_plain']           # «написать родителю» на стенде
        settings.child_tools = ['shelf_read']             # «написать детям»
        settings.spawn_tools = ['shelf_net']              # «создать агента»

    async def build(self, name, rights):
        self.put_role(f'{name}.md', role_text(name, tools=rights))
        await self.call_async('roles_build', name)
        return [n.payload for n in self.notifications(self.kernel, code=CONVENTION)]

    async def test_leaf_with_parent_is_quiet(self):
        self.assertEqual(await self.build('leaf', tools('shelf_plain')), [])

    async def test_concierge_with_parent_and_children_is_quiet(self):
        self.allow_loud('roles.role_file_invalid')
        self.assertEqual(await self.build('top', tools('shelf_plain', 'shelf_net', 'shelf_read')), [])

    async def test_no_way_up_warns(self):
        self.allow_loud(CONVENTION)
        [payload] = await self.build('mute', tools())
        self.assertIn('shelf_plain', payload['text'])

    async def test_spawner_without_children_warns(self):
        self.allow_loud(CONVENTION, 'roles.role_file_invalid')
        [payload] = await self.build('boss', tools('shelf_plain', 'shelf_net'))
        self.assertIn('shelf_read', payload['text'])

    async def test_writing_without_spawning_is_quiet(self):
        self.allow_loud('roles.role_file_invalid')
        self.assertEqual(await self.build('writer', tools('shelf_plain', 'shelf_read')), [], 'send_message — общий тул')

    async def test_once_per_composition(self):
        self.allow_loud(CONVENTION)
        await self.build('mute', tools())
        self.assertEqual(len(await self.build('mute', tools())), 1, 'та же роль — второй раз молча')

    async def test_extra_roles_count(self):
        self.put_role('up.md', role_text('up', tools=tools('shelf_plain')))
        self.put_role('mute.md', role_text('mute', tools=tools()))
        await self.call_async('roles_build', 'mute', None, ['up'])
        self.assertEqual(list(self.notifications(self.kernel, code=CONVENTION)), [], 'права доп-роли — тоже права агента')
