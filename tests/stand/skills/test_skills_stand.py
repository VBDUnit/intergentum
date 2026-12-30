# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля навыков (ТЗ 2.7 §2): скан полок `.skills` модулей, наблюдатель, резолвер анонсов, сквозняк с ролью,
`load_skill` (методичка, включения только из папки, права через Grant-API, право на папку, без дублей, без ролей,
сужение `load_skill`), `load_skill_for`, `list_skills`, загрузка и выгрузка модуля.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
import importlib
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.tools import ToolChanges
from sync.async_floor import AsyncManualResetEvent
from tests.contract.kernel.tools_manager._support import A
from tests.stand.skills._support import COPIES, MODULE, SHELF, TESTER, SkillsStandCase, as_module, module_set, skill_text

SCAN_ERROR = 'skills.scan_error'
COLLISION = 'skills.name_collision'
FORBIDDEN = 'skills.manifest_forbidden_grant'
INCLUDE_OUTSIDE = 'skills.include_outside'
NO_GRANT_API = 'skills.grant_api_unavailable'
READ_RIGHT = {'tool': 'read_file', 'arguments': {'path': {'constraint': 'assert: str.starts_with\nprefix: /data\n'}}}
WRITE_GRANT = '''tools:
  - tool: write_file
    arguments:
      path:
        constraint: |
          assert: str.starts_with
          prefix: /reports
      text:
        constraint: |
          assert: const.true
deny:
  - delete_file
'''


class ScanTest(SkillsStandCase):
    async def test_stock_sample_skill_is_in_the_catalog(self):
        entry = self.catalog().find('skill-sample')
        self.assertIsNotNone(entry, 'навык-образец модуля навыков')
        self.assertEqual(entry.module, MODULE)
        self.assertIn('format of a skill', entry.description)

    async def test_a_new_skill_appears_and_a_removed_one_disappears(self):
        folder = self.put_skill('report-writing')
        await self.wait_skill('report-writing')
        entry = self.catalog().find('REPORT-writing')
        self.assertEqual((entry.module, entry.folder), (SHELF, folder))
        shutil.rmtree(folder)
        await self.wait_skill('report-writing', present=False)

    async def test_files_off_the_standard_are_skipped_and_warned(self):
        self.allow_loud(SCAN_ERROR)
        self.put_skill('wrong-folder', skill_text('other-name'))
        self.put_skill('no-description', '---\nname: no-description\n---\nbody\n')
        self.put_skill('Bad--Name', skill_text('Bad--Name'))
        self.put_skill('no-head', 'just text\n')
        self.put_skill('fine')
        await self.wait_skill('fine')
        for name in ('wrong-folder', 'other-name', 'no-description', 'bad--name', 'no-head'):
            self.assertIsNone(self.catalog().find(name), name)
        self.assertEqual(len(self.notifications(self.kernel, code=SCAN_ERROR)), 4)

    async def test_unquoted_colon_in_the_description_is_read(self):
        self.put_skill('colon', '---\nname: colon\ndescription: Use it when: the task is about colons\n---\nbody\n')
        await self.wait_skill('colon')
        self.assertEqual(self.catalog().find('colon').description, 'Use it when: the task is about colons')

    async def test_one_name_in_two_modules_the_first_wins(self):
        self.allow_loud(COLLISION)
        own = os.path.join(module_set(self.COPIES)[0], MODULE, '.skills')
        first = self.put_skill('twin', folder=own)
        self.addCleanup(shutil.rmtree, first, True)
        later = self.put_skill('twin')
        await self.wait_skill('twin')
        await self.wait_for(lambda: self.notifications(self.kernel, code=COLLISION), 10)
        self.assertEqual(self.catalog().find('twin').folder, first, 'модуль навыков грузится раньше полки')
        notes = self.notifications(self.kernel, code=COLLISION)
        self.assertEqual((notes[0].payload['kept'], notes[0].payload['skipped']),
                         (os.path.join(first, 'SKILL.md'), os.path.join(later, 'SKILL.md')))

    async def test_grants_block_broken_block_and_forbidden_tools(self):
        self.allow_loud(SCAN_ERROR, FORBIDDEN)
        self.put_skill('writer', skill_text('writer', grants=WRITE_GRANT))
        self.put_skill('broken', skill_text('broken', grants='tools: [oops'))
        self.put_skill('greedy', skill_text('greedy', grants='tools:\n  - tool: set_role\ndeny:\n  - set_role\n'))
        await self.wait_skill('greedy')
        await self.wait_skill('broken')
        writer = self.catalog().find('writer').file
        self.assertEqual(([item['tool'] for item in writer.tools], writer.deny), (['write_file'], ('delete_file',)))
        self.assertEqual((self.catalog().find('broken').file.tools, self.notifications(self.kernel, code=SCAN_ERROR)
                          and True), ((), True))
        greedy = self.catalog().find('greedy').file
        self.assertEqual((greedy.tools, greedy.deny, greedy.dropped), ((), ('set_role',), ('set_role',)))
        self.assertTrue(self.notifications(self.kernel, code=FORBIDDEN))


class ResolverTest(SkillsStandCase):
    def announce(self, constraints):
        values = self.call_module(MODULE, 'get_tool_description_variable_value', ['skill_announces', 'alien'],
                                  'load_skill', 'skill_name', constraints)
        self.assertEqual(set(values), {'skill_announces'}, 'только свои ключи')
        return values['skill_announces']

    def tree(self, text):
        return self.kernel.rules.kernel_parse_assertion_tree_non_atomic(text, 'yaml', strict=True)

    async def test_worker_with_the_skill_but_without_its_required_module(self):
        for name in ('mcp', 'python-scripting'):
            self.put_skill(name, skill_text(name, f'Use {name}. More information.'))
            await self.wait_skill(name)
        source = Path(module_set(self.COPIES)[0], 'roles', '.roles', 'worker.md')
        header = source.read_text(encoding='utf-8').split('---', 2)[1]
        role = self.kernel.kernel_parse_strict_yaml_non_atomic(header)[0]
        load = next(r for r in role['tools'] if r['tool'] == 'load_skill')
        tree = self.tree(load['arguments']['skill_name']['constraint'])
        info = self.kernel.tools.kernel_get_tool_info_atomic('load_skill')
        self.assertIsNot(await tree.check_async('mcp'), True)
        with as_module(TESTER):
            for language in ('ru', 'en'):
                for lod in (0, .5, 1):
                    text = self.kernel.modules.kernel_call_module_function_non_atomic(
                        'roles', 'roles_render_tool_description', info, language, lod=lod,
                        constraints={'skill_name': ((tree, ()),)})
                    self.assertIn('python-scripting', text)
                    self.assertNotIn('mcp', text)
                    self.assertNotIn('{{', text)

    async def test_no_packaging_announcement_without_the_archives_module(self):
        for name in ('concierge', 'orchestrator'):
            source = Path(module_set(self.COPIES)[0], 'roles', '.roles', name + '.md')
            header = source.read_text(encoding='utf-8').split('---', 2)[1]
            role = self.kernel.kernel_parse_strict_yaml_non_atomic(header)[0]
            load = next(r for r in role['tools'] if r['tool'] == 'load_skill')
            tree = self.tree(load['arguments']['skill_name']['constraint'])
            self.assertIs(await tree.check_async('archives-packaging'), True)
            self.assertNotIn('archives-packaging', self.announce({'skill_name': tree}))

    async def test_the_tree_filters_the_announces(self):
        self.put_skill('alpha', skill_text('alpha', 'Alpha announce.'))
        self.put_skill('beta', skill_text('beta', 'Beta announce.'))
        await self.wait_skill('beta')
        await self.wait_skill('alpha')
        only = self.announce({'skill_name': self.tree('assert: any.value_in\nvalues: [alpha]\n')})
        self.assertIn('- alpha: Alpha announce.', only)
        self.assertNotIn('beta', only)
        everything = self.announce(None)
        self.assertIn('- beta: Beta announce.', everything)
        self.assertIn('skill-sample', everything)
        none = self.announce({'skill_name': self.tree('assert: const.false\n')})
        self.assertIn('skill_name', none)
        self.assertNotIn('skill-sample', none)

    async def test_three_levels_of_detail(self):
        """Описание `load_skill` ужимается ветками `{{#lod}}` шаблона (значения резолвера рендер не разбирает):
        полный анонс → первая фраза анонса → только имена."""
        self.put_skill('alpha', skill_text('alpha', 'Alpha does one thing. Use when alpha is asked.'))
        await self.wait_skill('alpha')
        values = self.call_module(MODULE, 'get_tool_description_variable_value',
                                  ['skill_announces', 'skill_announces_short', 'skill_names'], 'load_skill',
                                  'skill_name', {'skill_name': self.tree('assert: any.value_in\nvalues: [alpha]\n')})
        self.assertEqual(values, {'skill_announces': '- alpha: Alpha does one thing. Use when alpha is asked.',
                                  'skill_announces_short': '- alpha: Alpha does one thing.',
                                  'skill_names': 'alpha'})
        description = self.kernel.tools.kernel_get_tool_info_atomic('load_skill').description['en']
        for key in ('{{#lod}}', '{{skill_announces}}', '{{skill_announces_short}}', '{{skill_names}}'):
            self.assertIn(key, description)

    async def test_defective_modes(self):
        self.allow_loud(FORBIDDEN)
        self.put_skill('greedy', skill_text('greedy', 'Greedy.', grants='tools:\n  - tool: set_role\n'))
        await self.wait_skill('greedy')
        settings = self.code('state').SETTINGS.announce
        self.addCleanup(setattr, settings, 'defective_mode', settings.defective_mode)
        self.assertIn('- greedy: Greedy. [*]', self.announce(None))
        self.assertIn('Skills marked [*]', self.announce(None))
        settings.defective_mode = 'mark'
        self.assertIn('- greedy: Greedy. (some of its rights', self.announce(None))
        settings.defective_mode = 'drop'
        self.assertNotIn('greedy', self.announce(None))


