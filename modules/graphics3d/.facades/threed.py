# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Подключатель фасада ThreeD для TyphonHeavy — исполняется В ВОРКЕРЕ песочницы, не в процессе системы.

Сам фасад (`_micro3dfacade.py` рядом; подчёркивание — служебный файл, каталог TyphonHeavy его не берёт) пишет
фасадописатель и импортирует либу статически по короткому имени — `micro3d` (как фасад Pillow — `microimg`). Путь к
либе — забота владельца фасада, а не TyphonHeavy (решение архитектора 20.10): этот файл кладёт папку либ модуля в путь
импорта воркера, ставит в либу дверь хоста модуля — файлы только дверью шрифтов с фильтром прямо в ОС (арх §3.2;
`libdoor.install`) — и только потом загружает фасад по пути. Пакета `modules.graphics3d` в воркере песочницы нет и
быть не должно: либа здесь — единственная копия под своим именем. Загрузчику отдаётся объявление фасада (`ФАСАД`) —
регистрирует загрузчик."""
import importlib.util
import os
import sys

_HERE = os.path.dirname(os.path.realpath(__file__))
_MODULE_DIR = os.path.dirname(_HERE)
_LIBS = os.path.join(_MODULE_DIR, 'lib')
if _LIBS not in sys.path:
    sys.path.insert(0, _LIBS)

import fontgate                                     # noqa: E402  (после пути к либам модуля)
from micro3d.core import host as _micro3d_host      # noqa: E402


def _load_file(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_libdoor = _load_file('graphics3d_libdoor', os.path.join(_MODULE_DIR, 'libdoor.py'))
_libdoor.install(_micro3d_host, fontgate)

_facade = _load_file('graphics3d_micro3dfacade', os.path.join(_HERE, '_micro3dfacade.py'))

ФАСАД = _facade.ФАСАД
