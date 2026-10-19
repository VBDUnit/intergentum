# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Либы модулей — своя область линтера (ТЗ `TZ_kernel_lint_module_libs`).

Либа `modules/<модуль>/lib/<либа>/` — наш код, но не код модуля: самостоятельная библиотека, которая ничего не знает
о системе. Правила об устройстве модуля и о сущностях системы на ней молчат (иначе её собственные поля `_items` и
классы `…Module` ложно срабатывают), доктрина всей системы (внешний мир, потоки, сторонние пакеты, ядро) действует.
Область — всё под `lib/` (вердикт архитектора: `lib/**` целиком). Проверяется на временном дереве репозитория.
"""
import os
import tempfile

from tests.base import FmaosTestCase
from tools.lint import core, rules_libs, run

HEADER = '# SPDX-License-Identifier: Apache-2.0\n# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)\n'
#: Код, на который правила об устройстве модуля срабатывают, а на либе срабатывать не должны.
MODULE_SHAPED = ('class MathModule:\n    pass\n\n\nclass Holder:\n    def __init__(self):\n        self._items = {}\n\n\n'
                 'def peek(holder):\n    return holder._items\n')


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


class ModuleLibsAreaTest(FmaosTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tree = _Tree(folder.name)

    def violations(self, rel, rules=None):
        unit = self.tree.unit(rel)
        return sorted({(v.rule.id, v.line) for v in core.check_units([unit], rules or run.ALL_RULES)})

    def rule_ids(self, rel):
        return sorted({rule_id for rule_id, _line in self.violations(rel)})

    def test_lib_package_is_its_own_system_area(self):
        """Всё под `lib/` модуля — область либ; файл модуля вне `lib/` — область модулей."""
        self.assertEqual(core.area_of('modules/demo/lib/demolib/core.py'), core.AREA_MODULE_LIBS)
        self.assertEqual(core.area_of('modules/demo/lib/demolib/deep/inner.py'), core.AREA_MODULE_LIBS)
        self.assertEqual(core.area_of('modules/demo/lib/helpers.py'), core.AREA_MODULE_LIBS)
        self.assertEqual(core.area_of('modules/demo/lib/__init__.py'), core.AREA_MODULE_LIBS)
        self.assertEqual(core.area_of('modules/demo/state.py'), core.AREA_MODULES)
        self.assertEqual(core.area_of('modules/demo/tools/lib/x/y.py'), core.AREA_MODULES, 'lib — только прямо в модуле')
        self.assertEqual(core.area_of('kernel/lib/names.py'), core.AREA_KERNEL)
        self.assertIn(core.AREA_MODULE_LIBS, core.SYSTEM_AREAS)
        self.tree.write('modules/demo/lib/demolib/core.py', 'X = 1\n')
        self.tree.write('modules/demo/lib/helpers.py', 'X = 1\n')
        self.assertEqual(self.tree.unit('modules/demo/lib/demolib/core.py').lib_name, 'demolib')
        self.assertIsNone(self.tree.unit('modules/demo/lib/helpers.py').lib_name, 'файл прямо в lib/ — без пакета')

    def test_module_shape_rules_are_silent_on_a_lib_and_loud_on_the_module(self):
        """`class …Module` и поле `_items` — норма под `lib/`; тот же файл в модуле — нарушения, как раньше."""
        self.tree.write('modules/demo/lib/demolib/values.py', MODULE_SHAPED)
        self.tree.write('modules/demo/lib/values.py', MODULE_SHAPED)
        self.tree.write('modules/demo/values.py', MODULE_SHAPED)
        for rel in ('modules/demo/lib/demolib/values.py', 'modules/demo/lib/values.py'):
            with self.subTest(rel=rel):
                self.assertEqual(self.violations(rel), [])
        self.assertEqual(self.rule_ids('modules/demo/values.py'), ['module_wrapper_class', 'sync_private_access'])

    def test_system_doctrine_still_applies_to_a_lib(self):
        """Внешний мир, голые потоки, сторонний пакет, ядро, печать — ловятся и в либе."""
        self.tree.write('modules/demo/lib/demolib/host.py',
                        'import threading\nimport os\nimport requests\nimport kernel\nimport json\n\n\n'
                        'def run():\n    print(os.environ)\n    return threading, requests, kernel, json\n')
        ids = self.rule_ids('modules/demo/lib/demolib/host.py')
        for expected in ('bare_thread_primitives', 'outside_world_outside_acts', 'third_party_import',
                         'lib_self_contained', 'print_or_logging'):
            self.assertIn(expected, ids)
        self.assertNotIn('json_outside_protocol', ids, 'внешние форматы — дело либы (ТЗ §2, вопрос форматов)')
        self.assertNotIn('kernel_lib_from_modules', ids, 'голый import kernel — не либа ядра')

    def test_rule_split_between_module_and_lib_areas(self):
        """Каждое правило модулей решено явно: действует на либы или нет (таблицы ТЗ §2)."""
        on_libs = {rule.id for rule in run.ALL_RULES if core.AREA_MODULE_LIBS in rule.scope}
        self.assertEqual(on_libs, set(rules_libs.APPLIES_TO_LIBS))
        for rule in run.ALL_RULES:
            if core.AREA_MODULES in rule.scope:
                with self.subTest(rule=rule.id):
                    self.assertIn(rule.id, rules_libs.APPLIES_TO_LIBS + rules_libs.MODULE_ONLY,
                                  'правило модулей без решения об области либ')
        for rule_id in rules_libs.MODULE_ONLY:
            self.assertNotIn(rule_id, on_libs)

    def test_self_contained_lib_knows_nothing_about_the_system(self):
        """Импорт ядра, слоя примитивов, модулей и самой себя по абсолютному имени — нарушение; относительный — нет."""
        self.tree.write('modules/demo/lib/demolib/core.py',
                        'import kernel\nimport sync\nimport modules.demo.lib.demolib\nimport demolib\n'
                        'from . import a\nfrom .b import c\nimport math\n')
        found = [line for rule_id, line in self.violations('modules/demo/lib/demolib/core.py', rules_libs.RULES)]
        self.assertEqual(found, [3, 4, 5, 6])
        own_absolute = [v for v in self.violations('modules/demo/lib/demolib/core.py') if v[1] == 6]
        self.assertEqual(own_absolute, [('lib_self_contained', 6)],
                         'своё имя по абсолютному пути — одна диагностика, не «сторонний пакет» вдобавок')

    def test_external_environment_inside_a_lib_stays_external(self):
        """Пометка файла и папка внешней среды внутри либы — область внешней среды, как в модуле."""
        self.tree.write('modules/demo/lib/demolib/codec.py', '# external-environment\nimport subprocess\n')
        self.tree.write('modules/demo/lib/demolib/external_environment/engine.py', 'import subprocess\n')
        self.assertEqual(self.tree.unit('modules/demo/lib/demolib/codec.py').area, core.AREA_EXTERNAL)
        self.assertEqual(self.tree.unit('modules/demo/lib/demolib/external_environment/engine.py').area,
                         core.AREA_EXTERNAL)
        self.assertEqual(self.violations('modules/demo/lib/demolib/codec.py'), [])

    def test_fragment_inside_a_lib_file_silences_system_rules(self):
        """Участок внешней среды в файле либы работает так же, как в файле модуля."""
        self.tree.write('modules/demo/lib/demolib/mixed.py',
                        'import math\n# begin-external-environment-fragment\ndef run():\n    import subprocess\n'
                        '    return subprocess\n# end-external-environment-fragment\nimport threading\n')
        self.assertEqual(self.violations('modules/demo/lib/demolib/mixed.py'), [('bare_thread_primitives', 9)])

    def test_lib_shaped_code_from_the_measurement_is_clean(self):
        """Срез замера ТЗ §1 на TyphonLight: собственное множество с полем `_items`, классы `MathModule`/`ReModule`/
        `Module` узла разбора — под областью либ ноль нарушений (сами либы в репозиторий ещё не положены)."""
        self.tree.write('modules/typhon_light/lib/typhon_light/values/DANGER_set.py',
                        'class DangerSet:\n    def __init__(self):\n        self._items = set()\n\n'
                        '    def union(self, other):\n        return self._items | other._items\n')
        self.tree.write('modules/typhon_light/lib/typhon_light/spaces.py',
                        'import math\n\n\nclass MathModule:\n    pi = math.pi\n\n\nclass ReModule:\n    pass\n\n\n'
                        'class Module:\n    def __init__(self, body):\n        self.body = body\n')
        for rel in ('modules/typhon_light/lib/typhon_light/values/DANGER_set.py',
                    'modules/typhon_light/lib/typhon_light/spaces.py'):
            with self.subTest(rel=rel):
                self.assertEqual(self.violations(rel), [])
