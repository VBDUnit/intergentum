# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Линтер берёт опциональность из регистрации и проверяет каждое право отдельно."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from kernel.tools.model import ToolArgument
from tools.lint.optional_tool_rights import check


class OptionalToolRightsTest(unittest.TestCase):
    def test_role_without_tree_and_skill_with_explicit_denial(self):
        tool = SimpleNamespace(name='write_file', aliases=('save',), arguments=(
            ToolArgument('path'),
            ToolArgument('format', optional=True),
        ))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            module = root / 'modules' / 'example'
            role = module / '.roles' / 'writer.md'
            skill = module / '.skills' / 'files' / 'SKILL.md'
            dynamic = module / '.skills' / 'dynamic' / 'SKILL.md'
            for path in role, skill, dynamic:
                path.parent.mkdir(parents=True)
            role.write_text('---\ntools:\n  - tool: SAVE\n    arguments:\n      format:\n'
                            '        uses: [path]\n---\n', encoding='utf-8')
            skill.write_text('---\nname: files\n---\n```tool-grants\n'
                             'tools:\n  - tool: write_file\n    arguments:\n      format:\n'
                             '        constraint: |\n          assert: const.false\n'
                             'deny: [unrelated_tool]\n```\n', encoding='utf-8')
            dynamic.write_text('---\nname: dynamic\n---\n```tool-grants\n{{skill.grants}}\n```\n', encoding='utf-8')
            found, unchecked, roles, skills = check(root, iter((tool,)))
            self.assertEqual((roles, skills), (1, 2))
            self.assertEqual([(issue.rel, issue.line, issue.detail) for issue in found], [
                (role.relative_to(root).as_posix(), 3, 'SAVE: нет дерева в arguments.format.constraint'),
            ])
            self.assertEqual([(path, line) for path, line, _ in unchecked],
                             [(dynamic.relative_to(root).as_posix(), 5)])

    def test_marker_requires_an_eligible_argument_and_excludes_other_fields(self):
        tool = SimpleNamespace(name='sample', aliases=(), arguments=(
            ToolArgument('required'), ToolArgument('format', optional=True), ToolArgument('guarded', optional=True)),
            meta=(('roles.required_grant_constraints', ('guarded',)), ('roles.conditional_optional_arguments', ('shell',))))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            role = root / 'modules/example/.roles/reader.md'
            role.parent.mkdir(parents=True)
            for name, spec, valid in (
                    ('format', 'grant: none', True), ('shell', 'grant: none', True), ('typo', 'grant: none', False),
                    ('required', 'grant: none', False), ('guarded', 'grant: none', False),
                    ('format', 'grant: true', False), ('format', 'grant: none\n        uses: [required]', False),
                    ('format', 'grant: none\n        constraint: |\n          assert: any.is_provided', False)):
                with self.subTest(name=name, spec=spec):
                    role.write_text(f'---\ntools:\n  - tool: sample\n    arguments:\n      {name}:\n        {spec}\n---\n',
                                    encoding='utf-8')
                    issues, _, _, _ = check(root, [tool])
                    errors = [issue for issue in issues if 'недопустимая отметка' in issue.detail]
                    self.assertEqual(len(errors), int(not valid))