class RoleThroughTest(SkillsStandCase):
    async def test_role_right_on_load_skill_carries_exactly_the_allowed_announces(self):
        self.put_skill('alpha', skill_text('alpha', 'Alpha announce.'))
        self.put_skill('beta', skill_text('beta', 'Beta announce.'))
        await self.wait_skill('alpha')
        await self.wait_skill('beta')
        roles = os.path.join(module_set(self.COPIES)[0], SHELF, '.roles')
        os.makedirs(roles, exist_ok=True)
        path = os.path.join(roles, 'skilled.md')
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write('---\nname: skilled\ntitles:\n  ru: Роль\n  en: Role\ndescription:\n  ru: Описание\n'
                         '  en: Description\ntools:\n  - tool: load_skill\n    arguments:\n      skill_name:\n'
                         '        constraint: |\n          assert: any.value_in\n          values: [alpha]\n---\n'
                         'You are a test role.\n')
        self.addCleanup(os.remove, path)
        agent = self.agent()
        await self.call_module_async('roles', 'roles_set', agent, path)
        texts = [''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text'))
                 for message in self.acts.kernel_get_feed_messages_non_atomic(agent)]
        right = next(text for text in texts if 'load_skill' in text and 'Alpha announce.' in text)
        self.assertNotIn('Beta announce.', right)


