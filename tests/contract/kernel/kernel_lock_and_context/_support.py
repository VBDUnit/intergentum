# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов ядра: ядро «в одиночестве» на каждый тест, boot-лог в память, кванты малые."""
import io

from kernel.kernel import Kernel
from kernel.settings import KernelSettings
from tests.contract.sync._support import QUANTUM, SyncAsyncContractCase, SyncContractCase


class FlushCountingLog(io.StringIO):
    """Поток boot-лога: считает `flush`, помнит, закрыт ли."""

    def __init__(self):
        super().__init__()
        self.flushes = 0
        self._final = None

    def flush(self):
        self.flushes += 1
        super().flush()

    def close(self):
        self._final = super().getvalue()      # текст доступен и после закрытия ядром
        super().close()

    def getvalue(self):
        return self._final if self._final is not None else super().getvalue()

    def lines(self):
        return [line for line in self.getvalue().splitlines() if line]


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
