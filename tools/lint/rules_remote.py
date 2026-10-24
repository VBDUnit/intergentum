# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Линтер пультов — объектов обратного вызова между модулями (арх 060 «Пульты»; ТЗ `TZ_kernel_remote_controls`,
решения архитектора 23.10). Статически тип аргумента известен не всегда: линтер ловит то, что видно по тексту, а
остальное держит ядро на входе вызова (`kernel/modules/remote.py`, гашение в дверях `kernel_call_module_function_*`).

- `remote_control_shape` — класс с `@remote_control`: публичный метод с постфиксом класса, `_async` ⇔ `async def`
  (П6), без сериализации (П5), без наследования классов ядра.
- `public_call_argument` — в публичную функцию не уходит лямбда, вложенная функция или экземпляр класса своего файла
  без `@remote_control`; функцию-обработчик принимают только функции подписки на публичные события (060
  «Публичные события»: `subscribe_<имя>_event…`).
- `remote_control_kept` — пульт, полученный параметром с аннотацией `RemoteControl`, не сохраняется в поле, глобальную
  или состояние модуля (П2: он живёт один вызов).
"""
import ast

from tools.lint.core import AREA_MODULES, Rule, Violation, call_name, decorator_names

SRC = 'architecture_060_modules «Пульты» (решения архитектора 23.10; ТЗ TZ_kernel_remote_controls)'
DECORATOR = 'remote_control'
MARKER = 'RemoteControl'
POSTFIXES = ('_atomic', '_non_atomic', '_async')
SERIALIZATION = ('__reduce__', '__reduce_ex__', '__getstate__', '__setstate__')
CALL_DOORS = ('kernel_call_module_function_atomic', 'kernel_call_module_function_non_atomic',
              'kernel_call_module_function_async')
EVENT_SUBSCRIPTION = ('subscribe_', '_event')


def _remote_classes(unit):
    return [node for node in ast.walk(unit.tree)
            if isinstance(node, ast.ClassDef) and DECORATOR in decorator_names(node)]


def _check_shape(unit):
    out = []
    for cls in _remote_classes(unit):
        for base in cls.bases:
            if isinstance(base, ast.Name) and base.id.startswith('Kernel'):
                out.append(Violation(unit.rel, cls.lineno, cls.col_offset, RULE_SHAPE,
                                     f'пульт {cls.name} наследует класс ядра {base.id}'))
        for member in cls.body:
            if not isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if member.name in SERIALIZATION:
                out.append(Violation(unit.rel, member.lineno, member.col_offset, RULE_SHAPE,
                                     f'{cls.name}.{member.name}: пульт не сериализуется (П5)'))
                continue
            if member.name.startswith('_'):
                continue
            postfix = next((item for item in POSTFIXES if member.name.endswith(item)), None)
            if postfix is None:
                out.append(Violation(unit.rel, member.lineno, member.col_offset, RULE_SHAPE,
                                     f'{cls.name}.{member.name}: публичный метод пульта без постфикса класса '
                                     f'({", ".join(POSTFIXES)}) — П6'))
            elif (postfix == '_async') != isinstance(member, ast.AsyncFunctionDef):
                out.append(Violation(unit.rel, member.lineno, member.col_offset, RULE_SHAPE,
                                     f'{cls.name}.{member.name}: постфикс _async — ровно у async def (П6)'))
    return out


def _local_functions(unit):
    return {node.name for node in ast.walk(unit.tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


def _plain_classes(unit):
    remote = {cls.name for cls in _remote_classes(unit)}
    return {node.name for node in ast.walk(unit.tree) if isinstance(node, ast.ClassDef) and node.name not in remote}


def _is_subscription(call):
    if len(call.args) < 2 or not isinstance(call.args[1], ast.Constant) or not isinstance(call.args[1].value, str):
        return False
    name = call.args[1].value
    return name.startswith(EVENT_SUBSCRIPTION[0]) and EVENT_SUBSCRIPTION[1] in name


def _check_arguments(unit):
    out = []
    functions, classes = _local_functions(unit), _plain_classes(unit)
    for call in ast.walk(unit.tree):
        if not isinstance(call, ast.Call) or call_name(call) not in CALL_DOORS:
            continue
        subscription = _is_subscription(call)
        for value in list(call.args[2:]) + [keyword.value for keyword in call.keywords]:
            what = None
            if isinstance(value, ast.Lambda):
                what = 'лямбда'
            elif isinstance(value, ast.Name) and value.id in functions and not subscription:
                what = f'функция {value.id}'
            elif isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id in classes:
                what = f'экземпляр {value.func.id} без @remote_control'
            if what is not None:
                out.append(Violation(unit.rel, value.lineno, value.col_offset, RULE_ARGUMENT,
                                     f'{what} — ни данные, ни объект ядра, ни пульт'))
    return out


def _remote_params(func):
    names = set()
    for arg in func.args.args + func.args.kwonlyargs:
        annotation = arg.annotation
        text = annotation.id if isinstance(annotation, ast.Name) else (
            annotation.value if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str) else None)
        if text == MARKER:
            names.add(arg.arg)
    return names


def _check_kept(unit):
    out = []
    for func in ast.walk(unit.tree):
        if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        remotes = _remote_params(func)
        if not remotes:
            continue
        globals_ = {name for node in ast.walk(func) if isinstance(node, ast.Global) for name in node.names}
        for node in ast.walk(func):
            if not isinstance(node, (ast.Assign, ast.AnnAssign)) or not isinstance(node.value, ast.Name) \
                    or node.value.id not in remotes:
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, (ast.Attribute, ast.Subscript)) or (isinstance(target, ast.Name)
                                                                          and target.id in globals_):
                    out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_KEPT,
                                         f'пульт {node.value.id} сохраняется дольше вызова'))
    return out


RULE_SHAPE = Rule(
    'remote_control_shape', SRC, (AREA_MODULES,),
    'класс-пульт не по регламенту: публичный метод — с постфиксом класса, _async ровно у async def, без '
    'сериализации и без наследования классов ядра; читать арх 060 «Пульты»',
    _check_shape)
RULE_ARGUMENT = Rule(
    'public_call_argument', SRC, (AREA_MODULES,),
    'в публичную функцию передаются значения 078, Identifier, объекты ядра и пульты (@remote_control); функция-'
    'обработчик — только в подписку на публичное событие; читать арх 060 «Сигнатурная дисциплина» и «Пульты»',
    _check_arguments)
RULE_KEPT = Rule(
    'remote_control_kept', SRC, (AREA_MODULES,),
    'пульт живёт один вызов (П2): сохранять его в поле, глобальную или состояние модуля бессмысленно и запрещено; '
    'читать арх 060 «Пульты»',
    _check_kept)

RULES = [RULE_SHAPE, RULE_ARGUMENT, RULE_KEPT]
