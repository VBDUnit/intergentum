# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Реальные дерево описания, YAML-декларации и движок ограничений для маршрутов справки."""
from pathlib import Path
from types import SimpleNamespace

from kernel.lib.strict_yaml import dumps
from kernel.tools.model import ToolArgument
from tests._support import world
from tests.contract.kernel.rules_engine._support import RulesContractCase, as_module
from tools.lint import optional_tool_rights as audit
from tools.lint.core import LEVEL_HINT


def length(n):
    return {'constraint': f'assert: str.length_in_range\nmin: 1\nmax: {n}'}


def grant(tool, **args):
    return {'tool': tool, 'arguments': args} if args else {'tool': tool}


class HelpTest(RulesContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_rules_kernel()
        self.base = Path(self.tmp_dir('help-routes-'))
        self.tools = []
        for name in ('describe_tool', 'load_skill', 'demo', 'unrelated'):
            labels = dict(en='Name', ru='Имя')
            args = ((ToolArgument('name', description=labels), ToolArgument('section', description=labels, optional=True))
                    if name == 'describe_tool' else ())
            text = 'Root' + ('\n# Files\nRead\n## Attachments\nUse the ID' if name == 'demo' else '')
            bank = self.kernel.tools.kernel_prepare_tool_description_non_atomic(name, dict(en=text, ru='Описание'), args)
            self.tools.append(SimpleNamespace(name=name, aliases=(), arguments=args, visible=True, enabled=True,
                                              help=bank, meta=()))
        self.help = grant('describe_tool', name=length(64), section=length(4096))
        self.module = self.base / 'modules' / 'demo'
        self.role = self.module / '.roles' / 'reader.md'
        self.skill = self.module / '.skills' / 'manual' / 'SKILL.md'
        for path in (self.role, self.skill):
            world.makedirs(str(path.parent), exist_ok=True)

    def write(self, *tools, deny=(), prose=''):
        yaml = dumps(dict(name='reader', tools=list(tools), **({'deny': list(deny)} if deny else {})))
        world.write_text(str(self.role), '---\n' + yaml + '---\n' + prose)

    def load(self, example):
        block = dumps(dict(tools=[grant('demo')]))
        world.write_text(str(self.skill), '---\nname: manual\n---\n' + example + '\n~~~tool-grants\n' + block + '~~~\n')

    def check(self):
        issues, unchecked, *_ = audit.check(self.base, self.tools, kernel=self.kernel)
        self.assertEqual(unchecked, [])
        return issues

    def test_denial_empty_missing_and_two_names(self):
        self.write(self.help, grant('demo'))
        self.assertEqual(self.check(), [])
        self.write(self.help, grant('demo'), deny=['describe_tool'])
        self.assertTrue(self.check())
        for key in ['name', 'section']:
            for value in (None, {'grant': 'none'}, {'constraint': 'assert: const.false'}, length(2)):
                with self.subTest(key=key, field=value):
                    args = dict(self.help['arguments'])
                    if value is None:
                        del args[key]
                    else:
                        args[key] = value
                    self.write(grant('describe_tool', **args), grant('demo'))
                    self.assertTrue(any(v.rule.level != LEVEL_HINT for v in self.check()))
        self.help['arguments']['name'] = {'constraint': 'assert: str.value_in\nvalues: [describe_tool, load_skill]'}
        self.write(self.help, grant('demo'))
        self.assertIn('demo', self.check()[0].detail)
        self.write(self.help, grant('load_skill', skill_name=length(50)))
        self.assertEqual(self.check(), [])  # No obligation to open chapters on an inaccessible tool.

    def test_flat_tools_do_not_hide_an_unusable_section_grant(self):
        self.help['arguments']['section'] = {'constraint': 'assert: const.false'}
        self.write(self.help)
        issue, = self.check()
        self.assertIn('describe_tool.section', issue.detail)
        self.assertNotEqual(issue.rule.level, LEVEL_HINT)

    def test_real_navigation_after_skill_and_literal_method(self):
        self.write(self.help, grant('load_skill', skill_name=length(50)))
        call = '~~~yaml\ntool: describe_tool\nname: demo\nsection: FI_les/ATT-achments\n~~~\n'
        self.load(call)
        self.assertEqual(self.check(), [])
        self.load(call.replace('ATT-achments', 'Misspelled'))
        issue, = self.check()
        for word in ('reader', 'manual', 'Misspelled', 'demo'):
            self.assertIn(word, issue.detail)
        self.assertTrue(issue.rel.endswith('manual/SKILL.md'))
        self.load('~~~yaml\ntool: describe_tool\nname: demo\n~~~\n')
        self.help['arguments']['section'] = {'constraint': 'assert: "[not] str.value_in"\nvalues: [Files/Attachments]'}
        self.write(self.help, grant('load_skill', skill_name=length(50)))
        self.assertIn('Files/Attachments', self.check()[0].detail)
        self.write(self.help, prose='~~~yaml\ntool: load_skill\nskill_name: manual\n~~~\n')
        self.assertIn('manual', self.check()[0].detail)

    def test_unknown_is_explicit(self):
        self.help['arguments']['name'] = {
            'uses': ['section'],
            'constraint': dumps({'assert': 'dict.value_asserts', 'key': 'value',
                                 'inner': {'assert': 'str.length_in_range', 'min': 1, 'max': 64}}),
        }
        self.write(self.help, grant('demo'))
        issues = self.check()
        self.assertTrue(issues)
        self.assertTrue(all(v.rule.level == LEVEL_HINT and 'uses' in v.detail for v in issues))

    def test_an_unknown_answer_cannot_mask_another_error(self):
        self.help['arguments']['name']['uses'] = ['section']
        self.write(self.help, grant('demo'), prose='~~~yaml\ntool: describe_tool\nname: demo\nsection: Missing\n~~~\n')
        issues = self.check()
        self.assertTrue(any(v.rule.level == LEVEL_HINT and 'uses' in v.detail for v in issues))
        self.assertTrue(any(v.rule.level != LEVEL_HINT and 'Missing' in v.detail for v in issues))

    def test_only_the_needed_branches_must_be_synchronous(self):
        calls = []

        def cached(value):
            calls.append('sync')
            return True

        async def ask(value):
            calls.append('ask')
            return True

        with as_module('tester'):
            self.kernel.rules.kernel_register_assertion_atomic(
                'stand.ask', cached, (), False, 'запрос решения', can_run_sync=lambda value: False, body_async=ask,
                prose={'ru': lambda params: 'подтверждение', 'en': lambda params: 'confirmation'})
        known = {'assert': 'str.length_in_range', 'min': 1, 'max': 64}
        question = {'assert': 'stand.ask'}
        for pair in ([question, known], [known, question], [question]):
            source = dumps({'assert': 'bool.at_least_n', 'n': 1, 'inners': pair})
            self.help['arguments']['name'] = {'constraint': source}
            self.write(self.help, grant('demo'))
            issues = self.check()
            if known in pair:
                self.assertEqual(issues, [])
            else:
                self.assertTrue(issues)
                self.assertTrue(all(v.rule.level == LEVEL_HINT for v in issues))
        self.assertEqual(calls, [])
