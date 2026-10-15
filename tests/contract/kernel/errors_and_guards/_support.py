# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов обработки ошибок (ТЗ 1.16 §3; записка `design_errors.md`).

Ядро «в одиночестве» со всеми подсистемами; «модули» — кадрами контекста (`as_module`) либо фикстурами
`tests/_dummies/errors_and_guards/<набор>/`. Доклады воронки собирает синхронная подписка на оба события
«ошибка доложена» (под замком и вне) — она стоит до того, что тест ломает. Режим ядра — явно: `strict=True` или
`False` в каждом тесте, потому что от режима зависит, что увидит вызывающий.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import functools

from kernel.events import FORM_SYNC
from tests._support import fixtures
from tests._support.fixtures import module_state
from tests._support.frames import as_module
from tests.contract.kernel.tools_manager._support import _ToolsMixin
from tests.contract.kernel.data_units._support import UnitsAsyncContractCase, UnitsContractCase

__all__ = ('ErrorsContractCase', 'ErrorsAsyncContractCase', 'as_module', 'module_state', 'ERROR_UNDER', 'ERROR_FREE')

#: Два события воронки (каталог событий, строки 26–27; вердикт 4 открытия 1.16).
ERROR_UNDER = 'error_reported_atomic'
ERROR_FREE = 'error_reported_non_atomic'

GROUP = 'errors_and_guards'
set_dir = functools.partial(fixtures.set_dir, GROUP)


class _ErrorsMixin(_ToolsMixin):
    def make_errors_kernel(self, *, strict, **overrides):
        """Ядро на тест в заданном режиме ошибок; доклады копятся в `self.reports` с момента сборки."""
        kernel = self.make_tools_kernel(strict_errors=strict, **overrides)
        self.reports = []
        with as_module('error_watch'):
            for event in (ERROR_UNDER, ERROR_FREE):
                kernel.events.kernel_subscribe_atomic(event, self._keep_report, FORM_SYNC, 0)
        return kernel

    def _keep_report(self, payload):
        self.reports.append(payload.report)

    def reports_of(self, kind):
        return [report for report in self.reports if report.kind == kind]

    def one_report(self, kind):
        found = self.reports_of(kind)
        self.assertEqual(len(found), 1, f'ожидался ровно один доклад «{kind}», доложено: '
                                        f'{[(r.kind, r.culprit, r.error_text) for r in self.reports]}')
        return found[0]

    @staticmethod
    def load(kernel, set_name, table=None):
        return kernel.modules.kernel_load_modules_non_atomic(set_dir(set_name), table if table is not None else {})


class ErrorsContractCase(_ErrorsMixin, UnitsContractCase):
    pass


class ErrorsAsyncContractCase(_ErrorsMixin, UnitsAsyncContractCase):
    pass
