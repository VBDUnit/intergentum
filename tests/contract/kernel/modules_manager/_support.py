# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов менеджера модулей (ТЗ 1.13 §4).

Ядро «в одиночестве» со всеми подсистемами (менеджер модулей — последний в `_start`); модули грузятся явной дверью
из наборов фикстур `tests/_dummies/modules_manager/<набор>/` (ТЗ §2.6). Пакет модуля в процессе один —
`modules.<имя>` — поэтому состояние фикстур читается из `sys.modules`, а журнал порядка сбрасывается перед тестом.
"""
import os
import sys

from tests._dummies.modules_manager import journal
from tests.base import ROOT
from tests.contract.kernel.data_units._support import UnitsAsyncContractCase, UnitsContractCase, as_module

__all__ = ('ModulesContractCase', 'ModulesAsyncContractCase', 'as_module', 'set_dir', 'module_state', 'journal',
           'DUMMIES_DIR')

#: Папка наборов фикстур и папка дамми-модуля (сам дамми лежит уровнем выше наборов).
SETS_DIR = os.path.join(ROOT, 'tests', '_dummies', 'modules_manager')
DUMMIES_DIR = os.path.join(ROOT, 'tests', '_dummies')


def set_dir(name):
    """Абсолютный путь набора фикстур — папка модулей одного сценария."""
    path = os.path.join(SETS_DIR, name)
    if not os.path.isdir(path):
        raise FileNotFoundError(f'набора фикстур {name} нет: {path}')
    return path


def module_state(name):
    """Модуль `state` фикстуры по внутреннему имени пакета (`modules.<имя>.state`), уже импортированный её `init`."""
    return sys.modules[f'modules.{name}.state']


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
