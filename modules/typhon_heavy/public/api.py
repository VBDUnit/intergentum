# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Функция-резолвер подстановок в описании `run_python` (арх §8в) — неатомарная синхронная, отвечает только из
готового каталога и не идёт его собирать.

`get_tool_description_variable_value(keys, tool_name, argument_name, argument_constraints)` — значения ключей
`package_list`, `package_count`, `language_prompt`, `script_files` и `feed_files`. Перечень — только пакеты, проходящие дерево ограничения аргумента `packages` этого
агента (арх §8в «Фильтрация»): нет дерева (или вызов вне установки роли) — всё; в дереве асинхронные узлы — всё
(канонизированное поведение); иначе каждое имя — синхронным входом движка правил. Сумма описаний длиннее порога
`[prompt].inline_limit_tokens` — только имена (подробности — `describe_package`).

# CANON-QUESTION: арх §8 — «публичных функций не регистрирует», §8в — резолвер «не публичная функция в смысле §8»,
# но механика подстановки (письмо №1) зовёт его как публичную функцию модуля-владельца тула. Сделано как у
# safe_shell: зарегистрирован публичной функцией с этим именем; исполнения кода публичной функцией нет."""
from kernel.rules import CheckContext
from modules.typhon_heavy import state, texts
from modules.typhon_heavy.access import FILES_MODULE

PACKAGES_ARGUMENT = 'packages'
KEY_LIST = 'package_list'
KEY_COUNT = 'package_count'
#: Языковой текст библиотеки (полная подробность описания; решение владельца 10.11).
KEY_LANGUAGE = 'language_prompt'
#: Есть ли у скрипта свои файлы (`[scripts].files`): ветки описания `{{#if script_files}}` — open и os или только
#: методы пакетов.
KEY_FILES = 'script_files'
#: Files предоставляет каталог вложений и их файловые имена независимо от встроенных open и os.
KEY_FEED_FILES = 'feed_files'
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


def get_tool_description_variable_value(keys, tool_name, argument_name, argument_constraints):
    catalog = state.CATALOG
    packages = _permitted(catalog.packages, _constraint(argument_constraints)) if catalog is not None else ()
    values = {}
    for key in keys:
        if key == KEY_LIST:
            values[key] = _listing(packages)
        elif key == KEY_COUNT:
            values[key] = len(packages)
        elif key == KEY_LANGUAGE:
            values[key] = state.LANGUAGE_PROMPTS.get(state.SETTINGS.scripts.files, '')
        elif key == KEY_FILES:
            values[key] = bool(state.SETTINGS.scripts.files)
        elif key == KEY_FEED_FILES:
            values[key] = state.CTX.kernel_module_exists_atomic(FILES_MODULE)
        elif key == "system_font_dir":
            gate = state.FONTS
            values[key] = gate.root if gate and state.SETTINGS.scripts.auto_system_fonts else ""
    return values


FUNCTIONS = (
    ('get_tool_description_variable_value', get_tool_description_variable_value,
     'значения ключей описания run_python для подготовки описаний ролями; перечень '
     'пакетов — по дереву ограничения аргумента packages'),
)
