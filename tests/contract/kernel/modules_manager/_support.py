# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов менеджера модулей (ТЗ 1.13 §4).

Ядро «в одиночестве» со всеми подсистемами (менеджер модулей — последний в `_start`); модули грузятся явной дверью
из наборов фикстур `tests/_dummies/modules_manager/<набор>/` (ТЗ §2.6). Пакет модуля в процессе один —
`modules.<имя>` — поэтому состояние фикстур читается из `sys.modules`, а журнал порядка сбрасывается перед тестом.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import atexit
import functools
import os

from tests._dummies.modules_manager import journal
from tests._support import fixtures, world
from tests._support.fixtures import module_state
from tests._support.frames import as_module
from tests.contract.kernel.data_units._support import UnitsAsyncContractCase, UnitsContractCase

__all__ = ('ModulesContractCase', 'ModulesAsyncContractCase', 'as_module', 'set_dir', 'module_state', 'journal',
           'DUMMIES_DIR', 'writable_set_folder')

#: Группа наборов фикстур этого захода и папка дамми-модуля (сам дамми лежит уровнем выше наборов).
GROUP = 'modules_manager'
SETS_DIR = os.path.join(fixtures.DUMMIES_DIR, GROUP)
DUMMIES_DIR = fixtures.DUMMIES_DIR
#: Набор фикстур этого захода по имени.
set_dir = functools.partial(fixtures.set_dir, GROUP)


#: Копии наборов, которые тесты переписывают, — по одной на процесс: пакет модуля в процессе один, и загрузчик отвергает
#: второй путь под тем же внутренним именем (`loader.import_main`); копия на класс ломала бы второй класс того же набора.
_WRITABLE_FOLDERS = {}


def writable_set_folder(set_name):
    """Временная копия набора фикстур `set_name` — одна на процесс, фикстуры репозитория не трогаются; перед каждым
    тестом вызывающий накладывает исходные файлы поверх (`world.copy_tree(set_dir(...), folder, dirs_exist_ok=True)`).
    Уборка — при выходе из процесса."""
    folder = _WRITABLE_FOLDERS.get(set_name)
    if folder is None:
        folder = world.make_temp_dir(prefix=f'modules-{set_name}-')
        atexit.register(world.remove_tree, folder, True)
        world.copy_tree(set_dir(set_name), folder, dirs_exist_ok=True)
        _WRITABLE_FOLDERS[set_name] = folder
    return folder


class _ModulesMixin:
    def setUp(self):
        super().setUp()
        journal.reset()

    def make_modules_kernel(self, **overrides):
        overrides.setdefault('kernel_language', 'en')
        return self.make_units_kernel(**overrides)

    @staticmethod
    def load(kernel, set_name, table=None):
        """Загрузить набор фикстур явной дверью (ТЗ §1 п.8); табель — словарь как после `tomllib`."""
        return kernel.modules.kernel_load_modules_non_atomic(set_dir(set_name), table if table is not None else {})

    @staticmethod
    def info(kernel, name):
        return kernel.modules.kernel_get_module_info_atomic(name)

    def failures(self, kernel):
        """Имена модулей в состоянии `failed` → причина."""
        from kernel.modules import STATE_FAILED
        return {m.name: m.failure for m in kernel.modules.kernel_get_modules_atomic(STATE_FAILED)}


class ModulesContractCase(_ModulesMixin, UnitsContractCase):
    pass


class ModulesAsyncContractCase(_ModulesMixin, UnitsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        journal.reset()
