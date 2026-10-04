# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Код внешней среды в модулях (ТЗ 1.11г §1 п.11–14, §2.3): файл с пометкой, папка `external_environment` на любой
глубине, участок между метками. Правила системы там не действуют; действует одно — «здесь не поднимают ядро», и оно
проверяет цепочку импортов внутри репозитория. Обычный код не лезет во внешнюю среду иначе как ссылкой «класс
внешней среды». Проверяется на временном дереве репозитория."""
import os
import tempfile

from tests.base import FmaosTestCase
from tools.lint import core, rules_external, run

HEADER = '# SPDX-License-Identifier: Apache-2.0\n# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)\n'


class _Tree:
    def __init__(self, root):
        self.root = root

    def write(self, rel, body, header=HEADER):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(header + body)
        return path

    def unit(self, rel):
        return core.parse(os.path.join(self.root, rel), rel, core.area_of(rel))


class ExternalEnvironmentLintTest(FmaosTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tree = _Tree(folder.name)

    def violations(self, rel, rules=None):
        unit = self.tree.unit(rel)
        return [(v.rule.id, v.line) for v in core.check_units([unit], rules or run.ALL_RULES)]

    def test_marked_file_and_folder_are_external(self):
        self.tree.write('modules/demo/codec.py', '# external-environment\nimport subprocess\n')
        self.tree.write('modules/demo/tools/render/external_environment/engine.py', 'import subprocess\n')
        self.tree.write('modules/demo/plain.py', 'X = 1\n')
        self.tree.write('kernel/marked.py', '# external-environment\nX = 1\n')
        self.assertEqual(self.tree.unit('modules/demo/codec.py').area, core.AREA_EXTERNAL)
        self.assertEqual(self.tree.unit('modules/demo/tools/render/external_environment/engine.py').area,
                         core.AREA_EXTERNAL)
        self.assertEqual(self.tree.unit('modules/demo/plain.py').area, core.AREA_MODULES)
        self.assertEqual(self.tree.unit('kernel/marked.py').area, core.AREA_KERNEL, 'пометка действует только в модулях')
        self.assertNotIn(core.AREA_EXTERNAL, core.SYSTEM_AREAS)

    def test_system_rules_do_not_apply_to_external_code(self):
        self.tree.write('modules/demo/external_environment/codec.py',
                        'import subprocess\nimport threading\nimport json\n\n\ndef run(path):\n'
                        '    print(path)\n    with open(path) as f:\n        return json.loads(f.read()), subprocess, threading\n')
        self.assertEqual(self.violations('modules/demo/external_environment/codec.py'), [])

    def test_system_rules_are_silent_inside_fragment_and_loud_outside(self):
        self.tree.write('modules/demo/state.py',
                        '# begin-external-environment-fragment\ndef raw(path):\n    with open(path) as f:\n'
                        '        return f.read()\n# end-external-environment-fragment\n\n\ndef bad(path):\n'
                        '    return open(path)\n')
        found = self.violations('modules/demo/state.py')
        self.assertEqual([rule for rule, _line in found], ['outside_world_outside_acts'])
        self.assertEqual(found[0][1], 11, 'нарушение вне участка — на своей строке')

    def test_kernel_raised_through_a_chain_of_imports(self):
        self.tree.write('modules/demo/helper.py', 'from modules.demo import deeper\n')
        self.tree.write('modules/demo/deeper.py', 'import kernel.kernel\n')
        self.tree.write('modules/demo/external_environment/codec.py', 'from modules.demo import helper\n')
        found = self.violations('modules/demo/external_environment/codec.py', rules_external.RULES)
        self.assertEqual(found, [('external_no_kernel', 3)])

    def test_clean_chain_is_allowed(self):
        self.tree.write('modules/demo/lib/pixels.py', 'def flip(data):\n    return data[::-1]\n')
        self.tree.write('modules/demo/external_environment/codec.py', 'from modules.demo.lib import pixels\n')
        self.assertEqual(self.violations('modules/demo/external_environment/codec.py', rules_external.RULES), [])

    def test_system_code_imports_marked_file_or_fragment_name_from_another_file(self):
        self.tree.write('modules/demo/codec.py', '# external-environment\ndef decode():\n    return 1\n')
        self.tree.write('modules/demo/frag.py', '# begin-external-environment-fragment\ndef raw():\n    return 1\n'
                                                '# end-external-environment-fragment\n\n\ndef clean():\n    return 2\n')
        self.tree.write('modules/demo/user.py', 'from modules.demo import codec\nfrom modules.demo.frag import raw\n'
                                                'from modules.demo.frag import clean\n')
        found = self.violations('modules/demo/user.py', rules_external.RULES)
        self.assertEqual(found, [('external_boundary', 3), ('external_boundary', 4)])

    def test_reference_into_external_folder(self):
        self.tree.write('modules/demo/external_environment/codec.py',
                        'class Codec:\n    def next(self):\n        return None\n')
        self.tree.write('modules/demo/effectors.py', "from kernel.multimodal import ExternalClass\n\n"
                                                     "CODEC = ExternalClass('modules.demo.external_environment.codec', "
                                                     "'Codec')\nPLAIN = ExternalClass('modules.demo.lib.plain', 'X')\n")
        self.tree.write('modules/demo/lib/plain.py', 'class X:\n    def next(self):\n        return None\n')
        found = self.violations('modules/demo/effectors.py', rules_external.RULES)
        self.assertEqual(found, [('external_class_reference', 6)], 'ссылка в обычный код — нарушение')
