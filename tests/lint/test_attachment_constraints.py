# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Контракт прав на передачу вложений в ролях и навыках."""
import tempfile
import unittest
from pathlib import Path

from tools.lint import core, rules_roles_skills as rules


class AttachmentConstraintsTest(unittest.TestCase):
    def test_role_and_skill_grants_require_their_own_constraint(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder, 'modules', 'example')
            role = base / '.roles' / 'author.md'
            skill = base / '.skills' / 'work' / 'SKILL.md'
            role.parent.mkdir(parents=True)
            skill.parent.mkdir(parents=True)
            role.write_text('---\ntools:\n  - tool: spawn_agent\n  - tool: finish_task\n'
                            '    arguments:\n      attachments:\n        uses: [answer]\n---\n', encoding='utf-8')
            skill.write_text('---\nname: work\n---\n```tool-grants\n'
                             'tools:\n  - tool: create_agent\n    arguments:\n      attachments:\n'
                             '        constraint: |\n          # TODO\n'
                             '  - tool: finish_task\n    arguments:\n      attachments:\n'
                             '        constraint: |\n          assert: const.false\n'
                             'deny: [create_agent]\n```\n', encoding='utf-8')
            found = rules.check_attachment_constraints(folder, ())
            self.assertCountEqual([(v.rel, v.line) for v in found],
                                  [(role.relative_to(folder).as_posix(), 3), (role.relative_to(folder).as_posix(), 4),
                                   (skill.relative_to(folder).as_posix(), 6)])
            self.assertIn((rules.RULE_ATTACHMENTS, rules.check_attachment_constraints), rules.REPO_RULES)
            self.assertEqual(rules.RULE_ATTACHMENTS.level, core.LEVEL_ERROR)
