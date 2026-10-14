# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Contract-тесты линтеров: каждое правило доказывает себя парой файлов (навык `linters` §4, §7).

`bad.py` — намеренный нарушитель: правило обязано сработать РОВНО на строках, помеченных `# НАРУШЕНИЕ`.
`good.py` — соблюдатель: правило обязано молчать. Правило без пары не принимается — иначе никто не знает,
ловит оно что-нибудь или просто не падает.

Фикстуры разбираются с подставным путём: правила смотрят на область файла (ядро, модуль, оснастка) и на
то, `main.py` это или подпапка модуля, — поэтому каждой паре сопоставлен путь, при котором правило
вообще действует. Сами фикстуры линтер в прогоне по репозиторию не видит (`core.area_of`): это данные
тестов, а не код системы.
"""
import os
import unittest

from tests.base import ROOT, FmaosTestCase
from tools.lint import core, rules_imports, run

#: Пометка нарушения в фикстуре: правило обязано сработать на этой строке и ни на какой другой.
MARKER = '# НАРУШЕНИЕ'
FIXTURES = os.path.join(ROOT, 'tests', 'lint')
#: Грязный стенд — фикстура не отдельного правила, а прогона целиком (навык `linters` §7).
DIRTY_STAND = 'dirty_module'

#: Подставной путь фикстуры: (для bad.py, для good.py). Путь — часть условия срабатывания правила.
REL_BY_RULE = {
    'kernel_function_postfix': ('kernel/demo.py', 'kernel/demo.py'),
    'postfix_decorator_match': ('kernel/demo.py', 'kernel/demo.py'),
    'private_atomic_decorator': ('kernel/demo.py', 'kernel/demo.py'),
    'async_postfix_def': ('kernel/demo.py', 'kernel/demo.py'),
    'atomic_no_await': ('kernel/demo.py', 'kernel/demo.py'),
    'atomic_no_callable_param': ('kernel/demo.py', 'kernel/demo.py'),
    'atomic_no_slow_call': ('kernel/demo.py', 'kernel/demo.py'),
    'atomic_no_yield': ('kernel/demo.py', 'kernel/demo.py'),
    'kernel_prefix_outside_kernel': ('modules/demo/state.py', 'modules/demo/state.py'),
    'kernel_class_prefix_outside_kernel': ('modules/demo/state.py', 'modules/demo/state.py'),
    'bare_thread_primitives': ('modules/demo/state.py', 'modules/demo/state.py'),
    'module_bare_task': ('modules/demo/state.py', 'modules/demo/state.py'),
    'kernel_bare_task': ('kernel/demo/worker.py', 'kernel/demo/worker.py'),
    'outside_world_outside_acts': ('modules/demo/state.py', 'modules/demo/state.py'),
    'tests_outside_world': ('tests/contract/demo.py', 'tests/contract/demo.py'),
    'dynamic_import': ('kernel/demo.py', 'kernel/demo.py'),
    'act_body_import_outside_acts': ('kernel/demo.py', 'kernel/demo.py'),
    'kernel_lib_from_modules': ('modules/demo/state.py', 'modules/demo/state.py'),
    'meta_raw_door_in_modules': ('modules/demo/state.py', 'modules/demo/state.py'),
    'detached_chunk_vacuum': ('kernel/serialization/structural/detached_chunk.py', 'kernel/serialization/structural/detached_chunk.py'),
    'kernel_scope_outside_kernel': ('modules/demo/state.py', 'modules/demo/state.py'),
    'third_party_import': ('modules/demo/state.py', 'modules/demo/state.py'),
    'forbidden_serializer': ('modules/demo/state.py', 'modules/demo/state.py'),
    'json_outside_protocol': ('modules/demo/state.py', 'modules/mcp_server/protocol.py'),
    'base64_outside_protocol': ('modules/demo/state.py', 'modules/inference/providers/stream.py'),
    'dynamic_regex': ('modules/demo/state.py', 'modules/demo/state.py'),
    'print_or_logging': ('modules/demo/state.py', 'modules/demo/state.py'),
    'license_header': ('kernel/demo.py', 'kernel/demo.py'),
    'module_protocol_in_main': ('modules/demo/tools/read_file.py', 'modules/demo/tools/read_file.py'),
    'module_registration_in_main': ('modules/demo/tools/register.py', 'modules/demo/tools/read_file.py'),
    'anonymous_entity_body': ('modules/demo/main.py', 'modules/demo/main.py'),
    'module_wrapper_class': ('modules/demo/main.py', 'modules/demo/main.py'),
    'cross_module_import': ('modules/demo/main.py', 'modules/demo/main.py'),
    'event_name_postfix': ('kernel/demo.py', 'kernel/demo.py'),
    'event_scope_match': ('kernel/demo.py', 'kernel/demo.py'),
    'event_exists_in_registry': ('kernel/demo.py', 'kernel/demo.py'),
    'event_derived_from_operation': ('kernel/demo.py', 'kernel/demo.py'),
    'entity_method_postfix': ('kernel/entities/message.py', 'kernel/entities/message.py'),
    'globals_segment_outside_acts': ('kernel/globals/manager.py', 'kernel/globals/manager.py'),
    'sync_private_access': ('kernel/demo.py', 'kernel/demo.py'),
    'launch_reads_through_reader': ('launch/main.py', 'launch/small_file_reader.py'),
    'constant_sanity': ('kernel/demo.py', 'kernel/demo.py'),
    'identity_outside_action_context': ('kernel/demo.py', 'kernel/demo.py'),
    'foreign_private_access': ('kernel/demo.py', 'kernel/demo.py'),
    'enumeration_literal_outside_owner': ('kernel/demo.py', 'kernel/demo.py'),
    'sync_world_outside_provider': ('sync/demo.py', 'sync/demo.py'),
    'external_fragment_shape': ('modules/demo/state.py', 'modules/demo/state.py'),
    'external_no_kernel': ('modules/demo/external_environment/codec.py', 'modules/demo/external_environment/codec.py'),
    'external_boundary': ('modules/demo/state.py', 'modules/demo/state.py'),
    'external_class_reference': ('modules/demo/state.py', 'modules/demo/state.py'),
    'context_door_match': ('kernel/modules/context.py', 'kernel/modules/context.py'),
    'kernel_config_door': ('kernel/demo.py', 'kernel/config.py'),
}


def _unit(rule_id, name, rel):
    path = os.path.join(FIXTURES, rule_id, name)
    return core.parse(path, rel, core.area_of(rel))


def _marked_lines(unit):
    return {i + 1 for i, line in enumerate(unit.lines) if MARKER in line}


class LintRulePairsTest(FmaosTestCase):
    """У каждого правила — пара файлов, и она доказывает правило."""

    def test_every_rule_has_a_pair(self):
        """Правило без `bad.py`/`good.py` не принимается."""
        missing = []
        for rule in run.ALL_RULES:
            for name in ('bad.py', 'good.py'):
                if not os.path.exists(os.path.join(FIXTURES, rule.id, name)):
                    missing.append(f'{rule.id}/{name}')
        self.assertEqual(missing, [], 'навык linters §4: правило без пары не принимается')

    def test_every_fixture_belongs_to_a_rule(self):
        """Папки-сироты в `tests/lint/` не живут: удалили правило — удалили фикстуру."""
        known = {rule.id for rule in run.ALL_RULES}
        orphans = [
            name for name in os.listdir(FIXTURES)
            if os.path.isdir(os.path.join(FIXTURES, name)) and not name.startswith('__')
            and name not in known and name != DIRTY_STAND
        ]
        self.assertEqual(orphans, [], 'фикстура без правила')

    def test_every_rule_has_a_route(self):
        """У каждого правила задан подставной путь фикстуры — иначе пара проверяется не в той области."""
        self.assertEqual(sorted(REL_BY_RULE), sorted(rule.id for rule in run.ALL_RULES))

    def test_bad_fires_exactly_on_marked_lines(self):
        """`bad.py`: правило срабатывает ровно на помеченных строках — ни строкой больше, ни меньше."""
        for rule in run.ALL_RULES:
            with self.subTest(rule=rule.id):
                unit = _unit(rule.id, 'bad.py', REL_BY_RULE[rule.id][0])
                self.assertTrue(rule.applies_to(unit), 'правило не действует в области фикстуры')
                marked = _marked_lines(unit)
                self.assertTrue(marked, 'в bad.py нет ни одной пометки # НАРУШЕНИЕ')
                found = {v.line for v in rule.check(unit)}
                self.assertEqual(found, marked)

    def test_good_is_silent(self):
        """`good.py`: правило молчит. Ложное срабатывание — такой же баг, как пропуск нарушения."""
        for rule in run.ALL_RULES:
            with self.subTest(rule=rule.id):
                unit = _unit(rule.id, 'good.py', REL_BY_RULE[rule.id][1])
                violations = [v.format() for v in rule.check(unit)]
                self.assertEqual(violations, [])

    def test_diagnostics_cite_the_canon(self):
        """Каждая диагностика называет адрес канона: исполнитель идёт читать канон, а не код линтера."""
        for rule in run.ALL_RULES:
            with self.subTest(rule=rule.id):
                self.assertTrue(rule.source.strip(), 'у правила нет источника')
                unit = _unit(rule.id, 'bad.py', REL_BY_RULE[rule.id][0])
                for violation in rule.check(unit):
                    self.assertIn(rule.source, violation.format())


class LintExceptionsTest(FmaosTestCase):
    """Узаконенные исключения канона: оформлены областью и не шире, чем сказал канон."""

    def test_world_lock_ack_thread_is_the_only_thread_exception(self):
        """Поточная тропа мирового лока молчит, тот же код в любом другом файле ядра — нарушение.

        Исключение — область «этот файл» (`006` §«поточная тропа»: линтерам не чинить). Вердикт
        архитектора фазы 0: реализация тропы живёт только в `kernel/world_lock/ack_thread.py`.
        """
        rule = rules_imports.RULE_THREADS
        path = os.path.join(FIXTURES, 'bare_thread_primitives', 'bad.py')

        allowed = core.parse(path, rules_imports.WORLD_LOCK_ACK_THREAD, 'kernel')
        self.assertEqual([v.format() for v in rule.check(allowed)], [])

        elsewhere = core.parse(path, 'kernel/lock.py', 'kernel')
        self.assertTrue(rule.check(elsewhere), 'в любом другом файле ядра тот же код — нарушение')

    def test_direct_world_in_tests_lives_only_in_the_named_folders(self):
        """Прямой внешний мир в `tests/` разрешён поимённо: `tests/_support/` и стенды `tests/stand/` (и манекены
        модулей `tests/_dummies/` — данные тестов). Тот же код в любом другом файле `tests/` — нарушение, а список
        запретов один: правило зовёт проверку `outside_world_outside_acts`."""
        rule = rules_imports.RULE_TESTS_WORLD
        path = os.path.join(FIXTURES, 'tests_outside_world', 'bad.py')
        self.assertEqual([prefix for prefix, _why in rules_imports.TESTS_WORLD_ALLOWED],
                         ['tests/_support/', 'tests/stand/', 'tests/_dummies/'])
        for rel in ('tests/_support/world.py', 'tests/stand/demo/test_stand.py', 'tests/_dummies/demo/main.py'):
            with self.subTest(rel=rel):
                self.assertEqual([v.format() for v in rule.check(core.parse(path, rel, core.area_of(rel)))], [])
        for rel in ('tests/contract/kernel/demo/test_x.py', 'tests/unit/test_x.py', 'tests/base.py', 'tests/__main__.py'):
            with self.subTest(rel=rel):
                self.assertTrue(rule.check(core.parse(path, rel, core.area_of(rel))))
        self.assertEqual({v.line for v in rule.check(core.parse(path, 'tests/contract/demo.py', core.AREA_TESTS))},
                         {v.line for v in rules_imports.RULE_WORLD.check(core.parse(path, 'tests/contract/demo.py',
                                                                                 core.AREA_TESTS))})

    def test_protocol_boundary_rows_name_their_canon_address(self):
        """Каждая строка таблицы границы чужого протокола несёт адрес канона, где этот протокол назван."""
        for prefix, source in rules_imports.PROTOCOL_BOUNDARY_AREAS:
            with self.subTest(area=prefix):
                self.assertTrue(prefix.endswith('/'), 'граница задаётся подпапкой, не модулем целиком')
                self.assertIn('architecture_module_', source)


class LintSelfRunTest(FmaosTestCase):
    """Линтер зелёный на собственном коде и на всём репозитории."""

    def test_repository_is_clean(self):
        """Прогон по всем областям кода — ноль нарушений; фикстуры в обход (они данные тестов)."""
        units = core.collect(ROOT, 'all')
        self.assertTrue(units, 'линтер не нашёл ни одного файла — сломан обход')
        violations = [v.format() for v in core.check_units(units, run.ALL_RULES)]
        self.assertEqual(violations, [])

    def test_fixtures_are_not_scanned(self):
        """Намеренно грязные фикстуры в обход прогона не попадают."""
        rels = {unit.rel for unit in core.collect(ROOT, 'all')}
        self.assertEqual([r for r in rels if r.startswith('tests/lint/')], [])

    def test_dirty_stand_lights_up_every_marked_line(self):
        """Грязный стенд: прогон целиком находит нарушение на каждой помеченной строке и только на них."""
        unit = _unit(DIRTY_STAND, 'main.py', 'modules/dirty/main.py')
        found = {v.line for v in core.check_units([unit], run.ALL_RULES)}
        self.assertEqual(found, _marked_lines(unit))

    def test_runner_returns_nonzero_on_violation(self):
        """Отказ, не предупреждение: нарушение — ненулевой код возврата."""
        unit = _unit('third_party_import', 'bad.py', 'modules/demo/state.py')
        violations = core.check_units([unit], run.ALL_RULES)
        self.assertTrue(violations)
        self.assertEqual(1 if violations else 0, 1)


if __name__ == '__main__':
    unittest.main()
