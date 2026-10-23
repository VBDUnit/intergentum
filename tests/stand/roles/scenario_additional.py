# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «дополнительные роли» (арх модуля §8, v26.53-d; решение архитектора 23.10 — снимаются вместе
с основной): у установки — необязательный список доп-ролей; из каждой берутся только права и запреты (проза — нет:
идентичность одна), каждая пачка — под своим `role_filepath`. Смена и снятие роли снимают все пачки одной операцией
(замена по ключу `role_filepath`); опознание — по основной (её пачка первой); повтор с тем же составом — «уже такая»;
смертельная триада — по объединению прав."""
from tests.stand.roles._support import RolesStandCase, role_text

RIGHT_PLAIN = 'tools:\n  - tool: shelf_plain\n'
RIGHT_READ = '''tools:
  - tool: shelf_read
    arguments:
      path:
        constraint: |
          assert: const.true
'''
RIGHT_NET = '''tools:
  - tool: shelf_net
    arguments:
      url:
        constraint: |
          assert: const.true
'''


def text(message):
    return message.chunks_non_atomic()[0].text


def meta(message, key):
    found, value = message.meta.find_visible(key)
    return value if found else None


def right_text(name, kept, argument=None):
    lines = [f'  - tool: {name}', '    taboo_kept:'] + [f'      - {taboo}' for taboo in kept]
    if argument is not None:
        lines += ['    arguments:', f'      {argument}:', '        constraint: |', '          assert: const.true']
    return 'tools:\n' + '\n'.join(lines) + '\n'


class AdditionalCase(RolesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.agent_id = self.agent(self.kernel, self.room_id)
        self.coding = self.put_role('coding.md', role_text('coding', tools=RIGHT_READ, prose='You code.\n'))
        self.pdf = self.put_role('pdf.md', role_text('pdf', tools=RIGHT_NET, deny=('shelf_plain',),
                                                     prose='You read PDF.\n'))
        self.mesh = self.put_role('mesh.md', role_text('mesh', tools=RIGHT_PLAIN, prose='You do 3D.\n'))

    def feed(self):
        return self.acts.kernel_get_feed_messages_non_atomic(self.agent_id)

    def packs(self):
        """Роль каждого сообщения набора по порядку ленты."""
        return [meta(message, 'role') for message in self.feed() if meta(message, 'role_filepath') is not None]

    async def set(self, role, additional=None, params=None):
        return await self.call_async('roles_set', self.agent_id, role, params, additional)


class InstallTest(AdditionalCase):
    async def test_rights_without_prose(self):
        await self.set('coding', ['pdf'])
        texts = [text(message) for message in self.feed()]
        self.assertIn('You code.\n', texts)
        self.assertNotIn('You read PDF.\n', texts, 'проза доп-роли не ставится: идентичность одна')
        extra = [message for message in self.feed() if meta(message, 'role') == 'pdf' and meta(message, 'type') == 'tool']
        self.assertEqual(len(extra), 2, 'право и запрет')
        self.assertTrue(all(meta(message, 'role_filepath') == self.pdf for message in extra))
        self.assertIn('deny', text(extra[1]))

    async def test_main_pack_first_and_identified(self):
        await self.set('coding', ['pdf', 'mesh'])
        self.assertEqual(self.packs(), ['coding'] * 3 + ['pdf'] * 3 + ['mesh'])
        self.assertEqual(self.call_atomic('roles_identify', self.agent_id), ('coding', self.coding))

    async def test_change_of_main_role_removes_extras(self):
        await self.set('coding', ['pdf'])
        await self.set('mesh')
        self.assertEqual(self.packs(), ['mesh', 'mesh'])

    async def test_remove_removes_extras(self):
        await self.set('coding', ['pdf'])
        self.assertTrue(self.call_atomic('roles_remove', self.agent_id))
        self.assertEqual(self.packs(), [])

    async def test_duplicates_and_main_skipped(self):
        await self.set('coding', ['pdf', 'coding', 'PDF', self.pdf])
        self.assertEqual(self.packs(), ['coding'] * 3 + ['pdf'] * 3)

    async def test_unknown_extra_refuses_whole_set(self):
        self.allow_loud('roles.role_not_found')
        await self.set('coding')
        with self.assertRaises(self.code('build.errors').RoleBuildError) as caught:
            await self.set('mesh', ['nobody'])
        self.assertIn('nobody', str(caught.exception))
        self.assertEqual(self.packs(), ['coding'] * 3, 'прежняя роль цела')

    async def test_additional_messages_without_repeats(self):
        await self.set('coding', ['pdf'])
        texts = [text(message) for message in self.feed()]
        slashes, slow = self.shelf_code().SLASHES, self.shelf_code().SLOW
        self.assertEqual((texts.count(slashes), texts.count(slow)), (1, 1))

    async def test_lethal_triad_over_the_union(self):
        self.code('state').SETTINGS.taboo.deny_lethal_triad = True
        self.put_role('a.md', role_text('a', tools=right_text('shelf_plain', ('untrusted', 'external'))))
        self.put_role('b.md', role_text('b', tools=right_text('shelf_read', ('confidential', 'external'), 'path')))
        self.put_role('c.md', role_text('c', tools=right_text('shelf_net', ('untrusted', 'confidential'), 'url')))
        await self.set('a', ['b'])
        with self.assertRaises(self.code('build.errors').RoleBuildError) as caught:
            await self.set('a', ['b', 'c'])
        self.assertIn('lethal triad', str(caught.exception))

    async def test_build_names_additional(self):
        messages = await self.call_async('roles_build', 'coding', None, ['pdf'])
        self.assertEqual([meta(message, 'role') for message in messages], ['coding'] * 3 + ['pdf'] * 3)


class SameSetTest(AdditionalCase):
    async def test_same_composition_is_noop(self):
        done = await self.code('install').set_async(self.code('state').CTX, self.agent_id, 'coding', None,
                                                     additional=('pdf',), if_changed=True)
        self.assertTrue(done.changed)
        again = await self.code('install').set_async(self.code('state').CTX, self.agent_id, 'coding', None,
                                                      additional=('pdf',), if_changed=True)
        self.assertFalse(again.changed)
        other = await self.code('install').set_async(self.code('state').CTX, self.agent_id, 'coding', None,
                                                      if_changed=True)
        self.assertTrue(other.changed, 'состав доп-ролей сменился — это другая установка')
        self.assertEqual(self.packs(), ['coding'] * 3)


class ToolsTest(AdditionalCase):
    async def test_set_role_takes_a_list(self):
        outcome = await self.tool(self.agent_id, 'set_role', (('role', 'coding'), ('additional_roles', '- pdf\n- mesh')))
        self.assertIsNone(outcome.error_text, outcome.text)
        self.assertEqual(self.packs(), ['coding'] * 3 + ['pdf'] * 3 + ['mesh'])

    async def test_set_role_takes_one_name(self):
        outcome = await self.tool(self.agent_id, 'set_role', (('role', 'coding'), ('additional_roles', 'pdf')))
        self.assertIn('coding', outcome.text)
        self.assertEqual(self.packs(), ['coding'] * 3 + ['pdf'] * 3)

    async def test_bad_list_is_a_refusal(self):
        outcome = await self.tool(self.agent_id, 'set_role', (('role', 'coding'), ('additional_roles', 'a: 1\nb: 2')))
        self.assertIn('additional', outcome.text)
        self.assertEqual(self.packs(), [])

    async def test_assign_role_takes_a_list(self):
        await self.tool(self.root, 'assign_role', (('target_activity_id', self.agent_id.value), ('role', 'coding'),
                                                   ('additional_roles', '- pdf')))
        self.assertEqual(self.packs(), ['coding'] * 3 + ['pdf'] * 3)

    async def test_create_agent_takes_a_list(self):
        await self.tool(self.root, 'create_agent', (('role', 'coding'), ('task', 'go'), ('additional_roles', '- pdf')))
        [agent] = [activity_id for activity_id in self.acts.kernel_get_descendants_atomic(self.room_id)
                   if self.acts.kernel_get_activity_info_atomic(activity_id).kind == 'agent'
                   and activity_id not in (self.root, self.agent_id)]
        roles = [meta(message, 'role') for message in self.acts.kernel_get_feed_messages_non_atomic(agent)
                 if meta(message, 'role_filepath') is not None]
        self.assertEqual(roles, ['coding'] * 3 + ['pdf'] * 3)

    async def test_tools_declare_the_argument(self):
        for name in ('set_role', 'assign_role', 'assign_role_interroom', 'create_agent', 'create_agent_extended'):
            with self.subTest(name):
                info, _alias = self.tools.kernel_find_tool_atomic(name, False)
                argument = {item.name: item for item in info.arguments}['additional_roles']
                self.assertTrue(argument.optional)
