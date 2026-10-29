# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля навыков (ТЗ 2.7 §2): скан полок `.skills` модулей, наблюдатель, резолвер анонсов, сквозняк с ролью,
`load_skill` (методичка, включения только из папки, права через Grant-API, право на папку, без дублей, без ролей,
сужение `load_skill`), `load_skill_for`, `list_skills`, загрузка и выгрузка модуля.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil

from kernel.entities.meta import AREA_GLOBAL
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
        self.assertEqual(none, 'No skills are available to you.')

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
        self.assertIn(f'Skill guide loaded. Folder: {folder}', answer.text)
        self.assertIn('Intro.', answer.text)
        self.assertIn('MORE TEXT', answer.text)
        found, _ = answer.message.meta.try_get(AREA_GLOBAL, 'import')
        self.assertFalse(found, 'полка модуля — доверенная: метки import нет')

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

    async def test_skill_file_path_is_accepted_too(self):
        folder = self.draft('wash-cats', skill_text('wash-cats'))
        self.assertIn('No problems found', await self.check(os.path.join(folder, 'SKILL.md')))

    async def test_name_must_match_the_folder(self):
        folder = self.draft('skill_how_to_wash_cats', skill_text('wash-cats'))
        answer = await self.check(folder)
        self.assertIn('differs from the folder name', answer)

    async def test_rights_are_checked_by_the_role_module(self):
        grants = """tools:
  - tool: write_file
    arguments:
      path:
        constraint: |
          assert: str.starts_with
          prefix: /reports
  - tool: no_such_tool
  - tool: set_role
deny:
  - phantom_tool
"""
        answer = await self.check(self.draft('bad-rights', skill_text('bad-rights', grants=grants)))
        self.assertIn('text', answer, 'обязательный аргумент без ограничения')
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
        answer = await self.build('write_file', 'path:\n  assert: const.true\n')
        self.assertIn('text', answer)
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
                      'finish_task': {'answer'}}
        rights = {right['tool']: right for right in self.role().tools}
        for tool, arguments in registered.items():
            self.assertEqual(set(rights[tool].get('arguments', {})), arguments, tool)
        self.assertIn('activity.is_ancestor_of_caller',
                      rights['send_message']['arguments']['target_activity_id']['constraint'])

    async def test_header(self):
        role = self.role()
        self.assertEqual(role.name, 'skill_author')
        words = len(role.description['en'].split())
        self.assertTrue(25 <= words <= 60, f'описание — 25–60 слов, сейчас {words}')


class ModuleTest(SkillsStandCase):
    async def test_public_functions_and_registrations(self):
        from kernel.modules import FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
        functions = {item.name: item.function_class
                     for item in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        self.assertEqual(functions, {'skills_get_path': FUNCTION_ATOMIC, 'skills_list': FUNCTION_NON_ATOMIC,
                                     'get_tool_description_variable_value': FUNCTION_NON_ATOMIC})
        self.assertEqual(self.call_module(MODULE, 'skills_get_path', 'SKILL-sample'),
                         self.catalog().find('skill-sample').folder)
        self.assertIsNone(self.call_module(MODULE, 'skills_get_path', 'nothing'))
        self.assertIn('skill-sample', [row[0] for row in self.call_module(MODULE, 'skills_list')])
        for tool in ('load_skill', 'load_skill_for', 'list_skills', 'check_skill', 'build_tool_grant'):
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
