# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Линтер либ модулей — области `modules/<модуль>/lib/<либа>/` (ТЗ `TZ_kernel_lint_module_libs`; решение архитектора
19.10).

Либа — наш код, но не код модуля: самостоятельная библиотека со своим репозиторием, в модуль кладётся копия. Она
ничего не знает о системе — ни о ядре, ни о слое примитивов, ни о модулях; с хозяином говорит через дверь хоста,
которую пишет модуль. Отсюда два следствия для линтера: правила об устройстве модуля и о сущностях системы на либе
не действуют (их решение — таблицы `APPLIES_TO_LIBS` / `MODULE_ONLY`, contract-тест держит полноту), а правило
самодостаточности — действует только на неё.
"""
import ast

from tools.lint.core import AREA_MODULE_LIBS, Rule, Violation, import_nodes

SRC_LIBS = 'ТЗ TZ_kernel_lint_module_libs §2 п.3 (либа не знает ни ядра, ни слоя примитивов, ни модулей; свой пакет — относительным импортом)'

#: Пакеты системы, которых либа не знает. `tools`/`tests`/`launch` сюда не входят: их импорт из либы ловит
#: направление слоёв здравого смысла и ревью, а не доктрина либы.
SYSTEM_PACKAGES = ('kernel', 'sync', 'modules')

#: Правила, действующие в области модулей, — с явным решением, действуют ли они на либы (ТЗ §2 п.2). Полноту
#: решения держит contract-тест: правило модулей без строки в одной из двух таблиц не принимается.
#: Действуют — доктрина всей системы: хостовая часть либы исполняется в процессе системы.
APPLIES_TO_LIBS = (
    'outside_world_outside_acts', 'bare_thread_primitives', 'no_asyncio_wait_for', 'constant_sanity',
    'third_party_import', 'dynamic_import',
    'kernel_lib_from_modules', 'cross_module_import', 'kernel_prefix_outside_kernel',
    'kernel_class_prefix_outside_kernel', 'kernel_scope_outside_kernel',
    'forbidden_serializer', 'dynamic_regex', 'print_or_logging', 'license_header',
    'external_fragment_shape', 'external_no_kernel', 'external_boundary', 'external_class_reference',
    'lib_self_contained',
)
#: Не действуют — про устройство модуля и сущности системы, которых у либы нет; чужие форматы (`json`, `base64`) —
#: ремесло либы (вердикт архитектора 19.10: запрет плашки п.5 на вшивание ресурсов в либы не распространяется).
MODULE_ONLY = (
    'module_wrapper_class', 'module_protocol_in_main', 'module_registration_in_main',
    'module_bare_task', 'module_deadline_by_hand', 'module_work_clock_act',
    'sync_private_access',
    'act_body_import_outside_acts', 'anonymous_entity_body',
    'event_name_postfix', 'event_scope_match', 'event_exists_in_registry', 'event_derived_from_operation',
    'meta_raw_door_in_modules', 'globals_segment_outside_acts', 'identity_outside_action_context',
    'json_outside_protocol', 'base64_outside_protocol',
    'remote_control_shape', 'public_call_argument', 'remote_control_kept',
    'pause_aware_listed', 'pause_aware_list_current',
)


def _check_lib_self_contained(unit):
    out = []
    own = unit.lib_name
    for node, names in import_nodes(unit.tree):
        for name in names:
            root = name.split('.')[0]
            if root in SYSTEM_PACKAGES:
                out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_LIB_SELF_CONTAINED,
                                     f'{name}: либа системы не знает'))
                break
            if root == own:
                out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_LIB_SELF_CONTAINED,
                                     f'{name}: внутри системы пакет либы называется modules.<модуль>.lib.{own} — '
                                     f'абсолютный импорт самой себя упадёт; свой пакет — относительным импортом'))
                break
    return out


RULE_LIB_SELF_CONTAINED = Rule(
    'lib_self_contained', SRC_LIBS, (AREA_MODULE_LIBS,),
    'либа модуля импортирует систему (kernel, sync, modules) или саму себя по абсолютному имени: либа самодостаточна, '
    'о системе не знает, свой пакет берёт относительным импортом',
    _check_lib_self_contained)

RULES = [RULE_LIB_SELF_CONTAINED]