class LoadTest(SkillsStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.agent_id = self.agent()

    async def load(self, name, agent_id=None):
        return await self.tool(agent_id or self.agent_id, 'load_skill', (('skill_name', name),))

    async def test_instruction_folder_and_include_from_the_skill_folder(self):
        folder = self.put_skill('guide', skill_text('guide', body='Intro.\n\n@references/more.md\n'),
                                files=(('references/more.md', 'MORE TEXT'),))
        await self.wait_skill('guide')
        answer = await self.load('guide')
        self.assertIn(f'Skill guide loaded.\nSkill materials folder: {folder}', answer.text)
        self.assertIn('Intro.', answer.text)
        self.assertIn('MORE TEXT', answer.text)
        found, _ = answer.message.meta.try_get(AREA_GLOBAL, 'import')
        self.assertFalse(found, 'полка модуля — доверенная: метки import нет')

    async def test_answer_is_the_prose_without_the_grants_block(self):
        """Арх модуля §4а, v26.182 (решение владельца 05.11): в ответ `load_skill` блок `tool-grants` не идёт — права
        ложатся в ленту сообщениями-правами, агенту печатается проза. Трасса coral 12.11: блок прав навыка на 316 тысяч
        знаков уходил агенту текстом и переполнил контекст модели. Прочие блоки кода прозы остаются."""
        body = 'Write reports.\n\n```python\nprint("example")\n```\n\nThen check them.\n'
        self.put_skill('writer', skill_text('writer', body=body, grants=WRITE_GRANT))
        await self.wait_skill('writer')
        answer = await self.load('writer')
        self.assertIn('Write reports.', answer.text)
        self.assertIn('Then check them.', answer.text)
        self.assertIn('print("example")', answer.text, 'обычный блок кода — часть прозы')
        for leaked in ('tool-grants', 'tools:', 'str.starts_with', 'prefix: /reports'):
            self.assertNotIn(leaked, answer.text, 'блок прав в ответ не идёт')
        self.assertTrue(self.allowed(self.agent_id, 'write_file', {'path': '/reports/a.md', 'text': 'x'}),
                        'права навыка выданы сообщениями-правами')

    async def test_load_skill_for_sends_the_prose_without_the_grants_block(self):
        self.put_skill('writer', skill_text('writer', body='Write reports.\n', grants=WRITE_GRANT))
        await self.wait_skill('writer')
        pupil = self.agent()
        await self.tool(self.agent_id, 'load_skill_for', (('activity_id', pupil.value), ('skill', 'writer')))
        marked = [message for message in self.acts.kernel_get_feed_messages_non_atomic(pupil)
                  if message.meta.try_get(AREA_GLOBAL, 'skill_name') == (True, 'writer')]
        taught = [''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text'))
                  for message in marked]
        self.assertIn('Write reports.', ''.join(taught))
        self.assertTrue(taught, 'методичка дошла до ученика')
        self.assertFalse(any('tool-grants' in text or 'prefix: /reports' in text for text in taught), taught)

    async def test_includes_out_of_the_skill_folder_are_not_read(self):
        self.allow_loud(INCLUDE_OUTSIDE)
        secret = os.path.join(os.path.dirname(self.shelf), 'secret.md')
        with open(secret, 'w', encoding='utf-8') as handle:
            handle.write('SECRET')
        self.addCleanup(os.remove, secret)
        self.put_skill('nosy', skill_text('nosy', body=f'A @../../secret.md B @{secret} C\n'))
        await self.wait_skill('nosy')
        answer = await self.load('nosy')
        self.assertNotIn('SECRET', answer.text)
        self.assertIn('An include of this skill was not inserted', answer.text)
        self.assertIn('A ', answer.text)
        self.assertTrue(self.notifications(self.kernel, code=INCLUDE_OUTSIDE))

    async def test_rights_new_extended_and_denied(self):
        await self.grant(self.agent_id, {'tool': 'write_file', 'arguments': {
            'path': {'constraint': 'assert: str.starts_with\nprefix: /data\n'},
            'text': {'constraint': 'assert: const.true\n'}}})
        self.put_skill('writer', skill_text('writer', grants=WRITE_GRANT + '  - read_binary_file\n'))
        await self.wait_skill('writer')
        await self.load('writer')
        self.assertTrue(self.allowed(self.agent_id, 'write_file', {'path': '/reports/a.md', 'text': 'x'}),
                        'расширение: путь навыка')
        self.assertTrue(self.allowed(self.agent_id, 'write_file', {'path': '/data/a.md', 'text': 'x'}),
                        'прежнее разрешённое живо')
        self.assertFalse(self.allowed(self.agent_id, 'delete_file', {'path': '/reports/a.md'}), 'запрет')
        denies = [grant for grant in self.grants_of(self.agent_id) if grant.deny]
        self.assertEqual({grant.tool for grant in denies}, {'delete_file', 'read_binary_file'})
        self.assertEqual({grant.markers.get('skill_name') for grant in denies}, {'writer'})

    async def test_optional_marker_composes_with_role_and_skill_constraints(self):
        for role_tree, skill_tree in ((False, False), (True, False), (False, True), (True, True)):
            with self.subTest(role_tree=role_tree, skill_tree=skill_tree):
                agent = self.agent()
                role_format = ({'constraint': 'assert: str.value_in\nvalues: [text]\n'}
                               if role_tree else {'grant': 'none'})
                await self.grant(agent, {'tool': 'write_file', 'arguments': {
                    'path': {'constraint': 'assert: str.starts_with\nprefix: /data\n'},
                    'text': {'constraint': 'assert: str.length_in_range\nmin: 1\nmax: 32\n'},
                    'format': role_format}})
                name = 'yaml-format' if skill_tree else 'keep-format'
                field = ('        constraint: |\n          assert: str.value_in\n          values: [yaml, text]\n'
                         if skill_tree else '        grant: none\n')
                self.put_skill(name, skill_text(name, grants=WRITE_GRANT.replace('deny:', '      format:\n' + field + 'deny:')))
                await self.wait_skill(name)
                await self.load(name, agent)
                await self.load(name, agent)
                args = {'path': '/reports/file', 'text': 'x'}
                self.assertTrue(self.allowed(agent, 'write_file', args))
                self.assertEqual(self.allowed(agent, 'write_file', dict(args, format='yaml')), skill_tree)
                self.assertEqual(self.allowed(agent, 'write_file', dict(args, format='text')), role_tree or skill_tree)
                self.assertFalse(self.allowed(agent, 'write_file', dict(args, format='json')))
                if not role_tree and not skill_tree:
                    right = next(g for g in self.grants_of(agent) if g.tool == 'write_file')
                    self.assertNotIn('format', right.arguments)

    async def test_marker_and_legacy_omission_emit_identical_right_text(self):
        required = {'path': {'constraint': 'assert: str.starts_with\nprefix: /reports'}}
        async def message(arguments):
            messages = await self.call_module_async('roles', 'roles_build_rights',
                                                    [{'tool': 'write_file', 'arguments': arguments}])
            return tuple(chunk.text for msg in messages for chunk in msg.chunks_non_atomic())
        self.assertEqual(await message(required), await message(dict(required, format={'grant': 'none'})))

    async def test_invalid_marker_prevents_partial_extension(self):
        await self.grant(self.agent_id, {'tool': 'write_file', 'arguments': {
            'path': {'constraint': 'assert: str.starts_with\nprefix: /data\n'},
            'text': {'constraint': 'assert: str.length_in_range\nmin: 1\nmax: 32\n'}}})
        block = WRITE_GRANT.replace('deny:', '      format:\n        grant: none\n        uses: [path]\ndeny:')
        self.put_skill('broken-marker', skill_text('broken-marker', grants=block))
        await self.wait_skill('broken-marker')
        answer = await self.load('broken-marker')
        self.assertIn('grant: none', answer.text)
        self.assertFalse(self.allowed(self.agent_id, 'write_file', {'path': '/reports/file', 'text': 'x'}))

    async def test_a_new_right_and_the_folder_right(self):
        self.put_skill('writer', skill_text('writer', grants=WRITE_GRANT))
        folder = os.path.join(self.shelf, 'writer')
        await self.wait_skill('writer')
        await self.load('writer')
        rights = {grant.tool: grant for grant in self.grants_of(self.agent_id) if not grant.deny}
        self.assertEqual(rights['write_file'].markers, {'skill_name': 'writer', 'role_filepath': ''})
        self.assertTrue(self.allowed(self.agent_id, 'write_file', {'path': '/reports/a.md', 'text': 'x'}))
        self.assertFalse(self.allowed(self.agent_id, 'write_file', {'path': '/data/a.md', 'text': 'x'}))
        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(
            rights['read_file'].arguments['path']['constraint'], 'yaml', strict=True)
        self.assertIs(await tree.check_async(os.path.join(folder, 'SKILL.md')), True)
        self.assertIsNot(await tree.check_async(os.path.join(self.workspace, 'other.md')), True)

    async def test_reference_limits_in_a_loaded_skill(self):
        folders = []
        for name in ('guide-one', 'guide-two'):
            folder = self.put_skill(name, files=(('reference.txt', f'Material {name}'),))
            folders.append(Path(folder).as_posix())
            await self.wait_skill(name)
            await self.load(name)
        for folder, name in zip(folders, ('guide-one', 'guide-two')):
            for limit in ('1', '500', '19920', '19921', '0', '1e3', '-1', '12.5'):
                call = f'tool: read_file\npath: "{folder}/reference.txt"\nformat: text\nmax_len: {limit}'
                answer = await self.recognize(self.agent_id, call)
                if limit in ('1', '500', '19920'):
                    self.assertIn('M' if limit == '1' else f'Material {name}', answer)
                else:
                    self.assertIn('refused by the pre-launch check', answer)
        outside = Path(self.workspace, 'outside-reference.txt')
        outside.write_text('Workspace content', encoding='utf-8')
        answer = await self.recognize(self.agent_id, 'tool: read_file\npath: outside-reference.txt\nmax_len: 500')
        self.assertIn('refused by the pre-launch check', answer)

    async def test_reference_loading_keeps_an_existing_length_constraint(self):
        folder = self.put_skill('guide', files=(('reference.txt', 'Material'),))
        await self.wait_skill('guide')
        await self.grant(self.agent_id, {'tool': 'read_file', 'arguments': {
            'path': {'constraint': 'assert: str.starts_with\nprefix: /data\n'},
            'max_len': {'constraint': 'assert: str.value_in\nvalues: ["10", "10000"]\n'},
        }})
        await self.load('guide')
        call = f'tool: read_file\npath: "{Path(folder).as_posix()}/reference.txt"\nmax_len: '
        self.assertIn('Material', await self.recognize(self.agent_id, call + '10'))
        self.assertIn('refused by the pre-launch check', await self.recognize(self.agent_id, call + '500'))

    async def test_the_folder_right_is_not_narrowed_by_an_ancestor(self):
        """Ограничения предков — только для слабых прав (решение владельца 05.11–06.11): право навыка на папку у
        потомка — своё сильное, узкое право предка на `read_file` его не режет (туннели не нужны)."""
        from kernel.entities.activity import AgentActivityParams, ToolLaunchParams
        from tests._support.frames import as_activity
        await self.grant(self.agent_id, {'tool': 'read_file', 'arguments': {
            'path': {'constraint': 'assert: str.starts_with\nprefix: /data\n'}}})
        with as_module(TESTER):
            tool = self.acts.kernel_create_tool_activity_atomic(self.agent_id, ToolLaunchParams('load_skill', (('skill_name', 'x'),)))
        with as_activity(TESTER, tool, self.room_id):
            child = self.acts.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams())
        self.put_skill('writer', skill_text('writer', grants=WRITE_GRANT))
        await self.wait_skill('writer')
        await self.load('writer', child)
        chain = self.call_module('recognizer', 'recognizer_get_tool_grants_chain', child, 'read_file')
        self.assertTrue(chain)
        self.assertEqual({item['activity'] for item in chain}, {child}, 'проверяются только права своей ленты')
        constraint = self.grants_of(self.agent_id)[0].arguments['path']['constraint']
        self.assertTrue(constraint.startswith('assert: str.starts_with\nprefix: /data\n'), constraint)
        self.assertNotIn('bool.', constraint, 'право предка не тронуто')

    async def test_loading_again_makes_no_duplicates(self):
        self.put_skill('writer', skill_text('writer', grants=WRITE_GRANT))
        await self.wait_skill('writer')
        await self.load('writer')
        before = len(self.grants_of(self.agent_id))
        await self.load('writer')
        self.assertEqual(len(self.grants_of(self.agent_id)), before)

    async def test_load_skill_right_of_a_skill_only_narrows(self):
        await self.grant(self.agent_id, {'tool': 'load_skill', 'arguments': {
            'skill_name': {'constraint': 'assert: const.true\n'}}})
        self.put_skill('alpha')
        self.put_skill('exclusive', skill_text('exclusive', grants=(
            'tools:\n  - tool: load_skill\n    arguments:\n      skill_name:\n        constraint: |\n'
            '          assert: any.value_in\n          values: [exclusive]\n')))
        await self.wait_skill('alpha')
        await self.wait_skill('exclusive')
        self.assertTrue(self.allowed(self.agent_id, 'load_skill', {'skill_name': 'alpha'}))
        answer = await self.load('exclusive')
        self.assertFalse(self.allowed(self.agent_id, 'load_skill', {'skill_name': 'alpha'}), 'только сужение')
        self.assertTrue(self.allowed(self.agent_id, 'load_skill', {'skill_name': 'exclusive'}))
        self.assertIn('Now unavailable:', answer.text)
        self.assertIn('alpha', answer.text)

    async def test_unknown_skill(self):
        answer = await self.load('nothing-here')
        self.assertIn('There is no skill named', answer.text)


