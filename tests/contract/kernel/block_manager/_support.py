# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов менеджера блоков (ТЗ 1.6 §3; `design_block_manager.md` §6).

Рычаги без единого мока ядра: файлы тест трогает помощниками `tests/_support/world.py`; события исполнения актов
`block.*` идут всем подписчикам — синхронный обработчик тестового «модуля» подменяет результат `block.stat`
или меняет файл между окнами `block.read.next` («моки в тестах» — легальное применение подмены, арх 041 §7).
Такт зовётся явно (`kernel_run_swap_cycle_async`), время не ждётся; пороги — в байтах (проценты — 100, чтобы
решала абсолютная величина); своп-каталог — временный. Приватные `block.*` тестовому «модулю» невидимы — все
проверки идут через функции менеджера.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
import os

from kernel.acts import (ACT_RUN_AFTER, ACT_RUN_BEFORE, ASYNC_ACT_RUN_AFTER, ASYNC_ACT_RUN_BEFORE)
from kernel.events import FORM_SYNC
from tests._support import world
from tests._support.frames import as_module
from tests.contract.kernel.kernel_lock_and_context._support import (KernelAsyncContractCase, KernelContractCase,
                                                                     settings)

#: Шапка в тестах — 64 байта: границу шапки видно на блоках в сотни байт.
HEADER = 64
#: Порог вечной холодности в тестах — 4 КиБ: «гигант» помещается в пару строк.
THRESHOLD = 4096
#: Окно ввода-вывода и кусок хеша в тестах — 1 КиБ: несколько окон на блок, счётчики кусков осмысленны.
CHUNK = 1024
#: Период фонового такта — час: за тест таймер сам не сработает, такты только явные.
PERIOD = 3600.0
#: Порог включения статистики по умолчанию в тестах — один байт: любая нагрузка «включает» её.
START = 1
#: Большие цель и гистерезис по умолчанию: без явных порогов такт ничего не охлаждает.
TARGET = 1 << 40
HYSTERESIS = 1 << 30


def payload(size, seed=1):
    """Детерминированные байты заданной длины: содержимое зависит от позиции и зерна."""
    if size <= 0:
        return b''
    pattern = bytes((i * 31 + seed * 7) & 0xFF for i in range(min(size, 4093)))
    times, rest = divmod(size, len(pattern))
    return pattern * times + pattern[:rest]


class _BlocksMixin:
    def make_blocks_kernel(self, **overrides):
        """Ядро с менеджером блоков; своп — во временном каталоге; цикл прицепляется, если он есть."""
        from kernel.acts import KernelExternalActsManager
        from kernel.blocks import KernelBlockManager
        from kernel.events import KernelEventManager
        from kernel.kernel import Kernel
        from kernel.lock import KernelLock
        from kernel.notifications import KernelNotifications
        self.swap_dir = overrides.pop('block_swap_dir', self.tmp_dir())
        self.files_dir = self.tmp_dir()
        values = dict(block_header_size=HEADER, block_always_cold_threshold=THRESHOLD, block_chunk_size=CHUNK,
                      block_swap_period=PERIOD, block_swap_start_percent=100, block_swap_start_bytes=START,
                      block_swap_target_percent=100, block_swap_target_bytes=TARGET,
                      block_swap_hysteresis_percent=100, block_swap_hysteresis_bytes=HYSTERESIS,
                      block_swap_dir=self.swap_dir)
        values.update(overrides)
        kernel = Kernel(settings=settings(**values),
                        subsystems=(('lock', KernelLock), ('acts', KernelExternalActsManager),
                                    ('notifications', KernelNotifications), ('events', KernelEventManager),
                                    ('blocks', KernelBlockManager)))
        self.addCleanup(lambda: kernel.shutdown() if kernel.is_alive() else None)
        if asyncio._get_running_loop() is not None:
            kernel.kernel_attach_event_loop_non_atomic()
        return kernel

    # --- файлы (оснастка теста: через помощников `tests/_support/world.py`) ---

    def write_file(self, name, data):
        path = os.path.join(self.files_dir, name)
        world.write_bytes(path, data)
        return path

    def swap_files(self):
        return sorted(name for name in world.listdir(self.swap_dir) if not name.endswith('.tmp'))

    def swap_dir_size(self):
        return sum(world.getsize(os.path.join(self.swap_dir, name)) for name in world.listdir(self.swap_dir))

    @staticmethod
    def swap_path_of(block):
        info = block.debug_snapshot()['file']
        return info['path'] if info is not None else None

    # --- события актов как рычаг ---

    def on_act(self, kernel, act_name, handler, *, phase='after', sync=None, module='watcher'):
        """Синхронный обработчик на события акта `act_name` (все четыре класса пары «перед/после»).

        `handler(payload)` зовётся только для этого акта; его возврат уходит менеджеру событий как есть."""
        events = {('before', 'sync'): ACT_RUN_BEFORE, ('after', 'sync'): ACT_RUN_AFTER,
                  ('before', 'async'): ASYNC_ACT_RUN_BEFORE, ('after', 'async'): ASYNC_ACT_RUN_AFTER}
        wanted = [events[(phase, s)] for s in (('sync', 'async') if sync is None else (sync,))]

        def filtered(event_payload, _handler=handler, _name=act_name):
            if event_payload.act != _name:
                return None
            return _handler(event_payload)
        filtered.__name__ = f'on_{act_name.replace(".", "_")}_{phase}_{id(handler):x}'
        ids = []
        with as_module(module):
            for event in wanted:
                ids.append(kernel.events.kernel_subscribe_atomic(event, filtered, FORM_SYNC))
        return tuple(ids)


class BlocksContractCase(_BlocksMixin, KernelContractCase):
    pass


class BlocksAsyncContractCase(_BlocksMixin, KernelAsyncContractCase):
    pass


__all__ = ['BlocksContractCase', 'BlocksAsyncContractCase', 'as_module', 'payload', 'HEADER', 'THRESHOLD', 'CHUNK',
           'PERIOD']
