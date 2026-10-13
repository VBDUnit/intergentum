# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Загрузчик: порядок проходов (арх 060 «Порядок загрузки») и импорт папки модуля пакетом (ТЗ 1.13 §1 п.3).

Проходы — чистая функция над именами, зависимостями и приоритетами: на проходе грузятся все, у кого зависимости уже
загружены, по приоритету по убыванию и имени; ни один не загрузился при остатке — остаток замкнут в цикл (или висит
на нём). Графа не строим: список зависимостей и множество загруженных (арх 060).

Импорт — единственное место ядра с `importlib` (арх 060 «Форма модуля»: «грузит через importlib.util»): папка
становится пакетом `modules.<имя>` с путём поиска подмодулей в самой папке, затем импортируется `modules.<имя>.main`.
Имя уже занято другой папкой — ошибка, не подмена.
"""
import importlib
import importlib.machinery
import importlib.util
import inspect
import os
import sys

from kernel.modules.model import (MAIN_FILE, OPTIONAL_ARITY, OPTIONAL_FUNCTIONS, PACKAGE_ROOT, PROTOCOL_ARITY,
                                  PROTOCOL_FUNCTIONS)


class ModuleImportError(RuntimeError):
    """Папку не импортировать пакетом: имя занято другой папкой, `main.py` не исполнился, протокол неполон."""


def order_passes(names, requires, priority, loaded=()):
    """Разложить `names` по проходам: `requires[имя]` — кортеж зависимостей, `priority[имя]` — число, `loaded` —
    уже загруженные (их зависимые готовы сразу).

    Вернуть `(проходы, застрявшие)`: проходы — списки имён в порядке загрузки; застрявшие — имена, у которых
    зависимости не грузятся никогда (цикл или зависимость от застрявшего/отсутствующего — различает вызывающий)."""
    pending = set(names)
    loaded = set(loaded)
    passes = []
    while pending:
        ready = [name for name in pending if all(dep in loaded for dep in requires[name])]
        if not ready:
            break
        ready.sort(key=lambda name: (-priority[name], name))
        passes.append(ready)
        loaded.update(ready)
        pending.difference_update(ready)
    return passes, sorted(pending)


def _same_folder(left, right):
    """Одна ли папка по тексту пути (чистая функция путей: мира не трогает; пути приходят абсолютными)."""
    return os.path.normpath(left).casefold() == os.path.normpath(right).casefold()


def _package_root():
    root = sys.modules.get(PACKAGE_ROOT)
    if root is not None:
        return root
    try:
        return importlib.import_module(PACKAGE_ROOT)
    except ImportError:
        spec = importlib.machinery.ModuleSpec(PACKAGE_ROOT, None, is_package=True)
        root = importlib.util.module_from_spec(spec)
        sys.modules[PACKAGE_ROOT] = root
        return root


def import_main(name, folder):
    """Импортировать папку модуля как пакет `modules.<имя>` и вернуть её `main`."""
    full = f'{PACKAGE_ROOT}.{name}'
    existing = sys.modules.get(full)
    if existing is not None:
        paths = list(getattr(existing, '__path__', ()) or ())
        if not paths or not _same_folder(paths[0], folder):
            raise ModuleImportError(f'внутреннее имя «{full}» уже занято пакетом из другой папки '
                                    f'({paths[0] if paths else "без пути"}): один модуль — одна папка на процесс')
    else:
        root = _package_root()
        spec = importlib.machinery.ModuleSpec(full, None, is_package=True)
        spec.submodule_search_locations = [folder]
        package = importlib.util.module_from_spec(spec)
        sys.modules[full] = package
        setattr(root, name, package)
    try:
        return importlib.import_module(f'{full}.main')
    except Exception as error:
        raise ModuleImportError(f'{MAIN_FILE} модуля «{name}» не исполнился: {type(error).__name__}: {error}') from error


def _accepts(function, count):
    """Принимает ли функция ровно `count` позиционных аргументов (сигнатура с `*args` — принимает любые)."""
    try:
        parameters = inspect.signature(function).parameters.values()
    except (TypeError, ValueError):
        return True                                             # сигнатуру не прочитать (встроенная) — не наша забота
    positional = 0
    for parameter in parameters:
        if parameter.kind is inspect.Parameter.VAR_POSITIONAL:
            return True
        if parameter.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD):
            positional += 1
    return positional == count


def protocol_functions(main, name):
    """Восемь функций протокола из `main` по имени (нет любой, не функция или корутина — ошибка) плюс необязательные
    (`OPTIONAL_FUNCTIONS`: есть — обязана быть `async def` нужной арности, нет — стадии у модуля нет)."""
    functions = {}
    missing, wrong, arity, sync = [], [], [], []
    for function_name in PROTOCOL_FUNCTIONS:
        function = getattr(main, function_name, None)
        if function is None or not callable(function):
            missing.append(function_name)
        elif inspect.iscoroutinefunction(function):
            wrong.append(function_name)
        elif not _accepts(function, PROTOCOL_ARITY[function_name]):
            arity.append(f'{function_name} (ожидается {PROTOCOL_ARITY[function_name]} аргументов)')
        else:
            functions[function_name] = function
    for function_name in OPTIONAL_FUNCTIONS:
        function = getattr(main, function_name, None)
        if function is None:
            continue
        if not callable(function) or not inspect.iscoroutinefunction(function):
            sync.append(function_name)
        elif not _accepts(function, OPTIONAL_ARITY[function_name]):
            arity.append(f'{function_name} (ожидается {OPTIONAL_ARITY[function_name]} аргументов)')
        else:
            functions[function_name] = function
    if missing or wrong or arity or sync:
        parts = []
        if missing:
            parts.append('нет функций: ' + ', '.join(missing))
        if wrong:
            parts.append('async def вместо def: ' + ', '.join(wrong))
        if sync:
            parts.append('def вместо async def: ' + ', '.join(sync))
        if arity:
            parts.append('арность не по протоколу: ' + ', '.join(arity))
        raise ModuleImportError(f'модуль «{name}»: протокол восьми функций нарушен — ' + '; '.join(parts))
    return functions
