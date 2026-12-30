# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Acceptance boundaries and execution of saved programs through run_python_file."""
import importlib
from pathlib import Path

from kernel.entities.meta import AREA_GLOBAL
from tests.stand.skills._support import COPIES, SkillsStandCase
from tests.stand.typhon_heavy._support import HeavyStandCase


class SavedSourceTest(HeavyStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.runner = importlib.import_module("modules.typhon_heavy.tools.run_python_file")

    def test_limit_counts_characters_and_keeps_the_program_intact(self):
        source = 'я' * (self.runner.SOURCE_LIMIT - 1)
        self.assertEqual(self.runner.source_text(dict(path='script.py', text=source, truncated=False)), source)
        for source in ['', '    value = 1\r\n\n', '---\ntool: x\n']:
            self.assertEqual(self.runner.source_text(dict(path='script.py', text=source, truncated=False)), source)

    def test_refusal_and_incomplete_results_never_become_source(self):
        for result in [None, {}, {'refused': 'missing'}, {'text': 'short', 'truncated': False},
                       dict(path='', text='short', truncated=False), dict(path='script.py', text='short'),
                       dict(path='script.py', text='short', truncated=True), dict(path='script.py', text='short', damaged=True, truncated=False),
                       dict(path='script.py', text='x' * self.runner.SOURCE_LIMIT, truncated=False),
                       dict(path='script.py', text='x' * (self.runner.SOURCE_LIMIT + 1), truncated=True)]:
            with self.subTest(keys=list(result) if result else None), self.assertRaises(self.runner.FileRunError):
                self.runner.source_text(result)


class SavedExecutionTest(SkillsStandCase):
    COPIES = COPIES + ('typhon_heavy', 'forwarding')
    TABLE = {name: {'critical': True} for name in COPIES}

    async def test_augmented_target_through_both_runners(self):
        agent = self.agent()
        allow = {'constraint': 'assert: const.true'}
        for tool, names in (('read_file', ('path', 'max_len', 'mode', 'format')),
                            ('run_python_file', ('path', 'paths')), ('run_python', ('script', 'paths'))):
            await self.grant(agent, dict(tool=tool, arguments={name: allow for name in names}))
        source = """events = []
items = [[1]]
alias = items[0]
def index(): events.append('index'); return 0
def rhs():
    events.append('rhs')
    items[0] = [99]
    return [2 ** 3]
items[index()] += rhs()
assert events == ['index', 'rhs']
assert items[0] is alias
alias *= 2
assert items == [[1, 8, 1, 8]]
sum(alias)"""
        path = Path(self.workspace, 'operators.py')
        self.addCleanup(path.unlink, missing_ok=True)
        path.write_text(source, encoding='utf-8')
        for tool, arguments in (('run_python', (('script', source),)),
                                ('run_python_file', (('path', path.name),))):
            with self.subTest(tool=tool):
                result = await self.tool(agent, tool, arguments)
                self.assertIsNotNone(result.message, result.error_text)
                values = [part.text for part in result.message.chunks_non_atomic()
                          if part.meta.try_get(AREA_GLOBAL, 'script_output') == (True, 'value')]
                self.assertEqual(values, ['18'], result.text)
