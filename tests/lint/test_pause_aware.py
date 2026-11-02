# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Перечень тулов `pause_aware` — документ двойного назначения (арх 000; арх 044 §7г): линтер читает машинный раздел
«Перечень» и сверяет его с кодом в обе стороны. На временном дереве: разбор перечня (любой сбой — отказ с адресом),
флаг у тула из перечня молчит, у тула другого модуля — отказ, строка перечня без флага в коде — отказ."""
import os
import shutil
import tempfile

from tests.base import FmaosTestCase
from tools.lint import core, rules_pause_aware

HEADER = '# SPDX-License-Identifier: Apache-2.0\n# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)\n'
LIST = """# APPENDIX
**Документ двойного назначения.** Машиной читаются разделы: «Перечень».

## Перечень

| Модуль | Тул | Основание |
|---|---|---|
| `demo` | `demo_server` | решение владельца |
"""
DESCRIPTOR = HEADER + """NAME = 'demo_server'


def descriptor():
    return dict(name=NAME, description={}, pause_aware=True)
"""
CALL = HEADER + """def init(ctx):
    ctx.kernel_register_tool_atomic('demo_server', body, {}, default_timeout=0, pause_aware=True)


async def body():
    return None
"""


class PauseAwareListTest(FmaosTestCase):
    def setUp(self):
        super().setUp()
        self.root = tempfile.mkdtemp(prefix='pause-aware-')
        self.addCleanup(shutil.rmtree, self.root, True)

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write(text)
        return path

    def unit(self, rel, text):
        return core.parse(self.write(rel, text), rel, core.area_of(rel))

    def listed(self, unit):
        return [v.detail for v in rules_pause_aware.RULE_LISTED.check(unit)]

    def current(self, *units):
        return [v.detail for v in rules_pause_aware.check_list_current(self.root, units)]

    def test_a_listed_tool_is_silent_in_both_forms(self):
        self.write(rules_pause_aware.APPENDIX, LIST)
        descriptor = self.unit('modules/demo/tools/server.py', DESCRIPTOR)
        call = self.unit('modules/demo/main.py', CALL)
        self.assertEqual(self.listed(descriptor), [])
        self.assertEqual(self.listed(call), [])
        self.assertEqual(self.current(descriptor), [], 'строка перечня нашла свой флаг')

    def test_a_tool_listed_for_another_module_is_refused(self):
        self.write(rules_pause_aware.APPENDIX, LIST)
        unit = self.unit('modules/other/main.py', CALL)
        self.assertEqual(len(self.listed(unit)), 1)
        self.assertIn('other/demo_server', self.listed(unit)[0])

    def test_a_list_row_without_a_flag_in_code_is_refused(self):
        self.write(rules_pause_aware.APPENDIX, LIST)
        plain = self.unit('modules/demo/main.py', CALL.replace('pause_aware=True', 'pause_aware=False'))
        found = self.current(plain)
        self.assertEqual(len(found), 1)
        self.assertIn('demo/demo_server', found[0])

    def test_a_missing_list_is_a_refusal_not_silence(self):
        unit = self.unit('modules/demo/main.py', CALL)
        self.assertIn('не найден', self.listed(unit)[0])
        self.assertIn('не найден', self.current(unit)[0])

    def test_a_broken_list_is_a_refusal_with_the_address(self):
        rows = '| `demo` | `demo_server` | решение владельца |'
        broken = {
            'нет заголовка': LIST.replace('## Перечень', '## Список'),
            'два заголовка': LIST + '\n## Перечень\n',
            'лишняя колонка': LIST.replace('| Модуль | Тул | Основание |', '| Модуль | Тул | Основание | Ещё |'),
            'без кавычек': LIST.replace('`demo_server`', 'demo_server'),
            'повтор строки': LIST + rows + '\n',
            'пустое основание': LIST.replace('решение владельца', ''),
        }
        for case, text in broken.items():
            with self.subTest(case=case):
                self.write(rules_pause_aware.APPENDIX, text)
                with self.assertRaises(rules_pause_aware.ListError) as caught:
                    rules_pause_aware.read_list(self.root)
                self.assertIn(rules_pause_aware.APPENDIX, str(caught.exception))
                unit = self.unit('modules/demo/main.py', CALL)
                self.assertEqual(len(self.listed(unit)), 1, 'сбой разбора — отказ у флага')

    def test_the_real_list_parses(self):
        """Перечень репозитория (когда он есть) разбирается: формат машинного раздела меняется только с линтером."""
        from tests.base import ROOT
        if not os.path.exists(os.path.join(ROOT, rules_pause_aware.APPENDIX)):
            self.skipTest('перечень ещё не внесён в канон')
        self.assertIsInstance(rules_pause_aware.read_list(ROOT), set)
