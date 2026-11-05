# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «пачки прав» (ТЗ `TZ_rights_packs` §1–§4, §7; решения владельца 04.11): строка `@путь`
с первой колонки внутри секции `tools:` или `deny:` шапки роли подключает файл-пачку из `.roles/parts/`. Пачка — из
папки своего модуля или критического; форма директивы — только отдельной строкой; ошибка пачки называет её файл и
строку; шапка не рендерится — `{{global.working_dir}}` доходит до ленты текстом."""
import os
import shutil

from tests.stand.roles._support import RECOGNIZER, RolesStandCase, module_set, role_text

HEADER = '# SPDX-License-Identifier: CC-BY-4.0\n# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)\n'
PLAIN = HEADER + '  - tool: shelf_plain\n'
READ = HEADER + ('  - tool: shelf_read\n    arguments:\n      path:\n        constraint: |\n'
                 '          assert: str.starts_with\n          prefix: "{{global.working_dir}}"\n'
                 '      mode:\n        constraint: |\n          assert: const.true\n')
NET = HEADER + '  - tool: shelf_net\n    arguments:\n      url:\n        constraint: |\n          assert: const.true\n'
DENY_NET = HEADER + '  - shelf_net\n'


def text(message):
    return ''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text'))


def meta(message, key):
    found, value = message.meta.find_visible(key)
    return value if found else None


class PacksCase(RolesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.agent_id = self.agent(self.kernel, self.room_id)
        self.parts = os.path.join(self.shelf, 'parts')
        self.critical_parts = os.path.join(self.own_shelf, 'parts')
        self.foreign_parts = os.path.join(module_set(), RECOGNIZER, '.roles', 'parts')
        self.addCleanup(shutil.rmtree, os.path.join(module_set(), RECOGNIZER, '.roles'), True)

    def put_pack(self, folder, name, body):
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name)
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write(body)
        return path

    def rights(self):
        """Тексты сообщений-прав ленты агента (`type=tool`)."""
        return [text(message) for message in self.acts.kernel_get_feed_messages_non_atomic(self.agent_id)
                if meta(message, 'type') == 'tool']

    def tools_in_feed(self):
        return sorted(self.kernel.kernel_parse_strict_yaml_non_atomic(right)[0]['tool'] for right in self.rights())

    async def refused(self, tools=None, **fields):
        """Роль `packed` не ставится по абсолютному пути → текст отказа (по имени её не найти: каталог пропускает
        битую роль с WARNING `roles.role_file_invalid`)."""
        return await self.refused_path(self.put_role('packed.md', role_text('packed', tools=tools, **fields)))

    async def refused_path(self, path):
        with self.assertRaises(ValueError) as caught:
            await self.call_async('roles_set', self.agent_id, path)
        return str(caught.exception)



class PacksTest(PacksCase):
    async def test_own_and_critical_packs_are_role_rights(self):
        self.put_pack(self.parts, 'plain.yaml', PLAIN)
        self.put_pack(self.critical_parts, 'net.yaml', NET)
        path = self.put_role('packed.md', role_text('packed', tools=(
            'tools:\n@parts/plain.yaml\n@../../roles/.roles/parts/net.yaml\n  - tool: shelf_lod\n')))
        self.assertEqual(await self.call_async('roles_set', self.agent_id, 'packed'), ('packed', path))
        self.assertEqual(self.tools_in_feed(), ['shelf_lod', 'shelf_net', 'shelf_plain'])
        messages = [message for message in self.acts.kernel_get_feed_messages_non_atomic(self.agent_id)
                    if meta(message, 'type') == 'tool']
        self.assertEqual({meta(message, 'role_filepath') for message in messages}, {path},
                         'права пачек — права роли: снимаются со сменой роли')

    async def test_a_foreign_non_critical_pack_is_refused(self):
        pack = self.put_pack(self.foreign_parts, 'plain.yaml', PLAIN)
        reason = await self.refused(f'tools:\n@../../{RECOGNIZER}/.roles/parts/plain.yaml\n')
        self.assertIn(pack, reason)
        self.assertIn('critical', reason)

    async def test_an_inline_directive_in_the_header_is_refused(self):
        self.put_pack(self.parts, 'plain.yaml', PLAIN)
        reason = await self.refused('tools:\n@parts/plain.yaml\n',
                                    description={'ru': 'см. @parts/plain.yaml', 'en': 'see it'})
        self.assertIn('separate line', reason)

    async def test_a_directive_in_backticks_is_text(self):
        self.put_pack(self.parts, 'plain.yaml', PLAIN)
        self.put_role('packed.md', role_text('packed', description={'ru': 'пишется `@parts/plain.yaml`', 'en': 'x'},
                                             tools='tools:\n@parts/plain.yaml\n'))
        await self.call_async('roles_set', self.agent_id, 'packed')
        self.assertEqual(self.tools_in_feed(), ['shelf_plain'])

    async def test_a_broken_pack_names_its_file_and_line(self):
        pack = self.put_pack(self.parts, 'broken.yaml', HEADER + '  - tool: shelf_plain\n   bad: 1\n')
        reason = await self.refused('tools:\n@parts/broken.yaml\n')
        self.assertIn(pack, reason)
        self.assertIn('line 4', reason, 'строка файла пачки, не развёрнутой шапки')

    async def test_a_bad_right_in_a_pack_names_the_pack(self):
        pack = self.put_pack(self.parts, 'described.yaml', HEADER + '  - tool: shelf_plain\n    description: mine\n')
        reason = await self.refused('tools:\n@parts/described.yaml\n')
        self.assertIn(pack, reason)
        self.assertIn('description', reason)

    async def test_a_missing_pack_names_the_path(self):
        reason = await self.refused('tools:\n@parts/ghost.yaml\n')
        self.assertIn(os.path.join(self.parts, 'ghost.yaml'), reason)

    async def test_a_directive_outside_tools_and_deny_is_refused(self):
        self.put_pack(self.parts, 'plain.yaml', PLAIN)
        reason = await self.refused(extra='task_in_prose: false\n@parts/plain.yaml\n')
        self.assertIn('task_in_prose', reason)
        self.assertIn('tools: and deny:', reason)

    async def test_a_deny_pack_denies(self):
        self.put_pack(self.parts, 'no_net.yaml', DENY_NET)
        self.put_role('packed.md', role_text('packed', tools='tools:\n  - tool: shelf_plain\n',
                                             extra='deny:\n@parts/no_net.yaml\n'))
        await self.call_async('roles_set', self.agent_id, 'packed')
        denies = [right for right in self.rights() if 'deny: true' in right]
        self.assertEqual(len(denies), 1)
        self.assertIn('shelf_net', denies[0])

    async def test_nested_packs_and_a_cycle(self):
        self.put_pack(self.parts, 'outer.yaml', HEADER + '@inner.yaml\n  - tool: shelf_lod\n')
        self.put_pack(self.parts, 'inner.yaml', PLAIN)
        self.put_role('packed.md', role_text('packed', tools='tools:\n@parts/outer.yaml\n'))
        await self.call_async('roles_set', self.agent_id, 'packed')
        self.assertEqual(self.tools_in_feed(), ['shelf_lod', 'shelf_plain'])
        self.put_pack(self.parts, 'inner.yaml', HEADER + '@outer.yaml\n')
        reason = await self.refused_path(self.put_role('looped.md', role_text('looped', tools='tools:\n@parts/outer.yaml\n')))
        self.assertIn('outer.yaml', reason)

    async def test_the_catalog_sees_the_role_and_not_the_pack(self):
        self.put_pack(self.parts, 'plain.yaml', PLAIN)
        self.put_role('packed.md', role_text('packed', tools='tools:\n@parts/plain.yaml\n'))
        names = [entry[0] for entry in await self.call_async('roles_list', False)]
        self.assertIn('packed', names)
        self.assertFalse([name for name in names if 'plain' in name])

    async def test_a_role_with_a_bad_pack_is_skipped_by_the_catalog_with_a_warning(self):
        self.allow_loud('roles.role_file_invalid')
        self.put_role('packed.md', role_text('packed', tools='tools:\n@parts/ghost.yaml\n'))
        names = [entry[0] for entry in await self.call_async('roles_list', False)]
        self.assertNotIn('packed', names)

    async def test_the_header_is_not_rendered(self):
        self.put_pack(self.parts, 'read.yaml', READ)
        self.put_role('packed.md', role_text('packed', tools='tools:\n@parts/read.yaml\n'))
        await self.call_async('roles_set', self.agent_id, 'packed')
        [right] = self.rights()
        self.assertIn('{{global.working_dir}}', right, 'значение подставит движок правил при каждом вызове')

    async def test_the_synchronous_scan_is_gone(self):
        self.assertFalse(hasattr(self.code('catalog'), 'scan'), 'решение владельца 04.11 В3: синхронный поиск снят')



class DuplicateRightTest(PacksCase):
    """ТЗ §4.4: два права на один тул в одной ленте распознаватель пересекает по «И» — право молча сужается. После
    записи прав Grant-API — WARNING `roles.duplicate_tool_right` с тулом и источниками, один раз на (активность, тул,
    набор источников)."""
    CODE = 'roles.duplicate_tool_right'

    def warned(self):
        return self.notifications(self.kernel, code=self.CODE)

    async def test_role_and_its_pack(self):
        self.allow_loud(self.CODE)
        self.put_pack(self.parts, 'plain.yaml', PLAIN)
        path = self.put_role('packed.md', role_text('packed', tools='tools:\n@parts/plain.yaml\n  - tool: shelf_plain\n'))
        await self.call_async('roles_set', self.agent_id, 'packed')
        [warning] = self.warned()
        self.assertIn('shelf_plain', str(warning.payload))
        self.assertIn(path, str(warning.payload))
        await self.call_async('roles_set', self.agent_id, 'packed')
        self.assertEqual(len(self.warned()), 1, 'тот же повтор — одно предупреждение')

    async def test_role_and_an_additional_role(self):
        self.allow_loud(self.CODE)
        self.put_role('main.md', role_text('main', tools='tools:\n  - tool: shelf_plain\n'))
        self.put_role('extra.md', role_text('extra', tools='tools:\n  - tool: shelf_plain\n'))
        await self.call_async('roles_set', self.agent_id, 'main', None, ['extra'])
        self.assertEqual(len(self.warned()), 1)

    async def test_role_and_a_free_grant(self):
        self.allow_loud(self.CODE)
        self.put_role('main.md', role_text('main', tools='tools:\n  - tool: shelf_plain\n'))
        await self.call_async('roles_set', self.agent_id, 'main')
        self.assertFalse(self.warned())
        await self.call_async('roles_set_tool_grant', self.agent_id, 'shelf_plain', {'tool': 'shelf_plain'}, 'add')
        [warning] = self.warned()
        self.assertIn('free', str(warning.payload))

    async def test_different_tools_are_silent(self):
        self.put_pack(self.parts, 'plain.yaml', PLAIN)
        self.put_role('packed.md', role_text('packed', tools='tools:\n@parts/plain.yaml\n  - tool: shelf_lod\n'))
        await self.call_async('roles_set', self.agent_id, 'packed')
        self.assertFalse(self.warned())


class IntendedNarrowingTest(PacksCase):
    """Канон v26.178: повтор права на тул считается и у навыка (источник `skill_name`); не считается только право с
    меткой `grant_intended_narrowing` — задуманное сужение (её ставит модуль, который кладёт такое право)."""
    CODE = 'roles.duplicate_tool_right'

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.put_role('main.md', role_text('main', tools='tools:\n  - tool: shelf_plain\n'))
        await self.call_async('roles_set', self.agent_id, 'main')

    def warned(self):
        return self.notifications(self.kernel, code=self.CODE)

    async def test_a_skill_right_repeating_the_role_is_a_warning(self):
        self.allow_loud(self.CODE)
        await self.call_async('roles_set_tool_grant', self.agent_id, 'shelf_plain', {'tool': 'shelf_plain'}, 'upsert',
                              False, (('skill_name', 'reports'),))
        [warning] = self.warned()
        self.assertIn('skill reports', str(warning.payload))

    async def test_an_intended_narrowing_is_silent(self):
        await self.call_async('roles_set_tool_grant', self.agent_id, 'shelf_plain', {'tool': 'shelf_plain'}, 'upsert',
                              False, (('skill_name', 'reports'), ('grant_intended_narrowing', True)))
        self.assertFalse(self.warned())
