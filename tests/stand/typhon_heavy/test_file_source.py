# SPDX-License-Identifier: Apache-2.0
"""Acceptance boundaries before forwarding a saved program to run_python."""
import importlib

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
