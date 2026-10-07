# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.8 §3 п.9, 11: акты `global.var.*` — атомарная ступень (зовутся из-под `KernelLock` и из синхронного
обработчика; сторож честности молчит на штатной нагрузке); событие `global_var_changed_non_atomic` — одно на
запись/удаление, эмит вне замков (задачей после акта), на чтениях — нет; зеркалирование — отдельная задача, до
рассылки (заход 1.14) — одно оповещение «недоступно»; приватные акты модулю не видны."""
import asyncio
import time

from kernel.action_context import KERNEL_IDENTITY
from kernel.acts import KIND_ATOMIC, PRIVATE, PUBLIC
from kernel.atomic import sync_handler_scope
from kernel.events import FORM_SYNC
from tests.contract.kernel.globals_manager._support import (CHANGED, GlobalsAsyncContractCase, GlobalsContractCase,
                                                            act, as_module)

PUBLIC_ACTS = ('get', 'try_get', 'set', 'exists', 'delete', 'keys', 'pairs', 'increment', 'decrement', 'add',
               'exchange', 'compare_exchange', 'read_batch')


class AtomicStepTest(GlobalsContractCase):
    def test_public_acts_are_atomic_and_private_ones_are_hidden_from_modules(self):
        kernel = self.make_globals_kernel()
        for short in PUBLIC_ACTS:
            passport = kernel.acts.kernel_get_act_atomic(f'global.var.{short}')
            self.assertEqual((passport.kind, passport.visibility), (KIND_ATOMIC, PUBLIC), short)
        passport = kernel.acts.kernel_get_act_atomic('global.var.kernel_set')
        self.assertEqual(passport.visibility, PRIVATE)
        with as_module('curious'):
            self.assertEqual(kernel.acts.kernel_find_acts_atomic('global.var.kernel_*', 10), ())

    def test_acts_run_under_the_kernel_lock_and_inside_a_sync_handler(self):
        kernel = self.make_globals_kernel()
        kernel.globals.kernel_global_set_atomic('x', 1)           # обёртка — атомарная операция: акт под замком
        with sync_handler_scope('probe'):
            act(kernel, 'global.var.set', 'x', 2)
            self.assertEqual(act(kernel, 'global.var.get', 'x'), 2)
        self.assertEqual(kernel.globals.kernel_global_get_atomic('x'), 2)

    def test_honesty_guard_is_silent_on_ordinary_load(self):
        kernel = self.make_globals_kernel()
        for i in range(500):
            act(kernel, 'global.var.set', f'k{i % 50}', [i, 'v' * (i % 200)])
            act(kernel, 'global.var.get', f'k{i % 50}')
            act(kernel, 'global.var.increment', 'n')
        self.assertEqual(self.notifications(kernel, 'acts.atomic_lies'), ())


class ChangeEventTest(GlobalsAsyncContractCase):
    async def _drain(self, predicate, seconds=20.0):
        stop_at = time.monotonic() + seconds
        while not predicate():
            if time.monotonic() > stop_at:
                return False
            await asyncio.sleep(0.005)
        return True

    async def test_one_event_per_write_or_delete_none_on_reads(self):
        kernel = self.make_globals_kernel()
        seen = []

        def handler(payload):
            # Вне замков: обработчик сам читает хранилище — под замком кластера это был бы самоподхват.
            seen.append((payload.name, payload.deleted, payload.value, payload.initiator,
                         act(kernel, 'global.var.try_get', payload.name)))
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic(CHANGED, handler, FORM_SYNC)
        with as_module('writer'):
            act(kernel, 'global.var.set', 'a', 1)
            act(kernel, 'global.var.set', 'a', 2)
            act(kernel, 'global.var.increment', 'a')
            for _ in range(5):
                act(kernel, 'global.var.get', 'a')
                act(kernel, 'global.var.exists', 'a')
                act(kernel, 'global.var.read_batch', ('a',))
            act(kernel, 'global.var.delete', 'a')
            act(kernel, 'global.var.delete', 'a')              # не было — не изменение
        # Запись `kernel_language` при старте ядра — не часть проверяемой картины: отбрасываем события ядра
        # (инициатор — идентичность ядра; одна сущность «кто», вердикт по второму ревью).
        ours = lambda: [(name, deleted, value, who) for name, deleted, value, who, _ in seen if who != KERNEL_IDENTITY]
        self.assertTrue(await self._drain(lambda: len(ours()) >= 4))
        await asyncio.sleep(0.05)
        self.assertEqual(ours(),
                         [('a', False, 1, 'writer'), ('a', False, 2, 'writer'), ('a', False, 3, 'writer'),
                          ('a', True, None, 'writer')])

    async def test_read_events_are_off_by_default_and_on_by_setting(self):
        """Вердикт архитектора (вопрос 8 отчёта 1.8): событие чтений `global_var_read_non_atomic` — по настройке."""
        quiet = self.make_globals_kernel()
        heard = []
        with as_module('auditor'):
            quiet.events.kernel_subscribe_atomic('global_var_read_non_atomic', heard.append, FORM_SYNC)
        act(quiet, 'global.var.set', 'r', 1)
        changed = []
        with as_module('auditor'):
            quiet.events.kernel_subscribe_atomic(CHANGED, changed.append, FORM_SYNC)
        act(quiet, 'global.var.get', 'r')
        act(quiet, 'global.var.set', 'r', 2)
        self.assertTrue(await self._drain(lambda: changed), 'сток прошёл после чтения')
        self.assertEqual(heard, [], 'по умолчанию событий чтения нет')
        quiet.shutdown()
        loud = self.make_globals_kernel(globals_read_events=True)
        heard = []
        with as_module('auditor'):
            loud.events.kernel_subscribe_atomic('global_var_read_non_atomic', heard.append, FORM_SYNC)
        act(loud, 'global.var.set', 'r', 1)
        with as_module('reader'):
            act(loud, 'global.var.get', 'R')
            act(loud, 'global.var.read_batch', ('r', 'missing'))
            act(loud, 'global.var.keys')
        self.assertTrue(await self._drain(lambda: len(heard) >= 3))
        self.assertEqual([(p.act, p.names, p.initiator) for p in heard],
                         [('global.var.get', ('r',), 'reader'), ('global.var.read_batch', ('r', 'missing'), 'reader'),
                          ('global.var.keys', (), 'reader')])

    async def test_kernel_initiated_change_names_the_kernel_identity(self):
        """Второе ревью, S-07 + вердикт: инициатор — одна сущность «кто»; у ядра это `KERNEL_IDENTITY`, а кадр
        задачи при этом модуля не несёт."""
        kernel = self.make_globals_kernel()
        seen = {}
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic(
                CHANGED, lambda payload: seen.__setitem__(payload.name, payload.initiator), FORM_SYNC)
        kernel.globals.kernel_global_set_atomic('k', 1)
        with as_module('writer'):
            act(kernel, 'global.var.set', 'w', 1)
        self.assertTrue(await self._drain(lambda: {'k', 'w'} <= set(seen)))
        self.assertEqual((seen['k'], seen['w']), (KERNEL_IDENTITY, 'writer'))

    async def test_mirroring_is_a_separate_task_one_wave_per_change(self):
        """Зеркалирование — задача стока после акта (каталог событий, строка 12); с захода 1.14 — волна рассылки
        `global_var_changed` на каждое изменение (ТЗ 1.14 §1 п.16; волны в другие миры — `tests/contract/kernel/
        process_rooms/test_globals_waves.py`)."""
        from kernel.channels import BROADCAST_ARRIVED
        from kernel.globals import MIRROR_WAVE
        kernel = self.make_globals_kernel()
        waves = []
        with as_module('observer'):
            kernel.events.kernel_subscribe_atomic(
                BROADCAST_ARRIVED, lambda p: waves.append(p.payload['name']) if p.kind == MIRROR_WAVE else None,
                FORM_SYNC)
        for i in range(10):
            act(kernel, 'global.var.set', f'm{i}', i)
        self.assertEqual(waves, [], 'тело акта волн не рождает — их рождает сток')
        self.assertTrue(await self._drain(lambda: len(waves) >= 10))
        await asyncio.sleep(0.05)
        self.assertEqual(waves, [f'm{i}' for i in range(10)])
