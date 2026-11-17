# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Право завершения без команды вызвать тул: отказ; образцы, комментарии и LOD командой не считаются."""
import os

from tests._support import world
from tests.base import FmaosTestCase, ROOT
from tools.lint import core, rules_roles_skills as rules

COMMAND = rules.FINISH_INSTRUCTION + ' in Markdown sections.'


class RoleFinishInstructionTest(FmaosTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.tmp_dir('finish-instruction-')
        self.path = os.path.join(self.root, 'modules', 'demo', '.roles', 'worker.md')
        world.makedirs(os.path.dirname(self.path), exist_ok=True)

    def write(self, prose, tools='  - tool: finish_task', deny=''):
        world.write_text(self.path, f'---\nname: demo\ntools:\n{tools}\n{deny}---\n{prose}\n')

    def found(self):
        return rules.check_finish_instruction(self.root, ())

    def test_explicit_tool_instruction_is_required(self):
        for prose in ('finish_task with the answer in Markdown sections.', 'When done, call finish_task.',
                      'Return an answer.', 'Do not say: ' + COMMAND):
            with self.subTest(prose=prose):
                self.write(prose)
                self.assertEqual(len(self.found()), 1)
        self.write('# Final answer\n\n' + COMMAND)
        self.assertEqual(self.found(), [])

    def test_examples_comments_and_shrinkable_instructions_do_not_count(self):
        for prose in ('```text\n' + COMMAND + '\n```', '~~~\n' + COMMAND + '\n~~~', '> ' + COMMAND,
                      '<!--\n' + COMMAND + '\n-->', '{{#lod}}\n' + COMMAND + '\n{{#or}}short{{/lod}}',
                      '{{#lod}}{{#lod}}\n' + COMMAND + '\n{{/lod}}{{/lod}}'):
            with self.subTest(prose=prose):
                self.write(prose)
                self.assertEqual(len(self.found()), 1)

    def test_a_real_instruction_after_an_example_or_lod_still_counts(self):
        self.write('```\nfinish_task\n```\n{{#lod}}details{{#or}}short{{/lod}}\n' + COMMAND)
        self.assertEqual(self.found(), [])
        self.write('```text\n{{#lod}}\n```\n> {{#lod}}\n' + COMMAND)
        self.assertEqual(self.found(), [], 'маркеры в коде и цитате не скрывают постоянную инструкцию')

    def test_conversation_can_end_only_when_the_human_says_so(self):
        self.write(COMMAND + ' Only when the human explicitly ends the conversation; otherwise keep talking.')
        self.assertEqual(self.found(), [])

    def test_no_effective_right_means_no_instruction_requirement(self):
        self.write('', tools='  - tool: read_file')
        self.assertEqual(self.found(), [])
        for deny in ('deny:\n  - finish_task\n', 'deny:\n  - "*"\n'):
            self.write('', deny=deny)
            self.assertEqual(self.found(), [])

    def test_flow_yaml_is_not_a_bypass_and_a_broken_header_is_reported(self):
        world.write_text(self.path, '---\nname: demo\ntools: [{tool: FINISH_TASK}]\n---\nfinish_task\n')
        self.assertEqual(len(self.found()), 1)
        world.write_text(self.path, '---\nname: demo\ntools: [\n---\n' + COMMAND)
        self.assertIn('не проверена', self.found()[0].detail)

    def test_all_repository_roles_and_registration(self):
        self.assertEqual(rules.check_finish_instruction(ROOT, ()), [])
        self.assertIn((rules.RULE_FINISH, rules.check_finish_instruction), rules.REPO_RULES)
        self.assertEqual(rules.RULE_FINISH.level, core.LEVEL_ERROR)
