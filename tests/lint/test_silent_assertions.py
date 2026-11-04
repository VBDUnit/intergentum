# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждение без прозы — только по перечню документа двойного назначения `docs_ru/dev/silent_assertions.md`
(ТЗ «Порядок 04.11» §7). Пустая проза строковыми литералами при регистрации — `proses('', '')`, `prose('', '')`,
декораторы `leaf` / `composite` с пустыми шаблонами — у утверждения не из перечня — отказ; битый перечень — отказ с
адресом строки. На временном дереве."""
import os
import shutil
import tempfile

from tests.base import FmaosTestCase
from tools.lint import core, rules_assertions

DOC = """# Утверждения без прозы

## Перечень

- `const.true` — ничего не ограничивает (решение владельца 04.11)
"""
KERNEL = """from kernel.rules.builtin._base import proses


def register(engine):
    engine.add(ConstantAssertion('const.true', None, None, 'всегда верно', True, proses('', '')))
    engine.add(ConstantAssertion('const.false', None, None, 'всегда ложно', False, proses('всегда ложно', 'false')))
"""
MODULE = """from kernel.rules.builtin._base import leaf, prose


def descriptor():
    return dict(name='demo.quiet', body=None, schema=(), sync_allowed=True, description='x', prose=prose('', ''))


@leaf('demo.leaf_quiet', (), '', '')
def demo_leaf(argument):
    return True


@leaf('demo.leaf_speaks', (), 'говорит', 'speaks')
def demo_leaf_speaks(argument):
    return True
"""


class SilentAssertionsTest(FmaosTestCase):
    def setUp(self):
        super().setUp()
        self.root = tempfile.mkdtemp(prefix='silent-')
        self.addCleanup(shutil.rmtree, self.root, True)

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write(text)

    def found(self):
        units = [unit for unit in core.collect(self.root) if unit.rel.endswith('.py')]
        return sorted((v.rel, v.line, v.detail) for v in rules_assertions.check_silent(self.root, units))

    def test_a_listed_silent_assertion_is_allowed(self):
        self.write(rules_assertions.LIST, DOC)
        self.write('kernel/rules/engine.py', KERNEL)
        self.assertEqual(self.found(), [])

    def test_an_unlisted_silent_assertion_is_refused(self):
        self.write(rules_assertions.LIST, DOC)
        self.write('modules/demo/assertions/quiet.py', MODULE)
        found = self.found()
        self.assertEqual([(rel, line) for rel, line, _detail in found],
                         [('modules/demo/assertions/quiet.py', 5), ('modules/demo/assertions/quiet.py', 8)])
        self.assertIn('demo.quiet', found[0][2])
        self.assertIn('demo.leaf_quiet', found[1][2])

    def test_a_broken_list_is_refused_with_its_line(self):
        self.write(rules_assertions.LIST, DOC.replace('- `const.true`', '* const.true'))
        found = self.found()
        self.assertEqual([(rel, line) for rel, line, _detail in found], [(rules_assertions.LIST, 5)])

    def test_the_rule_runs_with_the_repository_and_the_repository_is_clean(self):
        from tools.lint import run
        self.assertIn('silent_assertion_listed', {rule.id for rule, _check in run.REPO_RULES})
        units = core.collect(core.ROOT, 'kernel') + core.collect(core.ROOT, 'modules')
        self.assertEqual(rules_assertions.check_silent(core.ROOT, units), [])
        self.assertIn('const.true', rules_assertions.read_list(core.ROOT))
