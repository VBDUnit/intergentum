# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейт канона: Правило 3 — вечного ожидания не существует (арх 006 §2; навык §3, §10 п.1, п.12, п.14).

Каждый тест — предложение канона: `acquire` без `sanity` — ошибка типа; `sanity` = «нет» — диагностируемая
ошибка не позже одного кванта с именем примитива, временем, числом квантов и держателем; Slim — `spin`
из сборки; поточный примитив из корутины в потоке лупа — ошибка этажей.
"""
import sys

from sync import settings as sync_settings
from sync.errors import FloorViolationError, WaitExhaustedError
from sync.locks import Lock, Monitor, ReadWriteLock, RLock, Semaphore
from sync.signals import AutoResetEvent, ManualResetEvent
from sync.threads import run_blocking, spawn_thread
from tests._support import world
from tests.contract.sync._support import QUANTUM, SyncAsyncContractCase, SyncContractCase, deadline_sanity


def _hold_in_other_thread(lock, released):
    """Захватить замок в чужом потоке и держать, пока тест не отпустит `released`."""
    started = ManualResetEvent(name='held-by-other')

    def body():
        lock.acquire(deadline_sanity(), QUANTUM)
        started.set()
        released.wait(deadline_sanity(), QUANTUM)
        lock.release()

    handle = spawn_thread(body, sanity=deadline_sanity(), name='holder')
    started.wait(deadline_sanity(), QUANTUM)
    return handle


class AcquireRequiresSanityTest(SyncContractCase):
    """У ожидания нет умолчания для `sanity` (навык §3: обязательный параметр без значения по умолчанию)."""

    def test_acquire_without_sanity_is_a_type_error(self):
        """`acquire()` без `sanity` — `TypeError`, у каждого ожидающего примитива поточного этажа."""
        cases = (
            Lock(name='l').acquire, RLock(name='r').acquire, Monitor(name='m').acquire,
            Semaphore(1, name='s').acquire, ManualResetEvent(name='mre').wait,
            AutoResetEvent(name='are').wait,
            ReadWriteLock(name='rw').acquire_read, ReadWriteLock(name='rw').acquire_write,
        )
        for method in cases:
            with self.subTest(method=method.__qualname__):
                with self.assertRaises(TypeError):
                    method()

    def test_sanity_must_be_callable(self):
        """`sanity=None` или не-вызываемое — `TypeError`: «мне нечего проверять» не существует."""
        with self.assertRaises(TypeError):
            Lock(name='l').acquire(None)
        with self.assertRaises(TypeError):
            Lock(name='l').acquire(True, QUANTUM)


class SanitySaysNoTest(SyncContractCase):
    """`sanity` = «нет» — диагностируемая ошибка ожидания не позже одного кванта."""

    def test_wait_exhausted_error_names_primitive_time_quanta_and_holder(self):
        """Текст ошибки: имя примитива, суммарное время, число квантов, держатель (арх 006 §6)."""
        lock = Lock(name='contract-lock')
        released = ManualResetEvent(name='release')
        holder = _hold_in_other_thread(lock, released)
        try:
            started = world.monotonic()
            with self.assertRaises(WaitExhaustedError) as caught:
                lock.acquire(lambda: False, QUANTUM)
            elapsed = world.monotonic() - started
            # Не позже одного кванта: щедро — три кванта на планировщик ОС, но не «когда-нибудь».
            self.assertLess(elapsed, QUANTUM * 3 + 0.05)
            text = str(caught.exception)
            self.assertIn('contract-lock', text)
            self.assertIn('holder', text, 'держатель — поток holder — обязан быть назван')
            self.assertEqual(caught.exception.primitive_name, 'contract-lock')
            self.assertEqual(caught.exception.quanta, 1)
            self.assertGreaterEqual(caught.exception.elapsed, 0.0)
            self.assertIn('holder', str(caught.exception.holder))
        finally:
            released.set()
            holder.join(deadline_sanity(), QUANTUM)

    def test_sanity_is_consulted_once_per_quantum(self):
        """Предикат зовётся после каждого неудачного кванта: «жди» → следующий квант, «нет» → ошибка."""
        lock = Lock(name='counted')
        released = ManualResetEvent(name='release')
        holder = _hold_in_other_thread(lock, released)
        calls = []

        def sanity():
            calls.append(1)
            return len(calls) < 3

        try:
            with self.assertRaises(WaitExhaustedError) as caught:
                lock.acquire(sanity, QUANTUM)
            self.assertEqual(len(calls), 3)
            self.assertEqual(caught.exception.quanta, 3)
        finally:
            released.set()
            holder.join(deadline_sanity(), QUANTUM)

    def test_free_lock_does_not_consult_sanity(self):
        """Свободный замок берётся сразу — `sanity` не вызывается вовсе (нет кванта — нет проверки)."""
        lock = Lock(name='free')
        calls = []
        lock.acquire(lambda: calls.append(1) or False, QUANTUM)
        lock.release()
        self.assertEqual(calls, [])

    def test_try_acquire_never_waits(self):
        """`try_acquire()` — мгновенная попытка без ожидания и без `sanity`, есть у всех."""
        lock = Lock(name='try')
        released = ManualResetEvent(name='release')
        holder = _hold_in_other_thread(lock, released)
        try:
            started = world.monotonic()
            self.assertFalse(lock.try_acquire())
            self.assertLess(world.monotonic() - started, QUANTUM)
        finally:
            released.set()
            holder.join(deadline_sanity(), QUANTUM)
        self.assertTrue(lock.try_acquire())
        lock.release()


class SlimSpinTest(SyncContractCase):
    """Slim по построению: `spin` — из сборки (арх 006 §3; навык §4)."""

    def test_default_spin_follows_the_build(self):
        """На GIL-сборке `spin == 0`; на free-threaded — `> 0`; читается через `getattr` с дефолтом «GIL есть»."""
        gil = getattr(sys, '_is_gil_enabled', lambda: True)()
        spin = sync_settings.SyncSettings().spin
        if gil:
            self.assertEqual(spin, 0)
        else:
            self.assertGreater(spin, 0)
        self.assertEqual(Lock(name='l').spin, spin)

    def test_explicit_spin_overrides_the_default(self):
        """Явный `spin` у примитива перекрывает настройку слоя."""
        self.assertEqual(Lock(name='l', spin=7).spin, 7)
        self.assertEqual(ManualResetEvent(name='e', spin=3).spin, 3)


class FloorRuleTest(SyncAsyncContractCase):
    """Железное правило этажей (арх 006 §3): поточный `wait()` из корутины в потоке лупа — ошибка."""

    async def test_blocking_wait_from_loop_thread_is_a_floor_violation(self):
        """Блокирующее ожидание поточного примитива в потоке event loop — `FloorViolationError`, не фриз."""
        lock = Lock(name='floor')
        released = ManualResetEvent(name='release')
        started = ManualResetEvent(name='held-by-other')

        def body():
            lock.acquire(deadline_sanity(), QUANTUM)
            started.set()
            released.wait(deadline_sanity(), QUANTUM)
            lock.release()

        holder = spawn_thread(body, sanity=deadline_sanity(), name='holder')
        # Ждать поточное событие из корутины нельзя — ждём его в потоке пула, как и положено.
        await run_blocking(started.wait, deadline_sanity(), QUANTUM, sanity=deadline_sanity(), quantum=QUANTUM)
        try:
            with self.assertRaises(FloorViolationError):
                lock.acquire(deadline_sanity(), QUANTUM)
            event = ManualResetEvent(name='floor-event')
            with self.assertRaises(FloorViolationError):
                event.wait(deadline_sanity(), QUANTUM)
        finally:
            released.set()
            await holder.result_async(deadline_sanity(), QUANTUM)

    async def test_non_blocking_use_from_loop_thread_is_fine(self):
        """Свободный замок из корутины берётся без ожидания — это не блокировка, коллекции так и живут."""
        lock = Lock(name='free-in-loop')
        lock.acquire(deadline_sanity(), QUANTUM)
        lock.release()
