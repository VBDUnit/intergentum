# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Парность прав и покрытие пакетов/разделов: настоящие YAML и движок утверждений, без исполнения фасадов теста."""
import os

from kernel.lib.strict_yaml import dumps
from tests._support import world
from tests.base import FmaosTestCase, ROOT
from tests.contract.kernel.rules_engine._support import RulesContractCase
from tools.lint import core, rules_python_packages as rules

CATALOG = {'pillow': ('Pillow', ('filters', 'animation')), 'documents': ('Documents', ('docx_more',))}


def enum(*names):
    return 'assert: str.value_in\nvalues: [' + ', '.join(names) + ']\ncase_sensitive: false\n'


def grant(tool, **constraints):
    right = {'tool': tool}
    if constraints:
        right['arguments'] = {name: {'constraint': tree} for name, tree in constraints.items()}
    return right


def run(tree=None):
    return grant('run_python', **({'packages': tree} if tree is not None else {}))


def describe(packages=None, sections=None):
    return grant('describe_package', package=packages or enum('Pillow', 'Documents'),
                 section=sections or 'assert: str.length_in_range\nmin: 1\nmax: 1992\n')


class PythonDocumentationTest(RulesContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_rules_kernel()
        self.root = self.tmp_dir('python-documentation-')

    def write(self, tools, deny=(), *, skill=False, prefix=''):
        rel = ('modules/demo/.skills/nested/demo/SKILL.md' if skill else 'modules/demo/.roles/demo.md')
        path = os.path.join(self.root, rel)
        world.makedirs(os.path.dirname(path), exist_ok=True)
        document = dumps({**({'tools': tools} if tools else {'tools': ''}), **({'deny': list(deny)} if deny else {})})
        text = ('---\nname: demo\n---\n' + prefix + '\n```tool-grants\n' + document + '```\n' if skill
                else '---\nname: demo\n' + document + '---\n' + prefix)
        world.write_text(path, text)
        return path

    def found(self):
        return [item.detail for item in rules.check(self.root, (), catalog=CATALOG, kernel=self.kernel)]

    def test_missing_right_and_denied_right_are_errors(self):
        self.write([run(enum('Pillow'))])
        self.assertIn('describe_package', self.found()[0])
        self.write([run(enum('Pillow')), describe()], deny=['describe_package'])
        self.assertIn('действующее право', self.found()[0])

    def test_package_coverage_is_inclusion_not_equality(self):
        self.write([run(enum('Pillow')), describe()])
        self.assertEqual(self.found(), [])
        self.write([run(enum('Pillow', 'Documents')), describe(enum('Pillow'))])
        self.assertIn('Documents', self.found()[0])

    def test_overview_alone_and_a_restricted_section_are_insufficient(self):
        self.write([run(enum('Pillow')), grant('describe_package', package=enum('Pillow'))])
        self.assertIn('покрытие не проверено', self.found()[0])
        self.write([run(enum('Pillow')), describe(sections=enum('filters'))])
        self.assertIn('Pillow/animation', self.found()[0])

    def test_optional_marker_contributes_no_package_bound(self):
        omitted = {'tool': 'run_python', 'arguments': {'packages': {'grant': 'none'}}}
        self.write([omitted, describe()])
        self.assertEqual(self.found(), [])
        self.write([omitted, run(enum('Pillow')), describe(enum('Documents'))])
        self.assertIn('Pillow', self.found()[0])

    def test_section_length_is_checked_against_real_section_names(self):
        self.write([run(enum('Pillow')), describe(sections='assert: str.length_in_range\nmin: 1\nmax: 3')])
        self.assertIn('Pillow/filters', self.found()[0])

    def test_each_skill_is_self_contained_and_prose_does_not_grant(self):
        self.write([run(enum('Pillow'))], skill=True, prefix='Call describe_package to learn the API.')
        self.assertIn('describe_package', self.found()[0])
        self.write([run(enum('Pillow')), describe()], skill=True)
        self.assertEqual(self.found(), [])

    def test_package_combinations_require_documentation_for_every_member(self):
        self.write([run(enum('Pillow;Documents')), describe(enum('Pillow'))])
        self.assertIn('Documents', self.found()[0])

    def test_fixed_and_split_lists_must_cover_the_second_package(self):
        for tree in (enum('"Pillow,Documents"'), enum('"Pillow, Pillow;Documents"'),
                     *(dumps({'assert': 'str.split_each', 'separators': separators,
                              'inner': {'assert': 'str.value_in', 'values': ['Pillow', 'Documents']}})
                       for separators in ([',', ';'], [';', ',']))):
            for runner in rules.RUNNERS:
                with self.subTest(tree=tree, runner=runner):
                    self.write([grant(runner, packages=tree), describe(enum('Pillow'))])
                    self.assertIn('не покрывает пакет Documents', self.found()[0])
                    self.write([grant(runner, packages=tree), describe()])
                    self.assertEqual(self.found(), [])
        self.assertIsNone(rules.package_bound({'assert': 'str.split_each', 'separators': [',', ';', '/'],
                                              'inner': {'assert': 'str.value_in', 'values': ['Pillow']}}))

    def test_split_each_and_or_are_analyzed_but_unknown_union_is_not_silently_accepted(self):
        from tools.rights_trees.skills import listed
        tree = listed(';', ('Pillow', 'Documents'), case_sensitive=False)
        self.write([run(tree), describe()])
        self.assertEqual(self.found(), [])
        wide = 'assert: bool.at_least_n\nn: 1\ninners:\n  - assert: str.value_in\n    values: [Pillow]\n  - assert: str.length_in_range\n    min: 1\n    max: 100\n'
        self.write([run(wide), describe()])
        self.assertIn('не доказана конечная', self.found()[0])

    def test_intersecting_rights_and_syntax_are_not_ignored(self):
        self.write([run(enum('Pillow')), describe(), describe(enum('Documents'))])
        self.assertIn('Pillow', self.found()[0])
        self.write([run('assert: str.value_in\nvalues: [Pillow]\nextra: bad'), describe()])
        self.assertIn('покрытие не проверено', self.found()[0])

    def test_pure_calculator_still_requires_the_pair_but_no_facade_access(self):
        for tree in (None, 'assert: const.false'):
            self.write([run(tree)])
            self.assertTrue(self.found())
            self.write([run(tree), describe('assert: const.false')])
            self.assertEqual(self.found(), [])

    def test_unknown_context_and_unknown_package_are_reported(self):
        described = describe()
        described['arguments']['package']['uses'] = ['imports']
        self.write([run(enum('Pillow')), described])
        self.assertIn('неизвестного контекста', self.found()[0])
        self.write([run(enum('Ghost')), describe()])
        self.assertIn('нет в каталоге', self.found()[0])

    def test_package_dependent_sections_use_the_real_engine(self):
        described = describe()
        described['arguments']['section'] = {'uses': ['package'], 'constraint':
            'assert: bool.all\ninners:\n  - assert: dict.value_asserts\n    key: package\n    inner:\n      assert: str.value_in\n      values: [Pillow]\n  - assert: dict.value_asserts\n    key: value\n    inner:\n      assert: str.value_in\n      values: [filters, animation]\n'}
        self.write([run(enum('Pillow')), described])
        self.assertEqual(self.found(), [])

    def test_explicitly_denied_runner_and_full_python_do_not_trigger(self):
        self.write([run(enum('Pillow'))], deny=['run_python'])
        self.assertEqual(self.found(), [])
        self.write([grant('run_python_full')], prefix='run_python')
        self.assertEqual(self.found(), [])

    def test_file_runner_is_checked_independently(self):
        file_right = grant('run_python_file', packages=enum('Documents'))
        self.write([run(enum('Pillow')), file_right, describe(enum('Pillow'))])
        self.assertIn('Documents', self.found()[0])
        self.write([file_right, describe()])
        self.assertEqual(self.found(), [])

    def test_flow_yaml_and_case_insensitive_tool_names_are_not_bypasses(self):
        path = self.write([])
        world.write_text(path, '---\nname: demo\ntools: [{tool: RUN_PYTHON}]\n---\n')
        self.assertIn('describe_package', self.found()[0])
        world.write_text(path, '---\nname: demo\ntools: [{tool: "run_\\u0070ython"}]\n---\n')
        self.assertIn('describe_package', self.found()[0])

    def test_rule_is_a_refusal_in_the_normal_runner(self):
        from tools.lint import run as runner
        self.assertIn((rules.RULE, rules.check), runner.REPO_RULES)
        self.assertEqual(rules.RULE.level, core.LEVEL_ERROR)


class PythonDocumentationRepositoryTest(FmaosTestCase):
    def test_all_module_roles_and_skills_with_the_worker_catalog(self):
        # Собственный процесс: каталог не исполняет фасады у линтера; никакое живое ядро другого теста не мешает.
        code = ('from tools.lint.rules_python_packages import check\n'
                'from tools.lint.core import ROOT\n'
                'found = check(ROOT, ())\n'
                'print("\\n".join(item.format() for item in found))\n'
                'raise SystemExit(bool(found))\n')
        result = world.run_process([world.PYTHON, '-c', code], cwd=ROOT, capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
