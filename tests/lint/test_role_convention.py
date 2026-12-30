# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Конвенция ролей — правило линтера ролей и навыков (решение владельца 04.11; было — WARNING модуля ролей при сборке):
у роли есть право узнать родителя (кроме верхних ролей из данных линтера), создающая агентов роль может им писать
(обычный тул или межкомнатный близнец — одно право), у роли есть `finish_task`. Судит каждый файл `.roles/*.md` сам по
себе, по шапке; запреты `deny` права снимают; навыки и проза не судятся."""
import os
import shutil
import tempfile

from tests.base import FmaosTestCase
from tools.lint import core, rules_roles_skills

FULL = """---
# SPDX-License-Identifier: CC-BY-4.0
name: demo.worker
tools:
  - tool: describe_tool
  - tool: get_alive_parent_id
    arguments: {}
  - tool: create_agent
  - tool: send_message_interroom
  - tool: finish_task
---
Prose names nothing it should not.
"""
NO_PARENT = """---
name: {name}
tools:
  - tool: finish_task
---
Your parent is found with get_alive_parent_id.
"""
SPAWNS_MUTE = """---
name: demo.boss
tools:
  - tool: get_alive_parent_id_interroom
  - tool: create_agent_room
  - tool: finish_task
---
"""
NO_FINISH = """---
name: demo.lazy
tools:
  - tool: get_alive_parent_id
---
Call finish_task at the end.
"""
DENIED = """---
name: demo.denied
tools:
  - tool: get_alive_parent_id
  - tool: finish_task
deny:
  - get_alive_parent_id
---
"""


class RoleConventionTest(FmaosTestCase):
    def setUp(self):
        super().setUp()
        self.root = tempfile.mkdtemp(prefix='convention-')
        self.addCleanup(shutil.rmtree, self.root, True)

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write(text)

    def found(self):
        return sorted((v.rel, v.line, v.detail) for v in rules_roles_skills.check_convention(self.root, ()))

    def test_a_role_by_the_convention_is_silent(self):
        self.write('modules/demo/.roles/worker.md', FULL)
        self.assertEqual(self.found(), [])

    def test_missing_help_and_denial(self):
        for text in (FULL.replace('  - tool: describe_tool\n', ''), FULL.replace('---\nProse', 'deny:\n  - describe_tool\n---\nProse')):
            self.write('modules/demo/.roles/worker.md', text)
            self.assertIn('describe_tool', self.found()[0][2])

    def test_no_parent_right_is_refused_but_not_for_a_top_role(self):
        self.write('modules/demo/.roles/plain.md', NO_PARENT.format(name='demo.plain'))
        self.write('modules/roles/.roles/concierge.md', '---\nname: concierge\ntools:\n  - tool: describe_tool\n---\n')
        found = self.found()
        self.assertEqual([(rel, line) for rel, line, _detail in found], [('modules/demo/.roles/plain.md', 2)],
                         'верхняя роль — по списку данных линтера, не по шапке')
        self.assertIn('get_alive_parent_id', found[0][2])

    def test_standing_role_omits_finish_without_denying_it_to_children(self):
        for entry in ('tools:\n  - tool: finish_task', 'deny:\n  - finish_task'):
            with self.subTest(entry=entry):
                self.write('modules/roles/.roles/concierge.md', '---\nname: concierge\n' + entry + '\n---\n')
                self.assertEqual(len(self.found()), 1)

    def test_spawning_without_writing_to_the_children(self):
        self.write('modules/demo/.roles/boss.md', SPAWNS_MUTE)
        [(_rel, _line, detail)] = self.found()
        self.assertIn('create_agent_room', detail)
        self.assertIn('send_message', detail)

    def test_finish_task_is_required_and_prose_does_not_count(self):
        self.write('modules/demo/.roles/lazy.md', NO_FINISH)
        [(_rel, _line, detail)] = self.found()
        self.assertIn('finish_task', detail)

    def test_a_denied_tool_is_not_a_right(self):
        self.write('modules/demo/.roles/denied.md', DENIED)
        [(_rel, _line, detail)] = self.found()
        self.assertIn('get_alive_parent_id', detail)

    def test_skills_and_files_without_a_header_are_not_judged(self):
        self.write('modules/demo/.skills/demo-skill/SKILL.md', NO_FINISH)
        self.write('modules/demo/.roles/notes.md', 'no header here\n')
        self.assertEqual(self.found(), [])

    def test_the_data_names_the_top_roles(self):
        data = rules_roles_skills.read_convention()
        self.assertIn('concierge', data['top_roles'])
        self.assertIn('send_message_interroom', data['child_tools'])

    def test_the_rule_is_a_refusal_and_runs_with_the_repository(self):
        from tools.lint import run
        rules = {rule.id: rule for rule, _check in run.REPO_RULES}
        self.assertEqual(rules['role_convention'].level, core.LEVEL_ERROR)
        self.assertEqual(rules_roles_skills.check_convention(core.ROOT, ()), [], 'стоковые роли — по конвенции')
