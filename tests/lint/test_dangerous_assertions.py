# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Перечень опасных утверждений и проверка файлов прав модулей (решение владельца 02.11): на временном дереве — роль,
навык и права GUI-активности с `const.true` дают отказ с адресом строки, политики и чужие папки не смотрятся; перечень
репозитория разбирается, строка не по форме — отказ с номером, а не тихий пропуск."""
import os
import shutil
import tempfile

from tests.base import FmaosTestCase
from tools.lint import rules_roles_skills

HEADER = '<!-- SPDX-License-Identifier: CC-BY-4.0 -->\n'
ROLE = """---
# SPDX-License-Identifier: CC-BY-4.0
name: demo
tools:
  - tool: send_message
    arguments:
      text: {assert: const.true}
---
"""
CLEAN = """---
# SPDX-License-Identifier: CC-BY-4.0
name: demo
tools:
  - tool: send_message
    arguments:
      text: {assert: str.length_in_range, params: {min: 1, max: 1992}}
---
"""


class DangerousAssertionsTest(FmaosTestCase):
    def setUp(self):
        super().setUp()
        self.root = tempfile.mkdtemp(prefix='dangerous-')
        self.addCleanup(shutil.rmtree, self.root, True)

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write(text)
        return path

    def found(self):
        return sorted((v.rel, v.line) for v in rules_roles_skills.check_rights(self.root, ()))

    def test_rights_files_of_every_kind_are_refused(self):
        self.write('modules/demo/.roles/demo.md', ROLE)
        self.write('modules/demo/.skills/demo-skill/SKILL.md', ROLE)
        self.assertEqual(self.found(), [('modules/demo/.roles/demo.md', 7),
                                        ('modules/demo/.skills/demo-skill/SKILL.md', 7)])

    def test_rights_of_the_interface_window_are_not_judged(self):
        """Решение владельца 03.11: человеку в окне можно всё — права GUI-активности (`.gui/rights`) линтер не судит."""
        self.write('modules/demo/.gui/rights/viewer.yaml', ROLE)
        self.assertEqual(self.found(), [])

    def test_rights_built_by_code_are_not_judged(self):
        """Решение владельца 02.11 (поправка): запрет — для ролей и навыков; право, которое модуль выдаёт себе кодом,
        не судится: тул и так волен делать кодом что угодно."""
        from tools.lint import run
        self.assertNotIn('dangerous_assertion', {rule.id for rule in run.ALL_RULES})
        bad = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'dangerous_assertion')
        self.assertFalse(os.path.exists(bad), 'пары нарушитель/соблюдатель у снятого правила нет')

    def test_real_constraints_and_other_folders_are_silent(self):
        self.write('modules/demo/.roles/demo.md', CLEAN)
        self.write('modules/demo/.compress/default.yaml', ROLE)
        self.write('modules/demo/notes/demo.md', ROLE)
        self.assertEqual(self.found(), [])

    def test_markdown_prose_may_name_it_rights_may_not(self):
        """В markdown судятся шапка роли и блоки кода (права и их примеры); проза вправе назвать опасное утверждение,
        объясняя, почему его нельзя."""
        skill = (HEADER + '# Rights\n\nNever write `const.true`: it lets anything through.\n\n```tool-grants\ntools:\n'
                 '  - tool: write_file\n    arguments:\n      text:\n        constraint: |\n          assert: const.true\n```\n')
        self.write('modules/demo/.skills/demo-skill/SKILL.md', skill)
        self.assertEqual(self.found(), [('modules/demo/.skills/demo-skill/SKILL.md', 12)], 'только строка в блоке')

    def test_the_name_is_matched_as_a_whole_word(self):
        names = {'const.true': 'w'}
        self.assertEqual(rules_roles_skills.find('a: const.true\nb: const.trueish xconst.true const.true.x', names),
                         [(1, 3, 'const.true')])

    def test_the_warning_travels_with_the_violation(self):
        self.write('modules/demo/.roles/demo.md', ROLE)
        detail = rules_roles_skills.check_rights(self.root, ())[0].detail
        self.assertIn('const.true', detail)
        self.assertIn(rules_roles_skills.read_list()['const.true'], detail)

    def test_the_repository_list_parses_and_names_const_true(self):
        self.assertIn('const.true', rules_roles_skills.read_list())

    def test_a_malformed_list_line_is_a_refusal_with_its_number(self):
        broken = {
            'без табуляции': 'const.true предупреждение\n',
            'пустое предупреждение': 'const.true\t \n',
            'пробел перед именем': ' const.true\tпредупреждение\n',
        }
        for case, text in broken.items():
            with self.subTest(case=case):
                path = self.write('list.txt', '# комментарий\n\n' + text)
                with self.assertRaises(ValueError) as caught:
                    rules_roles_skills.read_list(path)
                self.assertIn(':3:', str(caught.exception))
