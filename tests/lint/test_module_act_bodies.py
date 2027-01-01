# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тела актов модулей выходят во внешний мир (ТЗ `TZ_tools_lint_module_act_bodies`; концепт 041 правило 1; навык `acts`
§8 п.1): под `modules/<модуль>/acts/` правило `outside_world_outside_acts` молчит, остальные правила модуля
действуют; в остальном коде модуля мир по-прежнему запрещён. Проверяется на временном дереве репозитория."""
import os
import tempfile

from tests.base import FmaosTestCase
from tools.lint import core, run

HEADER = '# SPDX-License-Identifier: Apache-2.0\n# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)\n'
WORLD = 'import socket\n\n\ndef body(path):\n    with open(path, "rb") as f:\n        return socket, f.read()\n'
SEGMENT = 'from sync.shared_memory import SharedSegment\n\n\ndef body(name):\n    return SharedSegment, name\n'
STORE = 'import importlib\n\n\ndef body():\n    return importlib.import_module("kernel.acts.builtin.global.store")\n'
OTHERS = 'import importlib\nimport json\nimport threading\n\n\ndef body(text):\n    return importlib, threading, json.loads(text)\n'


class ModuleActBodiesLintTest(FmaosTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = folder.name

    def _rules(self, rel, body):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(HEADER + body)
        unit = core.parse(path, rel, core.area_of(rel))
        return sorted({v.rule.id for v in core.check_units([unit], run.ALL_RULES)})

    def test_act_bodies_of_a_module_reach_the_world(self):
        for rel in ('modules/demo/acts/net.py', 'modules/demo/acts/transport/http.py'):
            self.assertNotIn('outside_world_outside_acts', self._rules(rel, WORLD), rel)

    def test_the_rest_of_the_module_does_not(self):
        for rel in ('modules/demo/tools/net.py', 'modules/demo/main.py', 'modules/demo/lib/demolib/net.py',
                    'modules/demo/handlers/acts.py'):
            self.assertIn('outside_world_outside_acts', self._rules(rel, WORLD), rel)

    def test_other_module_rules_still_hold_in_act_bodies(self):
        rules = self._rules('modules/demo/acts/other.py', OTHERS)
        for rule in ('dynamic_import', 'json_outside_protocol', 'bare_thread_primitives'):
            self.assertIn(rule, rules)

    def test_gui_input_protocol_only_inside_wire_decoder(self):
        rules = self._rules('modules/gui/acts/input_protocol/__init__.py', OTHERS)
        self.assertNotIn('json_outside_protocol', rules)
        self.assertIn('bare_thread_primitives', rules)
        self.assertIn('dynamic_import', rules)
        for path in ('acts/input_probe.py', 'acts/input_protocol_extra/parse.py', 'server/input.py'):
            self.assertIn('json_outside_protocol', self._rules('modules/gui/' + path, OTHERS))

    def test_shared_memory_is_legal_only_in_act_bodies(self):
        self.assertNotIn('globals_segment_outside_acts', self._rules('modules/demo/acts/host.py', SEGMENT))
        for rel in ('modules/demo/vdisks.py', 'modules/demo/tools/host.py'):
            self.assertIn('globals_segment_outside_acts', self._rules(rel, SEGMENT), rel)

    def test_kernel_globals_store_stays_closed_to_act_bodies(self):
        self.assertIn('globals_segment_outside_acts', self._rules('modules/demo/acts/store.py', STORE))
