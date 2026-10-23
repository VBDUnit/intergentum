# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Линтер постфиксов и декораторов (навык `linters` §5.1).

Имя функции ядра — обещание: класс функции написан в имени и принуждается тремя рубежами — этим
линтером по тексту, декоратором при исполнении, сторожами ядра по флагам. Функций ядра без классового
постфикса не существует, и правило распространяется на все будущие функции без амнистий.
"""
import ast

from tools.lint.core import (
    AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_MODULE_LIBS, AREA_MODULES, AREA_SYNC,
    Rule, Violation, call_name, decorator_names, dotted, module_functions, own_nodes, param_names, postfix_of,
)

KERNEL_AREAS = (AREA_KERNEL, AREA_KERNEL_ACT_BODIES)
#: Постфикс → декоратор, которым такая функция обязана быть обёрнута (`040` §2: лок берёт декоратор, не руки).
DECORATOR_BY_POSTFIX = {'_atomic': 'atomic_operation', '_long_atomic': 'long_atomic_operation'}
#: Чистая утилита ядра — `_atomic` без замка (ТЗ `TZ_kernel_tool_call_text`, решение архитектора 20.10): постфикс
#: обещает «можно звать отовсюду, микросекунды», декоратор `pure_operation` — что тело только от своих аргументов.
PURE_DECORATOR = 'pure_operation'
SRC_PURE = 'TZ_kernel_tool_call_text (решение архитектора 20.10: чистая утилита ядра — _atomic без замка)'
#: Постфиксы функций, которые держат лок ядра: их тела — микросекунды без ожиданий.
LOCKED_POSTFIXES = ('_atomic', '_long_atomic')
#: Постфиксы «долгого»: вызвать такое из-под лока — заморозить мир.
SLOW_POSTFIXES = ('_async', '_non_atomic', '_long_atomic')

SRC_000 = 'architecture_000_overview §«постфиксная реформа»'
SRC_000_NAMES = 'architecture_000_overview §«конвенции имён» (п.1, FIX v10.3)'
SRC_040 = 'architecture_040_kernel §2 (декоратор atomic_operation; З-10)'
SRC_000_TODO = 'architecture_000_overview TODO «линтер вызовов по контекстам»'
SRC_ENTITIES = 'architecture_000_overview §«Контракт модуль ↔ ядро» (живые объекты; вердикт 1.7: методы сущностей носят класс операции)'
#: Файлы живых сущностей ядра, чьи публичные методы — операции и носят постфикс класса (вердикт 1.7).
#: `Meta` — структура данных как коллекции слоя 006, без постфиксов (вердикт 1.7, вариант «а»). Лента наружу — вид
#: `FeedView` (ТЗ `TZ_kernel_cas` §2, решение архитектора 23.10); хранилище `Feed` приватно и не проверяется.
ENTITY_FILES = ('kernel/entities/chunks.py', 'kernel/entities/message.py', 'kernel/entities/activity.py',
                'kernel/entities/feed.py')
#: Приватные классы в файлах сущностей: внутренние хранилища ядра, у модулей их нет.
PRIVATE_ENTITY_CLASSES = frozenset(('Feed',))
SRC_CAS = ('TZ_kernel_cas §3 (решение архитектора 23.10: семейство cas_ — двери kernel_cas_* и методы cas_*, '
           'первым аргументом ожидаемое поколение меняемого объекта)')
#: Имя первого параметра CAS-операции: поколение того объекта, который она меняет.
CAS_EXPECTED = 'expected_generation'


def _kernel_funcs(unit):
    return [f for f in module_functions(unit) if f.name.startswith('kernel_')]


def _check_postfix_present(unit):
    out = []
    for func in _kernel_funcs(unit):
        if postfix_of(func.name) is None:
            out.append(Violation(unit.rel, func.lineno, func.col_offset, RULE_POSTFIX_PRESENT, func.name))
    return out


#: Двери контекста модуля (`kernel/modules/doors.py`) — своё семейство декораторов: класс двери там проверяет
#: правило `context_door_match`, а не это.
CONTEXT_DOOR_DECORATORS = frozenset(('atomic_door', 'long_atomic_door', 'non_atomic_door', 'async_door'))


def _decorated_functions(unit):
    """Функции уровня модуля и методы классов, у которых постфикс и декоратор обязаны сойтись. Методы описаний
    протокола (`Protocol`) — подписи без тел и без замка, методы с дверью контекста — вотчина `context_door_match`."""
    yield from module_functions(unit)
    for cls in ast.walk(unit.tree):
        if not isinstance(cls, ast.ClassDef) or any(dotted(base) == 'Protocol' or getattr(base, 'id', None) == 'Protocol'
                                                      for base in cls.bases):
            continue
        for member in cls.body:
            if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                    and not CONTEXT_DOOR_DECORATORS & set(decorator_names(member)):
                yield member


def _check_decorator_matches(unit):
    out = []
    for func in _decorated_functions(unit):
        postfix = postfix_of(func.name)
        decorators = decorator_names(func)
        wanted = DECORATOR_BY_POSTFIX.get(postfix)
        # Приватные функции без декоратора — правило `private_atomic_decorator`; здесь двери `kernel_*`.
        if wanted == 'atomic_operation' and PURE_DECORATOR in decorators:
            continue
        if wanted and func.name.startswith('kernel_') and wanted not in decorators:
            out.append(Violation(unit.rel, func.lineno, func.col_offset, RULE_DECORATOR_MATCH,
                                 f'{func.name}: нет @{wanted}'))
            continue
        for name, need_postfix in (('atomic_operation', '_atomic'), ('long_atomic_operation', '_long_atomic'),
                                   (PURE_DECORATOR, '_atomic')):
            if name in decorators and postfix != need_postfix:
                out.append(Violation(unit.rel, func.lineno, func.col_offset, RULE_DECORATOR_MATCH,
                                     f'{func.name}: @{name} без постфикса {need_postfix}'))
    return out


def _check_private_atomic_decorator(unit):
    """Приватная функция или метод с постфиксом `_atomic` / `_long_atomic` — только с декоратором своего класса
    (ТЗ 1.15ж, пакет 4.15: старые-21): постфикс — обещание замка, а замок берёт декоратор; приватность обещания не
    отменяет. Публичные `kernel_*` уровня модуля — правило `postfix_decorator_match`; здесь — всё приватное, и
    методы классов в том числе."""
    out = []
    for func in ast.walk(unit.tree):
        if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        name = func.name
        if not name.startswith('_') or name.startswith('__'):
            continue
        postfix = postfix_of(name)
        wanted = DECORATOR_BY_POSTFIX.get(postfix)
        names = decorator_names(func)
        if wanted and wanted not in names and not (wanted == 'atomic_operation' and PURE_DECORATOR in names):
            out.append(Violation(unit.rel, func.lineno, func.col_offset, RULE_PRIVATE_ATOMIC_DECORATOR,
                                 f'{name}: нет @{wanted}'))
    return out


def _check_async_matches_postfix(unit):
    out = []
    for func in _kernel_funcs(unit):
        postfix = postfix_of(func.name)
        is_async = isinstance(func, ast.AsyncFunctionDef)
        if postfix == '_async' and not is_async:
            out.append(Violation(unit.rel, func.lineno, func.col_offset, RULE_ASYNC_DEF, f'{func.name}: не async def'))
        if postfix in LOCKED_POSTFIXES + ('_non_atomic',) and is_async:
            out.append(Violation(unit.rel, func.lineno, func.col_offset, RULE_ASYNC_DEF,
                                 f'{func.name}: async def при постфиксе {postfix}'))
    return out


def _locked_funcs(unit):
    for func in _kernel_funcs(unit):
        if postfix_of(func.name) in LOCKED_POSTFIXES:
            yield func


def _check_no_await(unit):
    out = []
    for func in _locked_funcs(unit):
        for node in own_nodes(func):
            if isinstance(node, (ast.Await, ast.AsyncFor, ast.AsyncWith)):
                out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_NO_AWAIT, func.name))
    return out


def _check_no_callable_param(unit):
    out = []
    for func in _locked_funcs(unit):
        params = param_names(func)
        for node in own_nodes(func):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in params:
                out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_NO_CALLABLE_PARAM,
                                     f'{func.name}: вызов параметра {node.func.id}'))
    return out


def _check_no_slow_calls(unit):
    out = []
    for func in _locked_funcs(unit):
        for node in own_nodes(func):
            if not isinstance(node, ast.Call):
                continue
            name = call_name(node)
            if name and name != func.name and name.endswith(SLOW_POSTFIXES):
                out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_NO_SLOW_CALL,
                                     f'{func.name} зовёт {name}'))
    return out


def _check_no_yield(unit):
    out = []
    for func in _locked_funcs(unit):
        for node in own_nodes(func):
            if isinstance(node, (ast.Yield, ast.YieldFrom)):
                out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_NO_YIELD, func.name))
    return out


def _entity_methods(unit):
    if unit.rel not in ENTITY_FILES:
        return
    for node in unit.tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        if any(name in ('dataclass', 'dataclasses.dataclass') for name in decorator_names(node)):
            continue                      # снимки, карточки, параметры — значения, не живые сущности
        if node.name in PRIVATE_ENTITY_CLASSES:
            continue
        for member in node.body:
            if not isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if member.name.startswith('_'):
                continue
            names = decorator_names(member)
            if 'property' in names or 'staticmethod' in names or 'classmethod' in names:
                continue
            yield node, member


#: Поимённое исключение (ТЗ 1.15ж, пакет 6.11; вердикт 8.4): поверхность чтения чанка — `try_read`, `try_read_all`.
#: Чанк — сущность, которую читают тела эффекторов и на стороне без ядра; обещание замка живёт на дверях `kernel_*`,
#: куда чанк ходит, а не на имени метода чанка (у отвязанного чанка замка нет вовсе).
ENTITY_METHODS_WITHOUT_POSTFIX = {'try_read': 'чтение диапазона чанка (вердикт 8.4)',
                                  'try_read_all': 'чтение чанка целиком (вердикт 8.4)',
                                  'body_location': 'где лежит тело чанка (решение к отчёту 1.15ж, вопрос 5)',
                                  'hold_body': 'скоуп использования тела чанка (решение к отчёту 1.15ж, вопрос 5)',
                                  'debug_snapshot': 'состояние чанка для отладки (решение к отчёту 1.15ж, вопрос 5)'}


def _check_entity_method_postfix(unit):
    out = []
    for cls, method in _entity_methods(unit):
        if method.name in ENTITY_METHODS_WITHOUT_POSTFIX:
            continue
        if postfix_of(method.name) is None:
            out.append(Violation(unit.rel, method.lineno, method.col_offset, RULE_ENTITY_METHOD_POSTFIX,
                                 f'{cls.name}.{method.name}'))
    return out


def _all_functions(unit):
    for node in ast.walk(unit.tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node


def _is_cas_name(name):
    return name.startswith('kernel_cas_') or name.startswith('cas_')


def _positional(func):
    names = [arg.arg for arg in func.args.posonlyargs + func.args.args]
    return names[1:] if names and names[0] == 'self' else names


def _check_cas_first_parameter(unit):
    out = []
    for func in _all_functions(unit):
        if not _is_cas_name(func.name):
            continue
        params = _positional(func)
        if not params or params[0] != CAS_EXPECTED:
            out.append(Violation(unit.rel, func.lineno, func.col_offset, RULE_CAS_FIRST, func.name))
    return out


def _check_expected_generation_outside_cas(unit):
    out = []
    for func in _all_functions(unit):
        if _is_cas_name(func.name):
            continue
        names = [arg.arg for arg in func.args.posonlyargs + func.args.args + func.args.kwonlyargs]
        if CAS_EXPECTED in names:
            out.append(Violation(unit.rel, func.lineno, func.col_offset, RULE_EXPECTED_OUTSIDE_CAS, func.name))
    return out


def _check_kernel_prefix_outside(unit):
    out = []
    for node in ast.walk(unit.tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith('kernel_'):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_KERNEL_PREFIX, node.name))
    return out


def _check_kernel_class_outside(unit):
    out = []
    for node in ast.walk(unit.tree):
        if isinstance(node, ast.ClassDef) and node.name.startswith('Kernel'):
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_KERNEL_CLASS, node.name))
    return out


def _check_pure_body(unit):
    """Тело чистой операции — только от своих аргументов: ни `self.<что-то>` (подсистемы, замок, состояние), ни
    вызова функций ядра `kernel_*`."""
    out = []
    for func in ast.walk(unit.tree):
        if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)) or PURE_DECORATOR not in decorator_names(func):
            continue
        for node in own_nodes(func):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == 'self':
                out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_PURE_BODY,
                                     f'{func.name}: self.{node.attr}'))
            elif isinstance(node, ast.Call) and (call_name(node) or '').split('.')[-1].startswith('kernel_'):
                out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_PURE_BODY,
                                     f'{func.name}: {call_name(node)}'))
    return out


RULE_POSTFIX_PRESENT = Rule(
    'kernel_function_postfix', SRC_000, KERNEL_AREAS,
    'функция ядра без классового постфикса: имя обязано нести _atomic / _long_atomic / _non_atomic / _async',
    _check_postfix_present)
RULE_DECORATOR_MATCH = Rule(
    'postfix_decorator_match', SRC_040, KERNEL_AREAS,
    'постфикс и декоратор расходятся: лок берёт декоратор, а не руки — одна точка правды',
    _check_decorator_matches)
RULE_PRIVATE_ATOMIC_DECORATOR = Rule(
    'private_atomic_decorator', SRC_040, KERNEL_AREAS,
    'приватная функция с постфиксом _atomic / _long_atomic без декоратора своего класса: постфикс обещает замок, '
    'замок берёт декоратор — и у приватных тоже',
    _check_private_atomic_decorator)
RULE_ASYNC_DEF = Rule(
    'async_postfix_def', SRC_000, KERNEL_AREAS,
    '_async обязана быть async def, остальные классы — обычными def',
    _check_async_matches_postfix)
RULE_NO_AWAIT = Rule(
    'atomic_no_await', SRC_040, KERNEL_AREAS,
    'await под локом ядра: атомарная операция — микросекунды без ожиданий, весь мир стоит',
    _check_no_await)
RULE_NO_CALLABLE_PARAM = Rule(
    'atomic_no_callable_param', 'reglament_dev_00_general §5.7', KERNEL_AREAS,
    'вызов callable-параметра в атомарной: под локом исполняется чужой код неизвестной длительности',
    _check_no_callable_param)
RULE_NO_SLOW_CALL = Rule(
    'atomic_no_slow_call', SRC_000_TODO, KERNEL_AREAS,
    'атомарная зовёт долгую (_async / _non_atomic / _long_atomic): класс читается из имени, вызов запрещён',
    _check_no_slow_calls)
RULE_NO_YIELD = Rule(
    'atomic_no_yield', SRC_040, KERNEL_AREAS,
    'генератор из атомарной: тело продолжится вне лока, атомарность перестанет существовать',
    _check_no_yield)
RULE_ENTITY_METHOD_POSTFIX = Rule(
    'entity_method_postfix', SRC_ENTITIES, KERNEL_AREAS,
    'публичный метод живой сущности ядра без классового постфикса: метод объекта — операция ядра, класс читается из имени; чтение неизменяемого поля — свойство',
    _check_entity_method_postfix)
RULE_CAS_FIRST = Rule(
    'cas_expected_generation_first', SRC_CAS, KERNEL_AREAS,
    'CAS-операция без ожидаемого поколения первым параметром: kernel_cas_* и методы cas_* берут первым '
    'expected_generation — поколение того объекта, который меняют',
    _check_cas_first_parameter)
RULE_EXPECTED_OUTSIDE_CAS = Rule(
    'expected_generation_outside_cas', SRC_CAS, KERNEL_AREAS,
    'expected_generation у операции без cas_ в имени: проверка поколением — только отдельными дверями семейства cas_, '
    'не необязательным параметром',
    _check_expected_generation_outside_cas)
RULE_KERNEL_PREFIX = Rule(
    'kernel_prefix_outside_kernel', SRC_000_NAMES, (AREA_MODULES, AREA_MODULE_LIBS, AREA_SYNC),
    'префикс kernel_ вне ядра: по нему отличают функции микроядра от тулов и публичных функций',
    _check_kernel_prefix_outside)
RULE_PURE_BODY = Rule(
    'pure_operation_body', SRC_PURE, KERNEL_AREAS,
    'чистая операция ходит в ядро: тело @pure_operation — только от своих аргументов и либ ядра, без self и kernel_*',
    _check_pure_body)
RULE_KERNEL_CLASS = Rule(
    'kernel_class_prefix_outside_kernel', SRC_000_NAMES, (AREA_MODULES, AREA_MODULE_LIBS, AREA_SYNC),
    'класс с префиксом Kernel вне ядра: префикс — привилегия ядра, по нему видно критическую подсистему',
    _check_kernel_class_outside)

RULES = [
    RULE_POSTFIX_PRESENT, RULE_DECORATOR_MATCH, RULE_PRIVATE_ATOMIC_DECORATOR, RULE_ASYNC_DEF, RULE_NO_AWAIT,
    RULE_NO_CALLABLE_PARAM, RULE_NO_SLOW_CALL, RULE_NO_YIELD, RULE_ENTITY_METHOD_POSTFIX, RULE_KERNEL_PREFIX,
    RULE_KERNEL_CLASS, RULE_PURE_BODY, RULE_CAS_FIRST, RULE_EXPECTED_OUTSIDE_CAS,
]
