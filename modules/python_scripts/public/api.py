# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Функция-резолвер подстановок в описании `run_python_full` (арх §8в) — неатомарная синхронная, отвечает
только из готового (каталог, сведения о среде, последний отпечаток) и ничего не идёт собирать.

`get_tool_description_variable_value(keys, tool_name, argument_name, argument_constraints)` — значения ключей
`package_list`, `package_count`, `os`, `isolation`, `environment`, `encoding_hint`. Перечень пакетов — только те, что
проходят дерево ограничения аргумента `packages` этого агента (арх §8в «Фильтрация»): нет дерева — всё; в дереве
асинхронные узлы — всё (канонизированная деградация); иначе каждое имя — синхронным входом движка правил.

# CANON-QUESTION: арх §8 — «публичных функций не регистрирует», §8в — резолвер «не публичная функция и не тул», но
# механика подстановки (письмо №1) зовёт его как публичную функцию модуля-владельца тула. Сделано как у
# safe_shell и typhon_heavy: зарегистрирован публичной функцией с этим именем; исполнения кода публичной функцией нет."""
from kernel.rules import CheckContext
from modules.python_scripts import state, texts

PACKAGES_ARGUMENT = 'packages'
WINDOWS = 'Windows'
#: Грубая оценка токенов английского текста: около четырёх символов на токен — для порога сворачивания хватает.
CHARS_PER_TOKEN = 4


def _constraint(argument_constraints):
    if not argument_constraints:
        return None
    getter = getattr(argument_constraints, 'get', None)
    return getter(PACKAGES_ARGUMENT) if getter is not None else None


def _permitted(packages, tree):
    if tree is None or state.CTX.kernel_assertion_tree_has_async_nodes_atomic(tree):
        return packages
    return tuple(package for package in packages if tree.check(package.name, CheckContext(reason_depth=0)) is True)


def _listing(packages):
    full = '\n'.join(texts.text('package_line', name=package.name, description=package.description)
                     for package in packages)
    if len(full) // CHARS_PER_TOKEN <= state.SETTINGS.prompt.inline_limit_tokens:
        return full
    return '\n'.join(texts.text('package_name_line', name=package.name) for package in packages)


def _environment():
    current = state.FINGERPRINT
    if current is None:
        return texts.text('environment_unknown')
    return texts.text('environment', python=current.python, count=len(current.packages))


def get_tool_description_variable_value(keys, tool_name, argument_name, argument_constraints):
    runtime = state.RUNTIME
    catalog = state.CATALOG
    packages = _permitted(catalog.packages, _constraint(argument_constraints)) if catalog is not None else ()
    resolvers = {
        'package_list': lambda: _listing(packages),
        'package_count': lambda: len(packages),
        'os': lambda: f'{runtime.system} {runtime.release}'.strip() if runtime is not None else '',
        'isolation': lambda: texts.text('isolation_process'),
        'environment': _environment,
        'encoding_hint': lambda: texts.pick(texts.ENCODING_HINT[
            WINDOWS if runtime is not None and runtime.system == WINDOWS else 'other']),
    }
    return {key: resolvers[key]() for key in keys if key in resolvers}


FUNCTIONS = (
    ('get_tool_description_variable_value', get_tool_description_variable_value,
     'значения ключей описания run_python_full (package_list, package_count, os, isolation, environment, '
     'encoding_hint) для подготовки описаний ролями; перечень пакетов — по дереву ограничения аргумента packages'),
)
