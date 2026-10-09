# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов ядра: ядро «в одиночестве» на каждый тест, boot-лог в память, кванты малые."""

from kernel.kernel import Kernel
from kernel.settings import KernelSettings
from tests.contract.sync._support import QUANTUM, SyncAsyncContractCase, SyncContractCase





def settings(**overrides):
    """Настройки ядра теста. Порог долгого удержания замка — умолчание канона (`KernelSettings`, 0,15 с): удержание
    меряется по монотонным часам и включает время, когда поток снят с процессора; прежние 0,05 с на загруженной
    машине (два полных прогона рядом) давали законное предупреждение в тестах, которые проверяют не тайминги замка
    и требуют «ни одного предупреждения» (вытеснение 60–85 мс). Тесты самого замка задают свой порог явно."""
    values = dict(lock_quantum=QUANTUM)
    values.update(overrides)
    return KernelSettings(**values)


class _KernelMixin:
    def make_kernel(self, **kwargs):
        """Ядро на тест; гасится в cleanup — второе живое ядро в процессе запрещено."""
        kwargs.setdefault('settings', settings())
        kernel = Kernel(**kwargs)
        self.addCleanup(lambda: kernel.shutdown() if kernel.is_alive() else None)
        return kernel


class KernelContractCase(_KernelMixin, SyncContractCase):
    pass


class KernelAsyncContractCase(_KernelMixin, SyncAsyncContractCase):
    pass
