# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Загрузка модулей стенда из своей папки — с уборкой пакетов, которые оставили прошлые стенды того же процесса тестов.

Зачем. Ядро грузит папку модуля как пакет `modules.<имя>` и держит правило «один модуль — одна папка на процесс»: если
`modules.<имя>` уже есть в процессе из другой папки, загрузка отказывает. Тесты идут одним процессом, а стенды копируют
модули каждый в свою временную папку — после стенда пересылки пакет `modules.forwarding` из его папки остаётся в
процессе, и следующий стенд, которому тоже нужна пересылка (gui), не грузится вовсе.

Как. Каждый стенд грузит модули через `load_modules(kernel, folder, table)`: помощник запоминает, какое ядро загрузило
какую папку. Перед загрузкой он отпускает пакеты `modules.*` из других папок, загруженных через него же, если ни одно
ядро, загрузившее ту папку, уже не живо: такие пакеты — остаток законченного теста. Пакет живого ядра или пакет из
папки, которую помощник не видел, не трогается — тогда ядро честно откажет, как и должно (два ядра одного процесса с
одним модулем из разных папок — ошибка теста, а не мусор). Порядок уборки тестов (cleanup) поэтому не важен.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import sys
import weakref

#: Корневой пакет модулей (ядро: `kernel/modules/loader.py`, PACKAGE_ROOT).
ROOT_PACKAGE = 'modules'

#: Папка набора (realpath) → слабые ссылки на ядра, загрузившие её через помощника.
_LOADED = {}


def _folder_key(folder):
    return os.path.normcase(os.path.realpath(folder))


def _alive(refs):
    for ref in refs:
        kernel = ref()
        if kernel is not None and kernel.is_alive():
            return True
    return False


def _places(module):
    """Где лежит модуль питона: каталоги пакета и файл — из спецификации (без обращения к атрибутам пакета)."""
    spec = getattr(module, '__spec__', None)
    if spec is None:
        return []
    places = list(spec.submodule_search_locations or ()) if spec.submodule_search_locations is not None else []
    if spec.origin:
        places.append(spec.origin)
    return [_folder_key(place) for place in places if place]


def release_folder(folder):
    """Отпустить все пакеты `modules.*`, загруженные из папки набора `folder` (и их подмодули)."""
    prefix = _folder_key(folder) + os.sep
    root = sys.modules.get(ROOT_PACKAGE)
    doomed = [(name, module) for name, module in list(sys.modules.items())
              if name.startswith(ROOT_PACKAGE + '.') and any(place.startswith(prefix) for place in _places(module))]
    for name, module in doomed:
        sys.modules.pop(name, None)
        short = name[len(ROOT_PACKAGE) + 1:]
        if '.' not in short and root is not None and getattr(root, short, None) is module:
            delattr(root, short)


def _release_finished(folder):
    own = _folder_key(folder)
    for other, refs in list(_LOADED.items()):
        if other != own and not _alive(refs):
            release_folder(other)
            del _LOADED[other]


def load_modules(kernel, folder, table):
    """Загрузить модули стенда из `folder` по табелю `table` (то же, что `kernel_load_modules_non_atomic`), убрав
    перед этим пакеты законченных стендов; вернуть отчёт загрузки ядра."""
    _release_finished(folder)
    # запомнить до загрузки: упавшая загрузка тоже оставляет пакеты, и их тоже надо отпустить потом
    refs = _LOADED.setdefault(_folder_key(folder), [])
    refs[:] = [ref for ref in refs if ref() is not None]
    refs.append(weakref.ref(kernel))
    return kernel.modules.kernel_load_modules_non_atomic(folder, table)
