# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Каждая копия либы в модулях (`modules/<модуль>/lib/<либа>/`) импортируется интерпретатором прогона.

Пол системы — 3.11 (`test_python_floor.py`), а либы приходят из чужих репозиториев, где их гоняют на свежем Python.
Случай-образец: microimg 1.3.0 падала при импорте на 3.11 — умолчание поля датакласса `MappingProxyType` до 3.12 не
хешируется, и `dataclasses` отвергает его как изменяемое; модуль картинок не загружался вовсе. Тест ловит такое на
колонке 3.11 до стенда.

Импорт — в дочернем процессе и под служебными именами пакетов: имя `modules.<модуль>…` в процессе тестов занимают
стенды (правило «один модуль — одна папка на процесс»), а импорт либы может оставить свои ленивые кеши. Папка `lib/`
модуля — в пути импорта: либа, которая берёт соседнюю либу того же модуля (`micro3d_masks` → `micro3d`), находит её
по короткому имени, как в песочнице скриптов."""
import os
import sys
import unittest

from tests._support import world
from tests.base import ROOT, FmaosTestCase

#: Дочерний процесс: каждая папка из argv грузится пакетом под своим служебным именем; итог — строки «путь: ошибка».
PROBE = r'''
import importlib.util, os, sys, traceback
failed = []
for number, folder in enumerate(sys.argv[1:]):
    name = '_lib_copy_probe_%d' % number
    lib_dir = os.path.dirname(folder)
    if lib_dir not in sys.path:
        sys.path.insert(0, lib_dir)     # соседние либы того же модуля — по короткому имени, как в песочнице
    try:
        spec = importlib.util.spec_from_file_location(name, os.path.join(folder, '__init__.py'),
                                                      submodule_search_locations=[folder])
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    except BaseException as error:
        failed.append('%s: %s: %s' % (folder, type(error).__name__, error))
print('\n'.join(failed))
'''


def lib_copies():
    """Папки-пакеты копий либ (с `__init__.py`); паспорт без кода — заготовка, её импортировать нечего."""
    found = []
    modules_dir = os.path.join(ROOT, 'modules')
    for module in sorted(world.listdir(modules_dir)):
        lib_dir = os.path.join(modules_dir, module, 'lib')
        if not world.isdir(lib_dir):
            continue
        for lib in sorted(world.listdir(lib_dir)):
            folder = os.path.join(lib_dir, lib)
            if world.exists(os.path.join(folder, '__init__.py')):
                found.append(folder)
    return found


class LibCopiesImportTest(FmaosTestCase):
    def test_every_lib_copy_imports_on_this_interpreter(self):
        folders = lib_copies()
        self.assertTrue(folders, 'копий либ не нашлось — сломан обход')
        done = world.run_process([world.PYTHON, '-I', '-c', PROBE, *folders], capture_output=True, text=True,
                                 timeout=600)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), '', f'Python {sys.version.split()[0]}: копии либ не импортируются')


if __name__ == '__main__':
    unittest.main()
