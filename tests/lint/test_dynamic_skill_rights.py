# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подсказка об ограничении статического аудита динамического навыка."""
from pathlib import Path

from tests.base import FmaosTestCase
from tools.lint import core, rules_roles_skills as rules


class DynamicSkillRightsTest(FmaosTestCase):
    def test_only_the_dynamic_block_is_reported(self):
        root = Path(self.tmp_dir('dynamic-skill-rights-'))
        shelf = root / 'modules' / 'example' / '.skills'
        for name, block, fence in (('dynamic', '{{skill.grants}}', '````'), ('static', 'tools: []', '```')):
            path = shelf / name / 'SKILL.md'
            path.parent.mkdir(parents=True)
            path.write_text(f'An example refers to {{{{skill.grants}}}}.\n\n{fence}tool-grants\n{block}\n{fence}\n',
                            encoding='utf-8')
        found = rules.check_dynamic_skill_rights(root, ())
        self.assertEqual([(item.rel, item.line) for item in found], [('modules/example/.skills/dynamic/SKILL.md', 4)])
        self.assertEqual(found[0].rule.level, core.LEVEL_HINT)
        self.assertIn((rules.RULE_DYNAMIC_SKILL_RIGHTS, rules.check_dynamic_skill_rights), rules.REPO_RULES)
