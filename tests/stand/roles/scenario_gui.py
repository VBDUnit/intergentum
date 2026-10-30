# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «вклад в GUI» (ТЗ 2.5 §2.13; канон v26.69, арх gui §8; письма сессии GUI 22.10): палитра
«Роли» (`gui_palette_items / targets / drop`) и вкладка «Права» (`gui_activity_settings_get / setting_get / set`). Модуль
про фронтенд не знает: файлы в `.gui` и функции договора; действия над агентами — вызовами тулов (`calls`), их печатает
модуль gui своей лентой — межкомнатными: человек работает с агентом любой комнаты. Отдельные права во вкладке — только
чтение (TODO §2.14)."""
import os
import tomllib

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.modules import FUNCTION_ASYNC
from tests.stand.roles._support import MODULE, TESTER, RolesStandCase, as_module, role_text

GUI_FUNCTIONS = ('gui_palette_items', 'gui_palette_targets', 'gui_palette_drop', 'gui_activity_settings_get',
                 'gui_activity_setting_get', 'gui_activity_settings_set')


class GuiCase(RolesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.coding = self.put_role('coding.md', role_text('coding', tools='tools:\n  - tool: shelf_plain\n'))
        self.worker = self.agent(self.kernel, self.room_id)
        self.gui_id = self.launch(self.kernel, self.root, 'shelf_plain')
        self.context = {'gui': self.gui_id.value, 'user': None, 'session': 's', 'language': 'en',
                        'frontend': 'stand', 'operator': {'meta_edit': True, 'globals_edit': False}}

    def gui_file(self, *parts):
        path = os.path.join(os.path.dirname(self.own_shelf), '.gui', *parts)
        self.assertTrue(os.path.isfile(path), path)
        return path


class FilesTest(GuiCase):
    async def test_files_parse_and_carry_both_languages(self):
        for parts in (('palettes', 'roles.toml'), ('activity_settings', 'rights.toml')):
            with self.subTest(parts):
                text = open(self.gui_file(*parts), encoding='utf-8').read()
                tomllib.loads(text)
                header = '\n'.join(line[2:].strip() for line in text.splitlines() if line.startswith('#@'))
                self.assertIn('ru =', header)
                self.assertIn('en =', header)
        self.gui_file('palettes', 'roles.svg')

    async def test_functions_are_async(self):
        functions = {item.name: item for item in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        for name in GUI_FUNCTIONS:
            with self.subTest(name):
                self.assertEqual(functions[name].function_class, FUNCTION_ASYNC)


class PaletteTest(GuiCase):
    async def test_items_are_roles(self):
        items = await self.call_async('gui_palette_items', 'roles', self.context)
        [item] = [entry for entry in items if entry['id'] == 'coding']
        self.assertEqual(item['title'], {'ru': 'Роль coding', 'en': 'Role coding'})
        self.assertEqual(item['text']['en'], 'Description of coding')

    async def test_targets_are_agents_and_the_gui_node(self):
        candidates = [self.worker.value, self.gui_id.value, self.room_id.value]
        allowed = await self.call_async('gui_palette_targets', 'roles', 'coding', candidates, self.context)
        self.assertEqual(sorted(allowed['allow']), sorted([self.worker.value, self.gui_id.value]))

    async def test_drop_on_agent_is_an_interroom_assign(self):
        drop = await self.call_async('gui_palette_drop', 'roles', 'coding', self.worker.value, self.context)
        self.assertEqual(drop, {'calls': [{'tool': 'assign_role_interroom',
                                           'args': {'target_activity_id': self.worker.value, 'role': 'coding'}}]})

    async def test_drop_on_the_gui_node_creates_an_agent(self):
        drop = await self.call_async('gui_palette_drop', 'roles', 'coding', self.gui_id.value, self.context)
        self.assertEqual(drop, {'calls': [{'tool': 'create_agent', 'args': {'role': 'coding'}}]})

    async def test_identifier_objects_from_gui_are_compared_by_their_text(self):
        """Письмо сессии ролей 27.10: GUI отдаёт кандидатов и цель броска объектами-идентификаторами ядра, а
        `context['gui']` — строкой; сравнение — по тексту id, не по типу."""
        allowed = await self.call_async('gui_palette_targets', 'roles', 'coding',
                                        [self.worker, self.gui_id, self.room_id], self.context)
        self.assertEqual(sorted(str(item) for item in allowed['allow']), sorted([self.worker.value, self.gui_id.value]))
        on_gui = await self.call_async('gui_palette_drop', 'roles', 'coding', self.gui_id, self.context)
        self.assertEqual(on_gui, {'calls': [{'tool': 'create_agent', 'args': {'role': 'coding'}}]})
        on_agent = await self.call_async('gui_palette_drop', 'roles', 'coding', self.worker, self.context)
        self.assertEqual(on_agent, {'calls': [{'tool': 'assign_role_interroom',
                                               'args': {'target_activity_id': self.worker.value, 'role': 'coding'}}]})

    async def test_gui_gets_rights_on_the_tools_its_calls_print(self):
        """Письмо сессии ролей 27.10: `calls` палитры и вкладки «Права» печатают межкомнатные тулы ролей лентой
        GUI-активности — права на них модуль приносит сам, `.gui/rights/roles.yaml` (канон v26.95)."""
        import os
        path = self.gui_file('rights', 'roles.yaml')
        with open(path, encoding='utf-8') as stream:
            rights = self.kernel.kernel_parse_strict_yaml_non_atomic(stream.read())[0]
        self.assertEqual(sorted(right['tool'] for right in rights), ['assign_role_interroom', 'block_tools_interroom',
                                                                   'revoke_role_interroom', 'unblock_tools_interroom'])
        self.assertTrue(os.path.isfile(path))

    async def test_drop_elsewhere_is_an_error_in_the_window_language(self):
        ru = dict(self.context, language='ru')
        drop = await self.call_async('gui_palette_drop', 'roles', 'coding', self.room_id.value, ru)
        self.assertEqual(list(drop), ['error'])
        self.assertTrue(drop['error'])


class RightsTabTest(GuiCase):
    async def get(self, activity_id=None):
        return await self.call_async('gui_activity_settings_get', (activity_id or self.worker).value, 'rights',
                                     self.context)

    async def test_without_role(self):
        values = await self.get()
        self.assertEqual(values['role.name']['value'], '')
        self.assertIn({'value': 'coding', 'label': 'Role coding'}, values['role.name']['options'])
        self.assertIs(values['role.path']['readonly'], True)

    async def test_role_and_its_rights_read_only(self):
        await self.call_async('roles_set', self.worker, 'coding')
        message = Message((TextChunk('tool: shelf_read\narguments:\n  path:\n    constraint: |\n      assert: const.true\n'),),
                          author=self.root)
        with as_module(TESTER):
            message.meta.set_many(AREA_GLOBAL, [('type', 'tool'), ('extended_tool', True)])
            self.acts.kernel_add_message_atomic(self.worker, message)
        values = await self.get()
        self.assertEqual((values['role.name']['value'], values['role.path']['value']), ('coding', self.coding))
        grants = values['grants']
        self.assertIs(grants['readonly'], True)
        rows = {row['tool']: row for row in grants['value']}
        self.assertEqual(set(rows), {'shelf_plain', 'shelf_read'})
        self.assertEqual((rows['shelf_plain']['source'], rows['shelf_plain']['strength']), ('role', 'strong'))
        self.assertEqual((rows['shelf_read']['source'], rows['shelf_read']['strength']), ('other', 'weak'))
        single = await self.call_async('gui_activity_setting_get', self.worker.value, 'rights', 'role.name', self.context)
        self.assertEqual(single['value'], 'coding')

    async def test_set_role_answers_with_interroom_calls(self):
        answer = await self.call_async('gui_activity_settings_set', self.worker.value, 'rights',
                                       {'role.name': 'coding'}, [], self.context)
        self.assertEqual(answer['calls'], [{'tool': 'assign_role_interroom', 'key': 'role.name',
                                            'args': {'target_activity_id': self.worker.value, 'role': 'coding'}}])
        self.assertIsNone(self.call_atomic('roles_identify', self.worker), 'роль ставит тул, не функция')

    async def test_reset_role_answers_with_revoke(self):
        answer = await self.call_async('gui_activity_settings_set', self.worker.value, 'rights', {}, ['role.name'],
                                       self.context)
        self.assertEqual(answer['calls'], [{'tool': 'revoke_role_interroom', 'key': 'role.name',
                                            'args': {'target_activity_id': self.worker.value}}])

    async def test_grants_and_path_are_read_only(self):
        answer = await self.call_async('gui_activity_settings_set', self.worker.value, 'rights',
                                       {'role.path': '/x', 'grants.+': {'tool': 'shelf_read'}}, [], self.context)
        self.assertEqual(answer['calls'], [])
        self.assertTrue(answer['results']['role.path'])
        self.assertTrue(answer['results']['grants.+'])

    async def test_other_tab_is_not_ours(self):
        self.assertEqual(await self.call_async('gui_activity_settings_get', self.worker.value, 'look', self.context), {})
