#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Прогон всех линтеров системы: `python tools/lint/run.py [--scope kernel|modules|sync|tools|tests|all]`.

Отказ, не предупреждение: любое нарушение канона — ненулевой код возврата. «Warning» у линтера канона
не бывает, потому что предупреждение, которое можно проигнорировать, будет проигнорировано. Единственное исключение —
правила-подсказки (`core.LEVEL_HINT`, вердикт архитектора В6 к ТЗ 2.6): место подозрительное, а однозначной формы
запрета нет; подсказка печатается отдельной строкой «подсказка», код возврата её не считает.

Линтер ничего не чинит: он показывает нарушение и адрес канона, по которому исполнитель идёт читать.
Автоисправление канона машиной без вердикта — это правка канона машиной без вердикта.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools.lint import (optional_tool_rights, core, rules_assertions, rules_clock, rules_context, rules_events, rules_external, rules_gui_css, rules_imports,
                        rules_layers, rules_libs, rules_pause_aware, rules_placement, rules_postfix, rules_remote,
                        rules_reuse, rules_roles_skills, rules_python_packages)

#: Все правила всех линтеров; порядок применения — по `id` (core.check_units).
ALL_RULES = (rules_postfix.RULES + rules_imports.RULES + rules_placement.RULES + rules_events.RULES + rules_reuse.RULES
             + rules_external.RULES + rules_context.RULES + rules_layers.RULES + rules_clock.RULES + rules_libs.RULES
             + rules_remote.RULES + rules_pause_aware.RULES + rules_roles_skills.RULES + rules_assertions.RULES)
#: Правила по репозиторию целиком: `(правило, проверка(корень, разобранные файлы))` — зовутся один раз за прогон, когда
#: в прогоне есть код модулей (сверка перечня документа двойного назначения с кодом, арх 000).
REPO_RULES = tuple(rules_pause_aware.REPO_RULES + rules_roles_skills.REPO_RULES + rules_assertions.REPO_RULES
                   + rules_reuse.REPO_RULES + rules_python_packages.REPO_RULES + rules_gui_css.REPO_RULES) + (
    (optional_tool_rights.RULE, optional_tool_rights.check_repository),)

USAGE = 'использование: python tools/lint/run.py [--scope kernel|modules|sync|tools|tests|all] [--allow-unsafe-modules]'


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    scope = 'all'
    if '-h' in argv or '--help' in argv:
        print(USAGE)
        return 0
    if '--scope' in argv:
        index = argv.index('--scope')
        if index + 1 >= len(argv):
            print(USAGE)
            return 2
        scope = argv[index + 1]
        del argv[index:index + 2]
    allow_unsafe = core.read_unsafe_setting(ROOT)
    if '--allow-unsafe-modules' in argv:
        allow_unsafe = True
        argv.remove('--allow-unsafe-modules')
    core.allow_unsafe_modules(allow_unsafe)
    if argv:
        print('неизвестные аргументы:', ' '.join(argv))
        print(USAGE)
        return 2

    units = core.collect(ROOT, scope)
    found = core.check_units(units, ALL_RULES)
    if scope in ('all', 'modules'):
        for _rule, check in REPO_RULES:
            found.extend(check(ROOT, units))
    violations = [v for v in found if v.rule.level != core.LEVEL_HINT]
    hints = [v for v in found if v.rule.level == core.LEVEL_HINT]
    for violation in violations:
        print(violation.format())
    for hint in hints:
        print(hint.format())
    print(f'файлов проверено: {len(units)}; нарушений: {len(violations)}; подсказок: {len(hints)}')
    return 1 if violations else 0


if __name__ == '__main__':
    sys.exit(main())
