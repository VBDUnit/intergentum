# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «create_agent_room» (ТЗ 2.5 §2.9; решение 22.10 Ро4 — без правки ядра): комнатный тул с
корнем-агентом. Функция настройки под замком ядра ничего не собирает — только ставит задачу модуля и отвечает «да»;
комната с пустым корнем рождается атомарно. Задача собирает набор вне замка и кладёт его в пустую ленту корня одной
операцией, затем регулировка, затем задача. Ошибка роли — текст в ленту корня и снос корня: смерть корня — смерть
комнаты, наружу уходит этот текст. Доделка после снимка — пустая лента корня комнаты нашего тула → повторить."""
from kernel.entities.activity import RoomActivity
from tests.stand.roles._support import MODULE, TESTER, RolesStandCase, as_module, role_text
from tests.stand.roles.scenario_additional import RIGHT_NET


def text(message):
    return message.chunks_non_atomic()[0].text


def meta(message, key):
    found, value = message.meta.find_visible(key)
    return value if found else None


class AgentRoomTest(RolesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.coding = self.put_role('coding.md', role_text('coding', prose='You code: {{task|?}}.\n'))

    def rooms(self):
        return [activity_id for activity_id in self.acts.kernel_get_descendants_atomic(self.room_id)
                if isinstance(self.acts.kernel_find_activity_atomic(activity_id), RoomActivity)]

    def root_of(self, room_id):
        return self.acts.kernel_get_activity_info_atomic(room_id).root_activity_id

    def feed(self, activity_id):
        return self.acts.kernel_get_feed_messages_non_atomic(activity_id)

    async def test_registration(self):
        info, _alias = self.tools.kernel_find_tool_atomic('create_agent_room', False)
        self.assertEqual((info.owner, info.default_timeout, info.group), (MODULE, 0, 'roles'))
        self.assertIn('isolation', [argument.name for argument in info.arguments])

    async def test_room_root_gets_the_set_then_the_task(self):
        room_id = self.launch(self.kernel, self.root, 'create_agent_room', (('role', 'coding'), ('task', 'fix it')))
        root = self.root_of(room_id)
        self.assertTrue(await self.wait_for(lambda: len(self.feed(root)) >= 2))
        feed = self.feed(root)
        self.assertEqual(text(feed[0]), 'You code: fix it.\n')
        self.assertEqual(meta(feed[0], 'role'), 'coding')
        self.assertEqual(text(feed[-1]), 'fix it')
        self.assertEqual(self.call_atomic('roles_identify', root), ('coding', self.coding))
        self.assertTrue(self.acts.kernel_activity_exists_atomic(room_id), 'комната живёт, пока жив корень')

    async def test_additional_roles_give_the_root_their_rights(self):
        """Канон модуля ролей (таблица аргументов `create_agent_room`): доп-роли — их права и запреты, как у
        `create_agent`; раньше тело комнаты аргумент принимало и не применяло (разбор прав 02.11)."""
        pdf = self.put_role('pdf.md', role_text('pdf', tools=RIGHT_NET, prose='You read PDF.\n'))
        room_id = self.launch(self.kernel, self.root, 'create_agent_room',
                              (('role', 'coding'), ('task', 'fix it'), ('additional_roles', 'pdf')))
        root = self.root_of(room_id)
        self.assertTrue(await self.wait_for(lambda: len(self.feed(root)) >= 2))
        extra = [message for message in self.feed(root) if meta(message, 'role') == 'pdf']
        self.assertTrue(extra, 'право доп-роли в ленте корня')
        self.assertTrue(all(meta(message, 'role_filepath') == pdf for message in extra))
        self.assertNotIn('You read PDF.\n', [text(message) for message in self.feed(root)], 'проза доп-роли — нет')

    async def test_a_bad_additional_role_ends_the_room_with_the_text(self):
        self.allow_loud('roles.role_not_found')
        room_id = self.launch(self.kernel, self.root, 'create_agent_room',
                              (('role', 'coding'), ('task', 'x'), ('additional_roles', 'nobody')))
        await self.wait_gone(self.kernel, room_id)
        self.assertIn('nobody', text(self._last.get(room_id)))

    async def test_role_error_ends_the_room_with_the_text(self):
        self.allow_loud('roles.role_not_found')
        room_id = self.launch(self.kernel, self.root, 'create_agent_room', (('role', 'nobody'), ('task', 'x')))
        await self.wait_gone(self.kernel, room_id)
        last = self._last.get(room_id)
        self.assertIsNotNone(last)
        self.assertIn('nobody', text(last))

    async def test_completion_after_snapshot_fills_an_empty_root(self):
        """Окно «комната есть, набора нет» (снимок между функцией настройки и задачей): доделка по записи комнаты."""
        rooms = self.code('tools.agent_room')
        room_id = self.launch(self.kernel, self.root, 'create_agent_room', (('role', 'coding'), ('task', 'again')))
        root = self.root_of(room_id)
        self.assertTrue(await self.wait_for(lambda: len(self.feed(root)) >= 2))
        before = len(self.feed(root))
        await rooms.complete_async(self.code('state').CTX, (root,))
        self.assertEqual(len(self.feed(root)), before, 'лента не пуста — доделывать нечего')
        with as_module(TESTER):
            self.acts.kernel_replace_messages_by_indexes_atomic(root, 0, before, ())
        await rooms.complete_async(self.code('state').CTX, (root,))
        self.assertEqual([text(message) for message in self.feed(root)], ['You code: again.\n', 'again'])