class FilesSkillTest(SkillsStandCase):
    async def test_listing_text_and_batch_limits_through_file_skill_rights(self):
        Path(self.workspace, 'right sample.md').write_text('one\ntwo\n', encoding='utf-8')
        Path(self.workspace, 'right-second.md').write_text('second file\n', encoding='utf-8')
        outside = Path(self.tmp_dir(), 'outside-batch.md')
        outside.write_text('outside file', encoding='utf-8')
        settings = importlib.import_module('modules.files.state').SETTINGS.tools
        settings.list_max_lines = 2000
        for skill in ('files', 'files-read'):
            agent = self.agent()
            await self.tool(agent, 'load_skill', (('skill_name', skill),))
            for option in ('', '\nmax_lines: 200', '\nmax_lines: 1992'):
                answer = await self.recognize(agent, 'tool: list_dir\npath: .' + option)
                self.assertIn('right sample.md', answer)
            for limit in ('0', '1993', '1e3'):
                answer = await self.recognize(agent, f'tool: list_dir\npath: .\nmax_lines: {limit}')
                self.assertIn('refused by the pre-launch check', answer)
            answer = await self.recognize(agent, 'tool: read_file\npath: right sample.md\nformat: text\nmax_len: 500')
            self.assertIn('one', answer)
            answer = await self.recognize(agent, 'tool: read_file_lines\npath: right sample.md\noffset: 0\nlimit: 1')
            self.assertIn('one', answer)
            self.assertNotIn('two', answer)
            batch = 'tool: read_multiple_files\nmax_len_each: 500\npaths: |-\n  right sample.md\n  '
            answer = await self.recognize(agent, batch + 'right-second.md')
            self.assertIn('one', answer)
            self.assertIn('second file', answer)
            answer = await self.recognize(agent, batch + outside.as_posix())
            self.assertIn('refused by the pre-launch check', answer)
            self.assertNotIn('second file', answer)

    async def test_write_file_accepts_explicit_text_format(self):
        agent = self.agent()
        loaded = await self.tool(agent, 'load_skill', (('skill_name', 'files'),))
        self.assertIn('Skill files loaded', loaded.text)
        saved = Path(self.workspace, 'build_lit_pptx.py')
        answer = await self.recognize(agent, 'tool: write_file\npath: build_lit_pptx.py\n'
                                             'text: print(42)\nformat: text')
        self.assertIn(saved.name, answer)
        self.assertEqual(saved.read_bytes(), b'print(42)')
        refused = await self.recognize(agent, 'tool: write_file\npath: build_lit_pptx.py\ntext: changed\nformat: json')
        self.assertIn('refused by the pre-launch check', refused)
        self.assertEqual(saved.read_bytes(), b'print(42)')

    async def test_apply_diff_expect_with_stock_grant(self):
        agent = self.agent()
        loaded = await self.tool(agent, 'load_skill', (('skill_name', 'files'),))
        self.assertIn('Skill files loaded', loaded.text)

        cases = (
            (None, 'new\n', ''),
            ('""', 'new\n', ''),
            ('|-\n', 'new\n', ''),
            ('" "', 'old\n', 'refused by the pre-launch check'),
            ('"garbage"', 'old\n', 'refused by the pre-launch check'),
            ('"1:1"', 'old\n', 'Stamp mismatch for'),
        )
        for index, (expect, content, diagnostic) in enumerate(cases):
            with self.subTest(expect=expect):
                target = Path(self.workspace, f'apply-diff-expect-{index}.md')
                target.write_text('old\n', encoding='utf-8')
                text = (f'tool: apply_diff\npath: {target.name}\ndiff: |\n'
                        '  <<<<<<< SEARCH\n  old\n  =======\n  new\n  >>>>>>> REPLACE\n')
                if expect is not None:
                    text += f'expect: {expect}\n'
                reply = await self.recognize(agent, text)
                self.assertEqual(target.read_text(encoding='utf-8'), content, reply)
                if diagnostic:
                    self.assertIn(diagnostic, reply)


class LoadWithoutRolesTest(SkillsStandCase):
    COPIES = tuple(name for name in COPIES if name != 'roles')

    async def test_instruction_without_rights(self):
        self.allow_loud(NO_GRANT_API)
        answer = await self.tool(self.agent(), 'load_skill', (('skill_name', 'skill-sample'),))
        self.assertIn('This skill exists to show the format.', answer.text)
        self.assertIn('rights of this skill were not granted', answer.text)
        self.assertTrue(self.notifications(self.kernel, code=NO_GRANT_API))


class TeachTest(SkillsStandCase):
    async def test_load_skill_for_teaches_once(self):
        self.put_skill('writer', skill_text('writer', grants=WRITE_GRANT))
        await self.wait_skill('writer')
        teacher, pupil = self.agent(), self.agent()
        first = await self.tool(teacher, 'load_skill_for', (('activity_id', pupil.value), ('skill', 'writer')))
        self.assertIn('Taught writer', first.text)
        feed = self.acts.kernel_get_feed_messages_non_atomic(pupil)
        marked = [message for message in feed if message.meta.try_get(AREA_GLOBAL, 'skill_name') == (True, 'writer')]
        self.assertEqual(len(marked), 1, 'методичка — в ленте ученика')
        self.assertTrue(self.allowed(pupil, 'write_file', {'path': '/reports/a.md', 'text': 'x'}))
        again = await self.tool(teacher, 'load_skill_for', (('activity_id', pupil.value), ('skill', 'writer')))
        self.assertIn('already knows', again.text)
        self.assertEqual(again.message.meta.try_get(AREA_GLOBAL, 'tool_noop'), (True, True))

    async def test_outside_the_room_is_refused(self):
        other_room, other_root = self.room(self.kernel)
        answer = await self.tool(self.agent(), 'load_skill_for', (('activity_id', other_root.value),
                                                                  ('skill', 'skill-sample')))
        self.assertIn('outside your room', answer.text)


