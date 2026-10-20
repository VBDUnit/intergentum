# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тела актов модуля — дверь модуля наружу (навык `modules` §2: папка `acts/`, шаг 5 `init`; навык `acts` §8).

Акт регистрирует и модуль, не только ядро: тело его акта — `modules/<модуль>/acts/**` — то же, что `kernel/acts/builtin/`
у ядра: внешний мир в нём и есть работа. Запрет внешнего мира там молчит; прочие правила модулей (голые потоки,
замыкания тел, импорт чужого модуля) действуют. Вне `acts/` модуль внешнего мира по-прежнему не трогает. Проверяется
на временном дереве репозитория.
"""
import os
import tempfile

from tests.base import FmaosTestCase
from tools.lint import core, run

HEADER = '# SPDX-License-Identifier: Apache-2.0\n# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)\n'
#: Тело акта, которому внешний мир нужен по делу: сигнал процессу, файл /proc, платформа.
ACT_BODY = ('import os\nimport signal\nimport sys\n\n\n'
            'def process_kill(pid, hard):\n'
            '    with open(f"/proc/{pid}/stat", "rb") as handle:\n'
            '        handle.read()\n'
            '    os.kill(pid, signal.SIGKILL if hard else signal.SIGTERM)\n'
            '    return sys.platform\n')


class ModuleActBodiesTest(FmaosTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = folder.name

    def write(self, rel, body):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(HEADER + body)

    def rule_ids(self, rel):
        unit = core.parse(os.path.join(self.root, rel), rel, core.area_of(rel))
        return sorted({v.rule.id for v in core.check_units([unit], run.ALL_RULES)})

    def test_acts_folder_is_recognized(self):
        self.assertTrue(core.is_module_act_body_rel('modules/demo/acts/process.py'))
        self.assertTrue(core.is_module_act_body_rel('modules/demo/acts/deep/inner.py'))
        self.assertFalse(core.is_module_act_body_rel('modules/demo/tools/acts/x.py'), 'acts — только прямо в модуле')
        self.assertFalse(core.is_module_act_body_rel('modules/demo/acts.py'))
        self.assertFalse(core.is_module_act_body_rel('kernel/acts/builtin/sys/__init__.py'))
        self.assertEqual(core.area_of('modules/demo/acts/process.py'), core.AREA_MODULES, 'область — модули')

    def test_outside_world_is_allowed_in_module_act_bodies(self):
        self.write('modules/demo/acts/process.py', ACT_BODY)
        self.assertNotIn('outside_world_outside_acts', self.rule_ids('modules/demo/acts/process.py'))

    def test_outside_world_is_still_forbidden_elsewhere_in_the_module(self):
        self.write('modules/demo/tools/process.py', ACT_BODY)
        self.assertIn('outside_world_outside_acts', self.rule_ids('modules/demo/tools/process.py'))

    def test_other_module_rules_still_apply_in_act_bodies(self):
        self.write('modules/demo/acts/threads.py', 'import threading\n\n\ndef body():\n    return threading\n')
        self.assertIn('bare_thread_primitives', self.rule_ids('modules/demo/acts/threads.py'))
