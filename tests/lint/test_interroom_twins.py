# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пара `X` и `X_interroom` в одном файле прав (решение владельца 04.11, навык `roles` §4): межкомнатный близнец
покрывает обычный — право на `X` лишнее. Правило — подсказка: печатается, прогон не красит. На временном дереве: роль и
навык с парой — подсказка на строке обычного; без пары, близнец без обычного, пара в прозе — тишина."""
import os
import shutil
import tempfile

from tests.base import FmaosTestCase
from tools.lint import core, rules_roles_skills

ROLE = """---
# SPDX-License-Identifier: CC-BY-4.0
name: demo
tools:
  - tool: send_message
    arguments: {}
  - tool: send_message_interroom
    arguments: {}
  - tool: finish_task
---
Use send_message or send_message_interroom.
"""
ALONE = """---
# SPDX-License-Identifier: CC-BY-4.0
name: demo
tools:
  - tool: send_message_interroom
  - tool: get_alive_parent_id
---
Prose may name send_message and send_message_interroom together.
"""


class InterroomTwinsTest(FmaosTestCase):
    def setUp(self):
        super().setUp()
        self.root = tempfile.mkdtemp(prefix='twins-')
        self.addCleanup(shutil.rmtree, self.root, True)

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write(text)

    def found(self):
        return sorted((v.rel, v.line, v.rule.level) for v in rules_roles_skills.check_twins(self.root, ()))

    def test_the_pair_is_a_hint_on_the_plain_tool_line(self):
        self.write('modules/demo/.roles/demo.md', ROLE)
        self.write('modules/demo/.skills/demo-skill/SKILL.md', ROLE)
        self.assertEqual(self.found(), [('modules/demo/.roles/demo.md', 5, core.LEVEL_HINT),
                                        ('modules/demo/.skills/demo-skill/SKILL.md', 5, core.LEVEL_HINT)])

    def test_the_twin_alone_and_prose_are_silent(self):
        self.write('modules/demo/.roles/demo.md', ALONE)
        self.assertEqual(self.found(), [])

    def test_the_rule_runs_with_the_repository_rules(self):
        from tools.lint import run
        self.assertIn('interroom_twin_in_rights', {rule.id for rule, _check in run.REPO_RULES})