class SmartIdempotencyTest(SkillsStandCase):
    """Умная идемпотентность (решение владельца 29.10): навык у активности есть, только если в её ленте есть проза
    навыка (пробелы схлопнуты, тело после развёртки включений — подстрокой сообщения) и права навыка на месте (машина
    прав распознавателя: тулы разрешены, запреты стоят, папка навыка читается). Одна функция «загрузить навык в
    активность» под всеми тремя тулами."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.put_skill('writer', skill_text('writer', body='Write reports\n   step by step.\n', grants=WRITE_GRANT))
        await self.wait_skill('writer')
        self.agent_id = self.agent()

    def forward(self, outcome, target):
        """Пересылка ответа тула в ленту агента — то, что в жизни делает распознаватель."""
        from kernel.entities.chunks import TextChunk
        from kernel.entities.message import Message
        with as_module(TESTER):
            self.acts.kernel_add_message_atomic(target, Message((TextChunk(outcome.text),), author=outcome.activity_id))

    async def load(self):
        return await self.tool(self.agent_id, 'load_skill', (('skill_name', 'writer'),))

    async def test_load_skill_twice_second_is_noop(self):
        first = await self.load()
        self.assertIn('step by step', first.text)
        self.forward(first, self.agent_id)
        again = await self.load()
        self.assertEqual(again.message.meta.try_get(AREA_GLOBAL, 'tool_noop'), (True, True), again.text)
        self.assertNotIn('step by step', again.text, 'методичка не печатается второй раз')

    async def test_prose_with_other_whitespace_still_counts(self):
        first = await self.load()
        self.forward(first, self.agent_id)
        again = await self.load()
        self.assertEqual(again.message.meta.try_get(AREA_GLOBAL, 'tool_noop'), (True, True))

    async def test_no_prose_in_the_feed_loads_again(self):
        await self.load()                                # ответ не переслан: прозы в ленте агента нет
        again = await self.load()
        self.assertIn('step by step', again.text)
        found, _ = again.message.meta.try_get(AREA_GLOBAL, 'tool_noop')
        self.assertFalse(found)

    async def test_rights_gone_loads_again(self):
        first = await self.load()
        self.forward(first, self.agent_id)
        self.call_module('roles', 'roles_remove', self.agent_id)    # пачка навыка агента без роли уходит со снятием роли
        self.assertFalse(self.allowed(self.agent_id, 'write_file', {'path': '/reports/a.md', 'text': 'x'}))
        again = await self.load()
        self.assertIn('step by step', again.text, 'права ушли — навык грузится заново')
        self.assertTrue(self.allowed(self.agent_id, 'write_file', {'path': '/reports/a.md', 'text': 'x'}))

    async def test_load_skill_for_uses_the_same_check(self):
        teacher = self.agent()
        first = await self.tool(teacher, 'load_skill_for', (('activity_id', self.agent_id.value), ('skill', 'writer')))
        self.assertIn('Taught writer', first.text)
        mine = await self.load()                         # сам агент: проза уже в его ленте, права выданы
        self.assertEqual(mine.message.meta.try_get(AREA_GLOBAL, 'tool_noop'), (True, True), mine.text)

    async def test_only_agents_are_taught(self):
        answer = await self.tool(self.agent(), 'load_skill_for', (('activity_id', self.room_id.value),
                                                                  ('skill', 'writer')))
        self.assertIn('not an agent', answer.text)


class DynamicSkillsCase(SkillsStandCase):
    COPIES = COPIES + ('forwarding',)

    def prepare_shelf(self):
        self.put_skill('dynamic-writer', skill_text('dynamic-writer', body='@instructions.md\n',
                                                   grants='{{skill.grants}}'),
                       files=(('instructions.md', '{{skill.instructions}}\n'),))
        self.put_skill('dynamic-prose', skill_text('dynamic-prose', body='{{skill.instructions}}\n',
                                                  grants=WRITE_GRANT))

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.provider = importlib.import_module(f'modules.{SHELF}.main')
        self.provider.SKILL_VALUES['instructions'] = 'Calibrate {{skill.literal}} before writing.'
        self.pupil = self.agent()

    def declare(self, prefix):
        self.provider.SKILL_VALUES['grants'] = {'tools': [
            {'tool': 'shelf_scope', 'arguments': {'path': {
                'constraint': f'assert: str.starts_with\nprefix: {prefix}\n'}}}]}

    async def load(self, name='dynamic-writer'):
        return await self.tool(self.pupil, 'load_skill', (('skill_name', name),))


class DynamicSkillTest(DynamicSkillsCase):
    async def test_generated_target_and_its_help_have_the_same_recipient(self):
        with as_module(SHELF):
            manager = self.kernel.tools
            tool = manager.kernel_find_tool_atomic('shelf_scope')[0]
            text = dict(tool.help.source)
            text['en'] += '\n# Files\n## Scope\nUse the selected folder.'
            prepared = manager.kernel_prepare_tool_description_non_atomic(tool.name, text, tool.arguments)
            manager.kernel_update_tool_atomic(tool.name, ToolChanges(description=prepared))
        other = self.agent()
        for agent in (self.pupil, other):
            await self.grant(agent, dict(tool='describe_tool', arguments={
                key: {'constraint': f'assert: str.length_in_range\nmin: 1\nmax: {bound}'}
                for key, bound in (('name', 64), ('section', 4096))}))
        self.declare('/reports')
        request = 'tool: describe_tool\nname: shelf_scope\nsection: Files/Scope'
        self.assertNotIn('selected folder', await self.recognize(self.pupil, request))
        taught = await self.tool(other, 'load_skill_for', (('activity_id', self.pupil.value), ('skill', 'dynamic-writer')))
        self.assertTrue(self.allowed(self.pupil, 'shelf_scope', {'path': '/reports/a'}), taught.text)
        self.assertIn('selected folder', await self.recognize(self.pupil, request))
        self.assertNotIn('selected folder', await self.recognize(other, request))
        self.assertFalse(self.allowed(other, 'shelf_scope', {'path': '/reports/a'}))

    async def test_generated_creation_grant_requires_attachments_before_filtering(self):
        self.declare('/reports')
        declaration = self.provider.SKILL_VALUES['grants']['tools']
        declaration.append({'tool': 'create_agent'})
        failed = await self.load()
        self.assertIn('create_agent: missing arguments.attachments.constraint', failed.text)
        self.assertFalse(self.allowed(self.pupil, 'shelf_scope', {'path': '/reports/a'}))
        declaration[-1]['arguments'] = {'attachments': {'constraint': 'assert: const.false'}}
        self.assertIn('Calibrate', (await self.load()).text)
        self.assertTrue(self.allowed(self.pupil, 'shelf_scope', {'path': '/reports/a'}))
        self.assertNotIn('create_agent', [g.tool for g in self.grants_of(self.pupil)])

    async def test_generated_finish_grant_allows_a_real_attachment(self):
        self.register(self.kernel, 'finish_task', arguments=(A('answer'), A('attachments', 'chunks', optional=True)),
                      meta=(('roles.required_grant_constraints', ('attachments',)),))
        arguments = {'answer': {'constraint': 'assert: str.length_in_range\nmin: 1\nmax: 100'}}
        self.provider.SKILL_VALUES['grants'] = {'tools': [{'tool': 'finish_task', 'arguments': arguments}]}
        self.assertIn('missing arguments.attachments.constraint', (await self.load()).text)
        arguments['attachments'] = {'constraint': '# TODO'}
        self.assertIn('invalid arguments.attachments.constraint', (await self.load()).text)
        self.assertNotIn('finish_task', [g.tool for g in self.grants_of(self.pupil)])
        arguments['attachments']['constraint'] = ('assert: chunk.each_asserts\nmin: 1\nmax: 1\ninner:\n'
                                                  '  assert: chunk.size_in_range\n  min: 1\n  max: 32')
        self.assertIn('Calibrate', (await self.load()).text)
        with as_module(TESTER):
            chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'review')
        self.assertTrue(self.allowed(self.pupil, 'finish_task', {'answer': 'Done'}))
        self.assertTrue(self.allowed(self.pupil, 'finish_task', {'answer': 'Done', 'attachments': (chunk,)}))
        self.assertFalse(self.allowed(self.pupil, 'finish_task', {'answer': 'Done', 'attachments': (chunk, chunk)}))

    async def test_reapply_rights_without_reprinting_equal_instruction(self):
        self.declare('/first')
        first = await self.load()
        self.assertIn('Calibrate {{skill.literal}}', first.text)
        self.assertNotIn('tool-grants', first.text)
        self.assertEqual(self.provider.SKILL_CALLS, [('dynamic-writer', ('instructions', 'grants'), self.pupil)])
        self.assertTrue(self.allowed(self.pupil, 'shelf_scope', {'path': '/first/a'}))
        self.declare('/second')
        again = await self.load()
        self.assertIn('Processed the current rights declaration', again.text)
        self.assertNotIn('Calibrate', again.text)
        self.assertFalse(again.message.meta.try_get(AREA_GLOBAL, 'tool_noop')[0])
        self.assertTrue(self.allowed(self.pupil, 'shelf_scope', {'path': '/second/a'}))

        self.provider.SKILL_VALUES['grants'] = {'tools': []}
        self.provider.SKILL_VALUES['instructions'] = 'Calibrate'
        changed = await self.load()
        self.assertTrue(changed.text.rstrip().endswith('Calibrate'), changed.text)
        self.assertTrue(self.allowed(self.pupil, 'shelf_scope', {'path': '/first/a'}))
        self.assertTrue(self.allowed(self.pupil, 'shelf_scope', {'path': '/second/a'}))

    async def test_recipient_and_gui_without_generation(self):
        teacher = self.agent()
        outcome = await self.tool(teacher, 'load_skill_for',
                                  (('activity_id', self.pupil.value), ('skill', 'dynamic-prose')))
        self.assertIn('Taught dynamic-prose', outcome.text)
        self.assertTrue(self.allowed(self.pupil, 'write_file', {'path': '/reports/a', 'text': 'x'}))
        self.declare('/first')
        request = SimpleNamespace(payload={'target': self.pupil.value, 'skill': 'dynamic-writer',
                                            'author': teacher.value})
        handler = self.code('handlers.requests').on_teach_request
        self.assertEqual(await handler(request), {'found': True, 'noop': False})
        again = await handler(request)
        self.assertIn('Processed the current rights declaration', again['report'])
        values = await self.call_module_async(MODULE, 'gui_activity_settings_get', self.pupil, 'skills',
                                              {'language': 'en'})
        self.assertEqual({row['name'] for row in values['loaded']['value']}, {'dynamic-prose', 'dynamic-writer'})
        self.assertEqual(self.provider.SKILL_CALLS, [('dynamic-prose', ('instructions',), self.pupil),
                                                     ('dynamic-writer', ('instructions', 'grants'), self.pupil),
                                                     ('dynamic-writer', ('instructions', 'grants'), self.pupil)])

    async def test_invalid_declaration_does_not_apply_earlier_rights(self):
        self.declare('/first')
        self.provider.SKILL_VALUES['grants']['tools'].append({'tool': 'shelf_scope', 'arguments': 'malformed'})
        outcome = await self.load()
        self.assertIn('could not be loaded', outcome.text)
        self.assertFalse(self.allowed(self.pupil, 'shelf_scope', {'path': '/first/a'}))

    async def test_missing_provider_key_does_not_apply_grants(self):
        self.declare('/first')
        del self.provider.SKILL_VALUES['instructions']
        outcome = await self.load()
        self.assertIn('did not return «instructions»', outcome.text)
        self.assertFalse(self.allowed(self.pupil, 'shelf_scope', {'path': '/first/a'}))

    async def test_generated_grant_keeps_its_live_parameter(self):
        self.declare('"{{global.working_dir}}/reports"')
        first = await self.load()
        self.assertIn('Calibrate', first.text)
        self.assertTrue(self.allowed(self.pupil, 'shelf_scope', {'path': self.workspace + '/reports/a'}))
        self.assertFalse(self.allowed(self.pupil, 'shelf_scope', {'path': '/reports/a'}))

    async def test_audit_marks_dynamic_rights_without_resolving(self):
        path = self.catalog().find('dynamic-writer').folder
        outcome = await self.tool(self.pupil, 'check_skill', (('path', path),))
        self.assertIn('Rights are determined at load time', outcome.text)
        self.assertEqual(self.provider.SKILL_CALLS, [])


class DynamicSkillWithoutReapplyTest(DynamicSkillsCase):
    SETTINGS = '[grant]\nreapply_dynamic = false\n'

    async def test_reapply_setting_off_still_requests_fresh_values(self):
        self.declare('/first')
        await self.load()
        self.declare('/second')
        again = await self.load()
        self.assertEqual(again.message.meta.try_get(AREA_GLOBAL, 'tool_noop'), (True, True), again.text)
        self.assertEqual(len(self.provider.SKILL_CALLS), 2)
        self.assertFalse(self.allowed(self.pupil, 'shelf_scope', {'path': '/second/a'}))


class DynamicSkillReplacementTest(DynamicSkillsCase):
    SETTINGS = '[grant]\nreapply_dynamic = false\n'

    def prepare_shelf(self):
        self.put_skill('dynamic-writer', skill_text('dynamic-writer', body='{{skill.instructions}}\n',
                                                   grants='{{skill.grants}}',
                                                   head='metadata:\n  grant_mode: replace'))

    async def test_marker_in_replacement_is_omitted_and_bad_marker_preserves_previous_pack(self):
        self.declare('/before')
        spec = {'tool': 'write_file', 'arguments': {
            'path': {'constraint': 'assert: str.starts_with\nprefix: /reports'},
            'text': {'constraint': 'assert: str.length_in_range\nmin: 1\nmax: 32'},
            'format': {'grant': 'none'}}}
        self.provider.SKILL_VALUES['grants']['tools'].append(spec)
        self.assertIn('Skill dynamic-writer loaded', (await self.load()).text)
        right = next(g for g in self.grants_of(self.pupil) if g.tool == 'write_file')
        self.assertNotIn('format', right.arguments)
        spec['arguments']['path'] = {'grant': 'none'}
        self.assertIn('could not be loaded', (await self.load()).text)
        self.assertTrue(self.allowed(self.pupil, 'write_file', {'path': '/reports/file', 'text': 'x'}))

    async def test_reload_replaces_only_recipient_pack_even_when_the_prose_is_the_same(self):
        self.declare('/before')
        other = self.agent()
        await self.grant(self.pupil, {'tool': 'write_file', 'arguments': {
            'path': {'constraint': 'assert: str.starts_with\nprefix: /other'},
            'text': {'constraint': 'assert: str.starts_with\nprefix: ""'},
        }})
        self.assertIn('Skill dynamic-writer loaded', (await self.load()).text)
        await self.tool(other, 'load_skill', (('skill_name', 'dynamic-writer'),))
        self.declare('/after')
        self.assertTrue(self.allowed(self.pupil, 'shelf_scope', {'path': '/before/a'}))
        self.assertIn('Processed the current rights declaration', (await self.load()).text)
        self.assertFalse(self.allowed(self.pupil, 'shelf_scope', {'path': '/before/a'}))
        self.assertTrue(self.allowed(self.pupil, 'shelf_scope', {'path': '/after/a'}))
        self.assertTrue(self.allowed(other, 'shelf_scope', {'path': '/before/a'}))
        self.assertTrue(self.allowed(self.pupil, 'write_file', {'path': '/other/a', 'text': 'x'}))

        self.provider.SKILL_VALUES['grants'] = {'tools': [{'tool': 'shelf_scope', 'arguments': 'invalid'}]}
        self.assertIn('could not be loaded', (await self.load()).text)
        self.assertTrue(self.allowed(self.pupil, 'shelf_scope', {'path': '/after/a'}))
        self.provider.SKILL_VALUES['grants'] = {'tools': []}
        self.assertIn('Processed the current rights declaration', (await self.load()).text)
        self.assertFalse(self.allowed(self.pupil, 'shelf_scope', {'path': '/after/a'}))
        self.assertTrue(self.allowed(self.pupil, 'write_file', {'path': '/other/a', 'text': 'x'}))

    async def test_interroom_receiver_replaces_its_targets_pack(self):
        self.declare('/before')
        teacher = self.agent()
        arguments = (('activity_id', self.pupil.value), ('skill', 'dynamic-writer'))
        self.assertIn('Taught dynamic-writer', (await self.tool(teacher, 'load_skill_for', arguments)).text)
        self.assertTrue(self.allowed(self.pupil, 'shelf_scope', {'path': '/before/a'}))
        self.provider.SKILL_VALUES['grants'] = {'tools': []}
        request = SimpleNamespace(payload={'target': self.pupil.value, 'skill': 'dynamic-writer',
                                            'author': teacher.value})
        reply = await self.code('handlers.requests').on_teach_request(request)
        self.assertIn('Processed the current rights declaration', reply['report'])
        self.assertFalse(self.allowed(self.pupil, 'shelf_scope', {'path': '/before/a'}))

    async def test_replacement_cannot_apply_across_a_concurrent_role_change(self):
        self.declare('/new-role-must-not-get-this')
        gate = AsyncManualResetEvent()

        async def pause_provider():
            await gate.wait(lambda: True)

        self.provider.SKILL_WAIT = pause_provider
        loading = asyncio.create_task(self.load())
        try:
            self.assertTrue(await self.wait_for(lambda: bool(self.provider.SKILL_CALLS)))
            roles = os.path.join(module_set(self.COPIES)[0], SHELF, '.roles')
            os.makedirs(roles, exist_ok=True)
            path = os.path.join(roles, 'replacement.md')
            with open(path, 'w', encoding='utf-8') as stream:
                stream.write('---\nname: replacement\ntitles: {en: Replacement, ru: Замена}\n'
                             'description: {en: Test, ru: Тест}\n---\nReplacement role.\n')
            self.addCleanup(os.remove, path)
            await self.call_module_async('roles', 'roles_set', self.pupil, path)
        finally:
            gate.set()
            outcome = await loading
        self.assertIn('the recipient feed changed', outcome.text)
        self.assertFalse(self.allowed(self.pupil, 'shelf_scope', {'path': '/new-role-must-not-get-this/a'}))


class InterroomTest(SkillsStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.put_skill('writer', skill_text('writer', grants=WRITE_GRANT))
        await self.wait_skill('writer')

    async def test_teaches_an_agent_of_another_room_once(self):
        _room, pupil = self.room(self.kernel)
        teacher = self.agent()
        first = await self.tool(teacher, 'load_skill_for_interroom', (('activity_id', pupil.value),
                                                                      ('skill', 'writer')))
        self.assertIn('Taught writer', first.text)
        self.assertTrue(self.allowed(pupil, 'write_file', {'path': '/reports/a.md', 'text': 'x'}))
        again = await self.tool(teacher, 'load_skill_for_interroom', (('activity_id', pupil.value),
                                                                      ('skill', 'writer')))
        self.assertEqual(again.message.meta.try_get(AREA_GLOBAL, 'tool_noop'), (True, True), again.text)

    async def test_far_branch_handler_teaches_its_own_agent(self):
        import types
        handler = self.code('handlers.requests').on_teach_request
        pupil = self.agent()
        reply = await handler(types.SimpleNamespace(payload={'target': pupil.value, 'skill': 'writer',
                                                             'author': pupil.value}))
        self.assertEqual((reply['found'], reply['noop']), (True, False))
        self.assertTrue(self.allowed(pupil, 'write_file', {'path': '/reports/a.md', 'text': 'x'}))
        again = await handler(types.SimpleNamespace(payload={'target': pupil.value, 'skill': 'writer',
                                                             'author': pupil.value}))
        self.assertEqual((again['found'], again['noop']), (True, True))
        gone = self.agent()
        with as_module(TESTER):
            await self.acts.kernel_delete_activity_async(gone, cancel=True)
        missing = await handler(types.SimpleNamespace(payload={'target': gone.value, 'skill': 'writer',
                                                               'author': pupil.value}))
        self.assertEqual(missing, {'found': False})

    async def test_registered_only_direct(self):
        info = self.kernel.tools.kernel_get_tool_info_atomic('load_skill_for_interroom')
        self.assertIs(dict(info.meta).get('only_direct_resolution'), True)
        self.assertFalse(info.required)


class PaletteTest(SkillsStandCase):
    """Палитра «Скиллы» (арх навыков §8, арх gui §8; решение владельца 29.10): элементы — все навыки каталога; цели —
    агенты и нода GUI; бросок — вызовы тулов от имени GUI-активности: на агента — `load_skill_for_interroom`, на ноду
    GUI — консьерж и тот же тул на новорождённого («$1»)."""

    CONTEXT = {'language': 'ru', 'gui': 'agent_gui_1_aaa_bb_cc'}

    async def call(self, name, *args):
        return await self.call_module_async(MODULE, name, *args)

    async def test_items_are_the_whole_catalog(self):
        items = await self.call('gui_palette_items', 'skills', self.CONTEXT)
        names = [item['id'] for item in items]
        self.assertIn('skill-sample', names)
        sample = items[names.index('skill-sample')]
        self.assertEqual(set(sample['title']), {'ru', 'en'})
        self.assertEqual(sample['text']['ru'], sample['text']['en'])
        self.assertEqual(await self.call('gui_palette_items', 'other', self.CONTEXT), [])

    async def test_targets_are_agents_and_the_gui_node(self):
        agent = self.agent()
        allowed = await self.call('gui_palette_targets', 'skills', 'skill-sample',
                                  [agent, self.room_id, self.CONTEXT['gui']], self.CONTEXT)
        self.assertEqual([str(item) for item in allowed['allow']], [agent.value, self.CONTEXT['gui']])

    async def test_drop_on_an_agent_and_on_the_gui_node(self):
        agent = self.agent()
        on_agent = await self.call('gui_palette_drop', 'skills', 'skill-sample', agent, self.CONTEXT)
        self.assertEqual(on_agent, {'calls': [{'tool': 'load_skill_for_interroom',
                                               'args': {'activity_id': agent.value, 'skill': 'skill-sample'}}]})
        on_gui = await self.call('gui_palette_drop', 'skills', 'skill-sample', self.CONTEXT['gui'], self.CONTEXT)
        self.assertEqual(on_gui, {'calls': [{'tool': 'create_agent', 'args': {'role': 'concierge'}},
                                            {'tool': 'load_skill_for_interroom',
                                             'args': {'activity_id': '$1', 'skill': 'skill-sample'}}]})
        self.assertIn('error', await self.call('gui_palette_drop', 'skills', 'skill-sample', self.room_id,
                                               self.CONTEXT))

    async def test_items_changed_event_on_a_new_skill(self):
        heard = []

        def handler(palette):
            heard.append(palette)
        self.call_module(MODULE, 'subscribe_palette_items_changed_event_atomic', handler)
        self.put_skill('fresh')
        await self.wait_skill('fresh')
        self.assertEqual(heard, ['skills'])
        self.call_module(MODULE, 'unsubscribe_palette_items_changed_event_atomic', handler)
        self.put_skill('fresher')
        await self.wait_skill('fresher')
        self.assertEqual(heard, ['skills'], 'после отписки не зовётся')

    async def test_gui_files(self):
        from tests.base import ROOT
        gui = os.path.join(ROOT, 'modules', 'skills', '.gui')
        for path in ('palettes/skills.toml', 'palettes/skills.svg', 'activity_settings/skills.toml',
                     'rights/skills.yaml'):
            self.assertTrue(os.path.isfile(os.path.join(gui, path)), path)
        with open(os.path.join(gui, 'rights', 'skills.yaml'), encoding='utf-8') as handle:
            rights = self.kernel.kernel_parse_strict_yaml_non_atomic(handle.read())[0]
        self.assertEqual([right['tool'] for right in rights], ['load_skill_for_interroom'])
        self.assertEqual(self.call_module('roles', 'roles_check_rights', rights, ()), ())


class SkillsTabTest(SkillsStandCase):
    async def test_tab_lists_what_the_agent_knows(self):
        self.put_skill('writer', skill_text('writer', grants=WRITE_GRANT))
        await self.wait_skill('writer')
        pupil = self.agent()
        await self.tool(self.agent(), 'load_skill_for', (('activity_id', pupil.value), ('skill', 'writer')))
        values = await self.call_module_async(MODULE, 'gui_activity_settings_get', pupil, 'skills',
                                              {'language': 'en'})
        names = [row['name'] for row in values['loaded']['value']]
        self.assertEqual(names, ['writer'])
        self.assertIs(values['loaded']['readonly'], True)
        self.assertEqual(await self.call_module_async(MODULE, 'gui_activity_settings_get', pupil, 'other',
                                                      {'language': 'en'}), {})

    async def test_one_field_and_an_honest_refusal_to_write(self):
        """Письмо сессии gui 30.10: вкладка — только чтение, но обе прочие функции договора есть: одно поле — из
        общего ответа; правка и сброс — «только чтение» на языке окна, а не «у модуля нет функции»."""
        pupil = self.agent()
        whole = await self.call_module_async(MODULE, 'gui_activity_settings_get', pupil, 'skills', {'language': 'en'})
        one = await self.call_module_async(MODULE, 'gui_activity_setting_get', pupil, 'skills', 'loaded',
                                           {'language': 'en'})
        self.assertEqual(one, whole['loaded'])
        answer = await self.call_module_async(MODULE, 'gui_activity_settings_set', pupil, 'skills',
                                              {'loaded': []}, ['loaded'], {'language': 'ru'})
        self.assertEqual(list(answer), ['loaded'])
        self.assertIn('Только чтение', answer['loaded'])


class ListTest(SkillsStandCase):
    async def test_only_what_the_caller_may_load(self):
        self.put_skill('alpha', skill_text('alpha', 'Alpha | pipe.'))
        self.put_skill('beta')
        await self.wait_skill('alpha')
        await self.wait_skill('beta')
        agent = self.agent()
        await self.grant(agent, {'tool': 'load_skill', 'arguments': {
            'skill_name': {'constraint': 'assert: any.value_in\nvalues: [alpha]\n'}}})
        listing = (await self.tool(agent, 'list_skills')).text
        self.assertIn('| alpha | Alpha \\| pipe. |', listing)
        self.assertNotIn('beta', listing)
        self.assertNotIn('alpha', (await self.tool(agent, 'list_skills', (('source', MODULE),))).text)


class AuthoringTest(SkillsStandCase):
    """Тулы автора навыка (решение владельца 29.10): агент пишет навык в обычную папку, `check_skill` проверяет его
    так же, как полка и выдача прав, `build_tool_grant` собирает текст права для блока `tool-grants`. Ни один не выдаёт
    прав и не кладёт навык на полку: это делает человек."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.agent_id = self.agent()
        self.drafts = self.tmp_dir('skill-drafts-')

    def draft(self, folder, text, files=()):
        return self.put_skill(folder, text, folder=self.drafts, files=files)

    async def check(self, path):
        return (await self.tool(self.agent_id, 'check_skill', (('path', path),))).text

    async def test_good_skill_has_no_problems_and_tells_to_shelve_it(self):
        folder = self.draft('wash-cats', skill_text('wash-cats', grants=WRITE_GRANT))
        answer = await self.check(folder)
        self.assertIn('No problems found', answer)
        self.assertIn('.skills', answer, 'на полку кладёт человек — ответ говорит об этом')
        self.assertIsNone(self.catalog().find('wash-cats'), 'черновик на полку не попадает')

    async def test_body_lines_are_counted_without_the_grants_block(self):
        """Арх модуля §4а, v26.182: предел строк тела у `check_skill` — по прозе без блока прав (блок большого
        модуля — тысячи строк генератора, прозы — десятки)."""
        many = WRITE_GRANT + 'deny:\n' + ''.join(f'  - tool_{index}\n' for index in range(600))
        folder = self.draft('wash-cats', skill_text('wash-cats', grants=many))
        answer = await self.check(folder)
        self.assertNotIn('the body has', answer, answer)

    async def test_skill_file_path_is_accepted_too(self):
        folder = self.draft('wash-cats', skill_text('wash-cats'))
        self.assertIn('No problems found', await self.check(os.path.join(folder, 'SKILL.md')))

    def workdir_value(self):
        found, value = self.kernel.globals.kernel_global_try_get_atomic('working_dir')
        self.assertTrue(found, 'стенд ставит рабочую папку')
        return value

    async def test_a_windows_path_is_absolute(self):
        """Путь с диском Windows — абсолютный, рабочая папка с диском — тоже (трасса durban: на любой форме пути
        `C:\\…` ответ был «путь относительный, а рабочей папки нет»). Папки на этой машине нет — ответ «не нашёл»,
        но не «относительный»."""
        relative = 'is relative'
        for path in ('C:\\skills_1992\\3d_graphics', 'C:/skills_1992/3d_graphics', 'c:\\skills_1992\\3d\\SKILL.md'):
            with self.subTest(path=path):
                answer = await self.check(path)
                self.assertNotIn(relative, answer)
                self.assertNotIn(self.workdir_value(), answer, 'путь с диском к рабочей папке не приклеивается')
        with as_module('tester'):
            self.kernel.globals.kernel_global_set_atomic('working_dir', 'C:\\Users\\user\\Documents/Intergentum')
        self.assertNotIn(relative, await self.check('3d_graphics'))

    async def test_name_must_match_the_folder(self):
        folder = self.draft('skill_how_to_wash_cats', skill_text('wash-cats'))
        answer = await self.check(folder)
        self.assertIn('differs from the folder name', answer)

    async def test_rights_are_checked_by_the_role_module(self):
        grants = """tools:
  - tool: create_file
    arguments:
      text:
        constraint: |
          assert: str.starts_with
          prefix: /reports
  - tool: no_such_tool
  - tool: set_role
deny:
  - phantom_tool
"""
        answer = await self.check(self.draft('bad-rights', skill_text('bad-rights', grants=grants)))
        self.assertIn('the required argument path has no constraint', answer)
        self.assertIn('no_such_tool', answer)
        self.assertIn('set_role', answer, 'невыдаваемый тул')
        self.assertIn('phantom_tool', answer)
        self.assertNotIn('No problems found', answer)

    async def test_include_outside_the_folder_is_a_problem(self):
        answer = await self.check(self.draft('nosy', skill_text('nosy', body='See @../other.md\n')))
        self.assertIn('include', answer.casefold())
        self.assertNotIn('No problems found', answer)

    async def test_missing_folder_and_dot_segments(self):
        self.assertIn('no SKILL.md', await self.check(os.path.join(self.drafts, 'nothing')))
        self.assertIn('..', await self.check(os.path.join(self.drafts, 'a', '..', 'b')))

    async def build(self, tool, constraints):
        return (await self.tool(self.agent_id, 'build_tool_grant', (('tool_name', tool), ('constraints', constraints)))).text

    async def test_build_tool_grant_gives_the_block_text(self):
        answer = await self.build('write_file', 'path:\n  assert: str.starts_with\n  prefix: /reports\n'
                                                'text:\n  assert: const.true\n')
        self.assertIn('tool: write_file', answer)
        self.assertIn('str.starts_with', answer)
        self.assertIn('No problems found', answer)
        block = answer.split('```')[1].removeprefix('yaml').strip('\n')
        rights = self.kernel.kernel_parse_strict_yaml_non_atomic(block)[0]['tools']
        self.assertEqual(self.call_module('roles', 'roles_check_rights', rights, ()), (), 'текст годится в блок как есть')

    async def test_build_tool_grant_lists_what_is_missing(self):
        answer = await self.build('create_file', 'text:\n  assert: const.true\n')
        self.assertIn('the required argument path has no constraint', answer)
        self.assertNotIn('No problems found', answer)
        self.assertIn('not YAML', await self.build('write_file', 'path: [unclosed'))

    async def test_authoring_tools_need_a_direct_right(self):
        for name in ('check_skill', 'build_tool_grant'):
            info = self.kernel.tools.kernel_get_tool_info_atomic(name)
            self.assertIs(dict(info.meta).get('only_direct_resolution'), True, name)
            self.assertFalse(info.required, name)


