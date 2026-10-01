# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов ядра: ядро «в одиночестве» на каждый тест, boot-лог в память, кванты малые."""

from kernel.kernel import Kernel
from kernel.settings import KernelSettings
from tests.contract.sync._support import QUANTUM, SyncAsyncContractCase, SyncContractCase





def settings(**overrides):
    values = dict(lock_quantum=QUANTUM, long_hold_threshold=0.05)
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
