# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Право перечисляет роль или навык, которых нет в репозитории, — отказ линтера ролей и навыков (решение владельца
06.11, снос ролей-операторов): `create_agent*`, `static_graph`, `graph_io` (роли и доп-роли, в том числе в поддереве
`key: role`) и `load_skill` (навыки). Перечни других аргументов (тулы узлов графа) правило не судит."""
import os
import shutil
import tempfile

from tests.base import FmaosTestCase
from tools.lint import core, rules_roles_skills as rules

HEADER = '# SPDX-License-Identifier: CC-BY-4.0\n'


def role(name, tools=''):
    return (f'---\n{HEADER}name: {name}\ntitles:\n  ru: Р\n  en: R\ndescription:\n  ru: Описание.\n'
            f'  en: Description.\n{tools}---\nProse.\n')


def skill(name, block):
    return f'---\nname: {name}\ndescription: Demo.\n---\n\nText.\n\n```tool-grants\n{block}```\n'


CREATE = '''tools:
  - tool: create_agent
    arguments:
      role:
        constraint: |
          assert: str.value_in
          values: [demo.helper, demo.ghost,
                   demo.phantom]
          case_sensitive: false
  - tool: load_skill
    arguments:
      skill_name:
        constraint: |
          assert: str.value_in
          values: [demo-skill, no-such-skill]
'''

GRAPH = '''tools:
  - tool: static_graph
    arguments:
      graph:
        constraint: |
          assert: bool.all
          inners:
            - assert: graphs.each_node
              kind: program
              inner:
                assert: dict.value_asserts
                key: tool
                inner:
                  assert: str.value_in
                  values: [script_node_python_simple]
            - assert: graphs.each_node
              kind: agent
              inner:
                assert: dict.value_asserts
                key: role
                inner:
                  assert: str.value_in
                  values: [Demo.Helper, demo.operator]
'''


class UnknownRoleOrSkillTest(FmaosTestCase):
    def setUp(self):
        super().setUp()
        self.root = tempfile.mkdtemp(prefix='unknown-names-')
        self.addCleanup(shutil.rmtree, self.root, True)
        self.write('modules/demo/.roles/helper.md', role('demo.helper'))
        self.write('modules/demo/.skills/demo-skill/SKILL.md', skill('demo-skill', 'tools:\n  - tool: list_dir\n'))

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write(text)

    def found(self):
        return sorted((v.rel, v.line, v.detail) for v in rules.check_unknown_names(self.root, ()))

    def test_missing_roles_and_skills_are_refused_including_a_multiline_list(self):
        self.write('modules/demo/.roles/boss.md', role('demo.boss', CREATE))
        messages = [message for _rel, _line, message in self.found()]
        self.assertEqual(messages, ['create_agent.role: роли «demo.ghost» нет',
                                    'create_agent.role: роли «demo.phantom» нет',
                                    'load_skill: навыка «no-such-skill» нет'])

    def test_a_graph_checks_roles_under_key_role_and_ignores_node_tools(self):
        self.write('modules/demo/.roles/boss.md', role('demo.boss', GRAPH))
        messages = [message for _rel, _line, message in self.found()]
        self.assertEqual(messages, ['static_graph.role: роли «demo.operator» нет'])

    def test_a_skill_block_is_checked_too(self):
        self.write('modules/demo/.skills/maker/SKILL.md', skill('maker', CREATE))
        self.assertEqual(len(self.found()), 3)

    def test_existing_names_are_silent(self):
        self.write('modules/demo/.roles/boss.md', role('demo.boss', CREATE.replace(
            'demo.ghost,\n                   demo.phantom', 'demo.boss').replace(', no-such-skill', '')))
        self.assertEqual(self.found(), [])

    def test_the_repository_has_no_dangling_names(self):
        from tests.base import ROOT
        self.assertEqual(rules.check_unknown_names(ROOT, ()), [])

    def test_the_rule_is_a_refusal_and_runs_with_the_repository(self):
        self.assertIn(rules.RULE_UNKNOWN, [rule for rule, _check in rules.REPO_RULES])
        self.assertEqual(rules.RULE_UNKNOWN.level, core.LEVEL_ERROR)