class SkillAuthorRoleTest(SkillsStandCase):
    """Стоковая роль `skill_author` модуля ролей (решение владельца 29.10): права проверяет та же функция ролей, что
    навыки (`roles_check_rights`) — по тулам модулей этого стенда (навыки, распознаватель, файлы); тулы конвенции
    (модули базовых тулов и инференса здесь не загружены) — сверкой имён аргументов с их регистрациями."""

    def role(self):
        from tests.base import ROOT
        path = os.path.join(ROOT, 'modules', 'roles', '.roles', 'skill_author.md')
        with open(path, encoding='utf-8') as handle:
            text = handle.read()
        rolefile = importlib.import_module('modules.roles.rolefile')
        return rolefile.parse(self.code('state').CTX, text)

    async def test_rights_of_the_loaded_modules_have_no_problems(self):
        role = self.role()
        loaded = [right for right in role.tools if self.kernel.tools.kernel_tool_exists_atomic(right['tool'])]
        self.assertGreaterEqual(len(loaded), 10, 'тулы навыков, распознавателя и файлов загружены на стенде')
        self.assertEqual(self.call_module('roles', 'roles_check_rights', loaded, list(role.deny)), ())

    async def test_convention_tools_by_their_registrations(self):
        # Аргументы — по регистрациям: modules/basic_tools/tools/parent.py (GET_ALIVE_PARENT_ID), deliver.py
        # (SEND_MESSAGE), modules/inference/tools/finish_task.py (DESCRIPTOR).
        registered = {'get_alive_parent_id': {'agents', 'tools'},
                      'send_message': {'target_activity_id', 'text', 'chunks', 'variants'},
                      'finish_task': {'answer', 'attachments'}}
        rights = {right['tool']: right for right in self.role().tools}
        for tool, arguments in registered.items():
            self.assertEqual(set(rights[tool].get('arguments', {})), arguments, tool)
        self.assertIn('activity.is_nearest_parent_agent_of_caller',
                      rights['send_message']['arguments']['target_activity_id']['constraint'])

    async def test_header(self):
        role = self.role()
        self.assertEqual(role.name, 'skill_author')
        words = len(role.description['en'].split())
        self.assertTrue(25 <= words <= 60, f'описание — 25–60 слов, сейчас {words}')


