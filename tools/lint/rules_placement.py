# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Линтер размещения кода (навык `linters` §5.3).

Где лежит код — это не вкус, а контракт: ядро находит восемь функций модуля по имени в `main.py`;
тело сущности обязано быть именованной функцией уровня модуля, потому что лямбда не имеет имени для
трассы и оповещений и не тестируется отдельно; ядро не зависит от модулей, а модуль не знает о соседях
иначе как через публичные функции по обязательной процедуре.
"""
import ast

from tools.lint.core import (
    AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_MODULE_LIBS, AREA_MODULES, AREA_SYNC, MODULE_AREAS,
    Rule, Violation, dotted, module_functions,
)

#: Восемь функций протокола модуля: ядро зовёт их по имени напрямую (`modules` §4).
PROTOCOL_NAMES = frozenset((
    'init', 'unload', 'get_i_state', 'get_p_state', 'restore_state',
    'get_tool_i_state', 'get_tool_p_state', 'restore_tool_state',
))
#: Префикс функций регистрации ядра: `ctx.kernel_register_tool_atomic`, `…_act_atomic`, …
REGISTER_PREFIX = 'kernel_register_'

SRC_MODULES_3 = 'навык modules §3 (раскладка: main.py — только протокол и регистрации)'
SRC_MODULES_4 = 'навык modules §4 (восемь функций протокола)'
SRC_041_CLOSURE = 'architecture_041_external_acts §2 (тело акта: __closure__ пуст, co_freevars пуст)'
SRC_060 = 'architecture_060_modules / discipline_plate п.3 (ядро не зависит от модулей; модуль — через ctx)'
SRC_MODULES_1 = 'навык modules п.1 (модуль — питоновский модуль, классов-обёрток нет)'
SRC_CONFIG = 'ТЗ 1.15е-0 §3 / architecture_040_kernel §5.4 (настройки ядра извне: одна ручка kernel_config_async)'

#: Ручки изменения настроек ядра: префикс имени и файлы, где им место (подсистема, контекст модуля, его протокол).
CONFIG_PREFIX = 'kernel_config_'
CONFIG_FILES = ('kernel/config.py', 'kernel/modules/context.py', 'kernel/modules/protocol.py')
#: Единственная не-`_async` ручка семейства: чтение ожидающего перезапуска — под замком, без записи.
CONFIG_ATOMIC_EXCEPTIONS = frozenset(('kernel_config_pending_atomic',))


def _register_calls(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            full = dotted(node.func) or ''
            if full.split('.')[-1].startswith(REGISTER_PREFIX):
                yield node, full


def _check_config_doors(unit):
    """`kernel_config_*` объявляется только в файлах семейства и только классом `_async` (запись файла — акт);
    исключение по имени — `kernel_config_pending_atomic`."""
    out = []
    for node in ast.walk(unit.tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not node.name.startswith(CONFIG_PREFIX):
            continue
        if unit.rel not in CONFIG_FILES:
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_CONFIG_DOORS,
                                 f'{node.name}: ручки настроек ядра живут в {", ".join(CONFIG_FILES)}'))
        if not node.name.endswith('_async') and node.name not in CONFIG_ATOMIC_EXCEPTIONS:
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_CONFIG_DOORS,
                                 f'{node.name}: изменение настроек пишет файл актом — класс только _async'))
    return out


def _check_protocol_in_main(unit):
    if unit.is_module_main or unit.module_name is None:
        return []
    out = []
    for func in module_functions(unit):
        if func.name in PROTOCOL_NAMES:
            out.append(Violation(unit.rel, func.lineno, func.col_offset, RULE_PROTOCOL_IN_MAIN, func.name))
    return out


def _check_registration_in_main(unit):
    if unit.is_module_main or unit.module_name is None:
        return []
    out = []
    for node, full in _register_calls(unit.tree):
        out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_REGISTER_IN_MAIN, full))
    return out


def _check_anonymous_body(unit):
    out = []
    for node, full in _register_calls(unit.tree):
        arguments = list(node.args) + [kw.value for kw in node.keywords]
        for argument in arguments:
            if isinstance(argument, ast.Lambda):
                out.append(Violation(unit.rel, argument.lineno, argument.col_offset, RULE_ANON_BODY,
                                     f'{full}: лямбда вместо именованного тела'))
    return out


def _check_no_module_class(unit):
    out = []
    for node in ast.walk(unit.tree):
        if isinstance(node, ast.ClassDef) and node.name.endswith('Module'):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_MODULE_CLASS, node.name))
    return out


def _check_cross_module_import(unit):
    out = []
    own = unit.module_name
    for node in ast.walk(unit.tree):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and not node.level:
            names = [node.module or '']
        for name in names:
            parts = name.split('.')
            if parts[0] != AREA_MODULES or len(parts) < 2:
                continue
            if unit.area in MODULE_AREAS and parts[1] == own:
                continue
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_CROSS_IMPORT, name))
    return out


RULE_PROTOCOL_IN_MAIN = Rule(
    'module_protocol_in_main', SRC_MODULES_4, (AREA_MODULES,),
    'функция протокола вне main.py: ядро ищет восемь функций по имени именно там',
    _check_protocol_in_main)
RULE_REGISTER_IN_MAIN = Rule(
    'module_registration_in_main', SRC_MODULES_3, (AREA_MODULES,),
    'регистрация вне main.py: init должен читаться как оглавление модуля, а снятие в unload — быть '
    'зеркальным; подпапки держат тела и дескрипторы, сбор их списком — импорт, а шаги init (по шагу на '
    'вид сущности) живут в том же main.py',
    _check_registration_in_main)
RULE_ANON_BODY = Rule(
    'anonymous_entity_body', SRC_041_CLOSURE, (AREA_MODULES, AREA_KERNEL),
    'лямбда как тело регистрируемой сущности: у неё нет имени для трассы и оповещений, она не тестируется '
    'отдельно, а тело акта с замыканием ещё и отвергается гейтом регистрации',
    _check_anonymous_body)
RULE_MODULE_CLASS = Rule(
    'module_wrapper_class', SRC_MODULES_1, (AREA_MODULES,),
    'класс-обёртка модуля: модуль — питоновский модуль буквально, наследовать и оборачивать нечего',
    _check_no_module_class)
RULE_CROSS_IMPORT = Rule(
    'cross_module_import', SRC_060, (AREA_MODULES, AREA_MODULE_LIBS, AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_SYNC),
    'прямой импорт чужого модуля: ядро не зависит от модулей никогда, а модуль ходит к соседу только '
    'публичной функцией по обязательной процедуре (загружен? есть? сигнатура?)',
    _check_cross_module_import)
RULE_CONFIG_DOORS = Rule(
    'kernel_config_door', SRC_CONFIG, (AREA_KERNEL,),
    'ручка настроек ядра не на месте или не того класса: семейство kernel_config_* объявляется в подсистеме '
    'KernelConfig, на контексте модуля и в его протоколе, классом _async (исключение — kernel_config_pending_atomic)',
    _check_config_doors)

RULES = [
    RULE_PROTOCOL_IN_MAIN, RULE_REGISTER_IN_MAIN, RULE_ANON_BODY, RULE_MODULE_CLASS, RULE_CROSS_IMPORT,
    RULE_CONFIG_DOORS,
]
