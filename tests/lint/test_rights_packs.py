# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пачки прав в линтере ролей и навыков (ТЗ `TZ_rights_packs` §6; решения владельца 04.11, В5 — отказ): форма
директивы, источник пачки, пачка сама по себе, повтор тула в одном файле; прежние правила (опасные утверждения,
межкомнатные близнецы, конвенция ролей) видят права с развёрнутыми пачками. Разворот — генератором включений ядра,
своей грамматики у линтера нет."""
import os
import shutil
import tempfile

from tests.base import FmaosTestCase
from tools.lint import core, rules_roles_skills as rules

HEADER = '# SPDX-License-Identifier: CC-BY-4.0\n'
FINISH = HEADER + '  - tool: finish_task\n    arguments:\n      answer:\n        constraint: |\n' \
                  '          assert: str.length_in_range\n          min: 1\n          max: 1992\n'


def role(tools, name='demo.worker', description='Description.'):
    return (f'---\n{HEADER}name: {name}\ntitles:\n  ru: Р\n  en: R\ndescription:\n  ru: {description}\n'
            f'  en: {description}\n{tools}---\nProse.\n')


class RightsPacksLintTest(FmaosTestCase):
    def setUp(self):
        super().setUp()
        self.root = tempfile.mkdtemp(prefix='packs-')
        self.addCleanup(shutil.rmtree, self.root, True)
        self.table(())

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write(text)
        return path

    def table(self, critical):
        self.write('modules_table.toml', ''.join(f'[{name}]\ncritical = true\n' for name in critical))

    def found(self, check):
        return sorted((v.rel, v.line, v.rule.id, v.detail) for v in check(self.root, ()))

    def ids(self, check):
        return [(rel, line, rule) for rel, line, rule, _detail in self.found(check)]

    # --- форма директивы ---

    def test_a_standalone_directive_is_silent(self):
        self.write('modules/demo/.roles/parts/finish.yaml', FINISH)
        self.write('modules/demo/.roles/worker.md', role('tools:\n@parts/finish.yaml\n'))
        self.assertEqual(self.found(rules.check_pack_directives), [])

    def test_an_inline_directive_in_the_header_is_refused(self):
        self.write('modules/demo/.roles/parts/finish.yaml', FINISH)
        self.write('modules/demo/.roles/worker.md', role('tools:\n@parts/finish.yaml\n',
                                                         description='see @parts/finish.yaml'))
        self.assertEqual(self.ids(rules.check_pack_directives),
                         [('modules/demo/.roles/worker.md', 8, 'rights_pack_directive'),
                          ('modules/demo/.roles/worker.md', 9, 'rights_pack_directive')])

    def test_a_directive_in_backticks_is_text(self):
        self.write('modules/demo/.roles/worker.md', role('tools:\n', description='`@parts/finish.yaml`'))
        self.assertEqual(self.found(rules.check_pack_directives), [])

    def test_a_skill_block_with_an_inline_directive(self):
        self.write('modules/demo/.skills/demo-skill/SKILL.md',
                   '---\nname: demo-skill\ndescription: d\n---\nBody @x.md is prose.\n\n```tool-grants\n'
                   'tools:\n  - tool: finish_task @x.yaml\n```\n')
        self.assertEqual(self.ids(rules.check_pack_directives),
                         [('modules/demo/.skills/demo-skill/SKILL.md', 9, 'rights_pack_directive')],
                         'проза навыка — по правилам включений, блок прав — по правилам пачек')

    # --- источник ---

    def test_own_and_critical_sources_are_silent(self):
        self.table(('files',))
        self.write('modules/demo/.roles/parts/finish.yaml', FINISH)
        self.write('modules/files/.roles/parts/finish.yaml', FINISH)
        self.write('modules/demo/.roles/worker.md', role('tools:\n@parts/finish.yaml\n'))
        self.write('modules/demo/.roles/other.md', role('tools:\n@../../files/.roles/parts/finish.yaml\n',
                                                        name='demo.other'))
        self.assertEqual(self.found(rules.check_pack_sources), [])

    def test_a_foreign_non_critical_source_is_refused(self):
        self.write('modules/images/.roles/parts/finish.yaml', FINISH)
        self.write('modules/demo/.roles/worker.md', role('tools:\n@../../images/.roles/parts/finish.yaml\n'))
        [(rel, line, rule, detail)] = self.found(rules.check_pack_sources)
        self.assertEqual((rel, line, rule), ('modules/demo/.roles/worker.md', 11, 'rights_pack_source'))
        self.assertIn('images', detail)

    # --- пачка сама по себе ---

    def test_a_broken_pack_is_refused_at_its_own_line(self):
        self.write('modules/demo/.roles/parts/broken.yaml', HEADER + '  - tool: finish_task\n   bad: 1\n')
        self.write('modules/demo/.roles/worker.md', role('tools:\n@parts/broken.yaml\n'))
        self.assertEqual(self.ids(rules.check_pack_yaml),
                         [('modules/demo/.roles/parts/broken.yaml', 3, 'rights_pack_yaml')])

    def test_a_missing_pack_is_refused_at_the_directive(self):
        self.write('modules/demo/.roles/worker.md', role('tools:\n@parts/ghost.yaml\n'))
        [(rel, line, rule, detail)] = self.found(rules.check_pack_yaml)
        self.assertEqual((rel, line, rule), ('modules/demo/.roles/worker.md', 11, 'rights_pack_yaml'))
        self.assertIn('ghost.yaml', detail)

    def test_a_good_deny_pack_is_silent(self):
        self.write('modules/demo/.roles/parts/no_delete.yaml', HEADER + '  - delete_file\n')
        self.write('modules/demo/.roles/worker.md', role('tools:\n' + FINISH[len(HEADER):] +
                                                         'deny:\n@parts/no_delete.yaml\n'))
        self.assertEqual(self.found(rules.check_pack_yaml), [])

    # --- повтор тула ---

    def test_a_tool_repeated_through_a_pack_is_refused(self):
        self.write('modules/demo/.roles/parts/finish.yaml', FINISH)
        self.write('modules/demo/.roles/worker.md', role('tools:\n@parts/finish.yaml\n' + FINISH[len(HEADER):]))
        [(rel, _line, rule, detail)] = self.found(rules.check_duplicates)
        self.assertEqual((rel, rule), ('modules/demo/.roles/worker.md', 'duplicate_tool_right'))
        self.assertIn('finish_task', detail)

    def test_different_tools_are_silent(self):
        self.write('modules/demo/.roles/parts/finish.yaml', FINISH)
        self.write('modules/demo/.roles/worker.md', role('tools:\n@parts/finish.yaml\n  - tool: read_file\n'))
        self.assertEqual(self.found(rules.check_duplicates), [])

    # --- прежние правила видят пачки ---

    def test_a_dangerous_assertion_is_caught_in_the_pack_and_through_the_role(self):
        self.write('modules/demo/.roles/parts/open.yaml', HEADER + '  - tool: read_file\n    arguments:\n      path:\n'
                                                                   '        constraint: |\n          assert: const.true\n')
        self.write('modules/demo/.roles/worker.md', role('tools:\n@parts/open.yaml\n'))
        self.assertEqual(self.ids(rules.check_rights),
                         [('modules/demo/.roles/parts/open.yaml', 6, 'dangerous_assertion_in_rights'),
                          ('modules/demo/.roles/worker.md', 11, 'dangerous_assertion_in_rights')])

    def test_an_interroom_twin_through_a_pack(self):
        self.write('modules/demo/.roles/parts/send.yaml', HEADER + '  - tool: send_message_interroom\n')
        self.write('modules/demo/.roles/worker.md', role('tools:\n@parts/send.yaml\n  - tool: send_message\n'))
        self.assertEqual(self.ids(rules.check_twins),
                         [('modules/demo/.roles/worker.md', 12, 'interroom_twin_in_rights')])

    def test_the_convention_sees_rights_of_a_pack(self):
        self.write('modules/demo/.roles/parts/finish.yaml', FINISH)
        self.write('modules/demo/.roles/worker.md', role('tools:\n  - tool: get_alive_parent_id\n@parts/finish.yaml\n'))
        self.assertEqual(self.found(rules.check_convention), [])

    def test_the_rules_are_refusals_and_run_with_the_repository(self):
        from tools.lint import run
        levels = {rule.id: rule.level for rule, _check in run.REPO_RULES}
        for name in ('rights_pack_directive', 'rights_pack_source', 'rights_pack_yaml', 'duplicate_tool_right'):
            self.assertEqual(levels[name], core.LEVEL_ERROR, name)
        for check in (rules.check_pack_directives, rules.check_pack_sources, rules.check_pack_yaml,
                      rules.check_duplicates):
            self.assertEqual(check(core.ROOT, ()), [], check.__name__)
