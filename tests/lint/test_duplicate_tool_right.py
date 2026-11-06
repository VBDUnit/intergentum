# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Повтор тула в одном файле прав — отказ линтера ролей и навыков (канон v26.178; решение владельца 04.11, В5): два
права на один тул распознаватель пересекает по «И» — право молча сужается. Шапка роли и блок `tool-grants` навыка —
каждый сам по себе; разные тулы и запреты молчат."""
import os
import shutil
import tempfile

from tests.base import FmaosTestCase
from tools.lint import core, rules_roles_skills as rules

HEADER = '# SPDX-License-Identifier: CC-BY-4.0\n'


def role(tools, name='demo.worker'):
    return (f'---\n{HEADER}name: {name}\ntitles:\n  ru: Р\n  en: R\ndescription:\n  ru: Описание.\n'
            f'  en: Description.\n{tools}---\nProse.\n')


def skill(block):
    return f'---\nname: demo-skill\ndescription: Demo.\n---\n\nText.\n\n```tool-grants\n{block}```\n'


class DuplicateToolRightTest(FmaosTestCase):
    def setUp(self):
        super().setUp()
        self.root = tempfile.mkdtemp(prefix='duplicates-')
        self.addCleanup(shutil.rmtree, self.root, True)

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write(text)

    def found(self):
        return sorted((v.rel, v.line) for v in rules.check_duplicates(self.root, ()))

    def test_a_tool_repeated_in_a_role_header_is_refused_at_the_second_right(self):
        self.write('modules/demo/.roles/worker.md', role('tools:\n  - tool: read_file\n  - tool: read_file\n'))
        self.assertEqual(self.found(), [('modules/demo/.roles/worker.md', 12)])

    def test_a_tool_repeated_in_a_skill_block_is_refused(self):
        self.write('modules/demo/.skills/demo-skill/SKILL.md', skill('tools:\n  - tool: list_dir\n  - tool: list_dir\n'))
        self.assertEqual(len(self.found()), 1)

    def test_different_tools_and_denies_are_silent(self):
        self.write('modules/demo/.roles/worker.md',
                   role('tools:\n  - tool: read_file\n  - tool: list_dir\ndeny:\n  - read_file\n'))
        self.assertEqual(self.found(), [])

    def test_a_rights_pack_directive_is_no_longer_a_mechanism(self):
        """Пачки прав сняты (решение владельца 05.11): строка `@путь` больше ничего не подключает."""
        self.assertFalse(hasattr(rules, 'check_pack_directives'))
        self.assertNotIn('rights_pack_directive', {rule.id for rule, _check in rules.REPO_RULES})

    def test_the_rule_is_a_refusal_and_runs_with_the_repository(self):
        self.assertIn(rules.RULE_DUPLICATE, [rule for rule, _check in rules.REPO_RULES])
        self.assertEqual(rules.RULE_DUPLICATE.level, core.LEVEL_ERROR)