class ModuleTest(SkillsStandCase):
    async def test_public_functions_and_registrations(self):
        from kernel.modules import FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
        from kernel.modules import FUNCTION_ASYNC
        functions = {item.name: item.function_class
                     for item in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        self.assertEqual(functions, {'skills_get_path': FUNCTION_ATOMIC, 'skills_list': FUNCTION_NON_ATOMIC,
                                     'get_tool_description_variable_value': FUNCTION_NON_ATOMIC,
                                     'gui_palette_items': FUNCTION_ASYNC, 'gui_palette_targets': FUNCTION_ASYNC,
                                     'gui_palette_drop': FUNCTION_ASYNC, 'gui_activity_settings_get': FUNCTION_ASYNC,
                                     'gui_activity_setting_get': FUNCTION_ASYNC, 'gui_activity_settings_set': FUNCTION_ASYNC,
                                     'subscribe_palette_items_changed_event_atomic': FUNCTION_ATOMIC,
                                     'unsubscribe_palette_items_changed_event_atomic': FUNCTION_ATOMIC})
        self.assertEqual(self.call_module(MODULE, 'skills_get_path', 'SKILL-sample'),
                         self.catalog().find('skill-sample').folder)
        self.assertIsNone(self.call_module(MODULE, 'skills_get_path', 'nothing'))
        self.assertIn('skill-sample', [row[0] for row in self.call_module(MODULE, 'skills_list')])
        for tool in ('load_skill', 'load_skill_for', 'load_skill_for_interroom', 'list_skills', 'check_skill',
                     'build_tool_grant'):
            self.assertTrue(self.kernel.tools.kernel_tool_exists_atomic(tool), tool)

    async def test_unload_leaves_nothing(self):
        with as_module(TESTER):
            await self.kernel.kernel_shutdown_async(0)
        self.assertFalse(self.notifications(self.kernel, code='modules.registration_auto_removed'))



class RepositorySkillsTest(SkillsStandCase):
    """Навыки всех модулей репозитория (`modules/*/.skills/*/SKILL.md`) разбираются тем же разборщиком, что у модуля
    навыков: кривой файл роняет прогон с адресом и причиной (чинит сессия модуля-владельца; формат — навык
    `agent-skills`)."""

    async def test_every_skill_of_the_repository_is_valid(self):
        from tests.base import ROOT
        skillfile = self.code('shelf.skillfile')
        ctx = self.code('state').CTX
        forbidden = self.code('state').SETTINGS.grant.forbidden
        modules_dir = os.path.join(ROOT, 'modules')
        found = []
        for module in sorted(os.listdir(modules_dir)):
            shelf = os.path.join(modules_dir, module, '.skills')
            if not os.path.isdir(shelf):
                continue
            for name in sorted(os.listdir(shelf)):
                path = os.path.join(shelf, name, 'SKILL.md')
                where = f'modules/{module}/.skills/{name}'
                if not os.path.isfile(path):
                    found.append(f'{where}: нет SKILL.md — папка полки без навыка')
                    continue
                with self.subTest(skill=where):
                    with open(path, encoding='utf-8') as handle:
                        text = handle.read()
                    try:
                        parsed = skillfile.parse(ctx, text, name, forbidden)
                    except skillfile.SkillFileError as error:
                        found.append(f'{where}: {error}')
                        continue
                    if parsed.grants_error is not None:
                        found.append(f'{where}: блок tool-grants — {parsed.grants_error}')
                    if parsed.dropped:
                        found.append(f'{where}: права на невыдаваемые тулы {", ".join(parsed.dropped)}')
        self.assertEqual(found, [], 'навыки модулей не по формату — чинит сессия модуля:\n' + '\n'.join(found))
