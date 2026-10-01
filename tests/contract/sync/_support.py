# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общая опора contract-тестов слоя `sync/`.

Правила `general-coding` §13.3-2: тесты не спят реального времени — ожидания идут примитивами слоя с
малым квантом и `sanity` по событию или дедлайну теста; отладочный режим слоя — `verbose`.
"""
import time

from sync import settings as sync_settings
from sync.base import SpinWait
from tests.base import FmaosAsyncTestCase, FmaosTestCase

#: Квант ожидания в тестах: 5 мс — достаточно мал, чтобы ошибка «не позже одного кванта» была видна
#: миллисекундами, и достаточно велик, чтобы не превращать ожидание в spin на медленной машине CI.
QUANTUM = 0.005
#: Квант для тестов с тысячей потоков — см. `_configure_mass`.
MASS_QUANTUM = 0.1
#: Потолок любого ожидания в тесте: 20 с — на порядок больше самого долгого честного ожидания
#: (спавн процесса ~1 с), но конечный: зависший тест обязан упасть с диагнозом, а не висеть в CI.
DEADLINE = 20.0


def deadline_sanity(seconds=DEADLINE):
    """`sanity` теста: ожидание осмысленно, пока не вышел дедлайн (не «вечно»)."""
    stop_at = time.monotonic() + seconds
    return lambda: time.monotonic() < stop_at


def die_holding(test, acquire, fillers=0):
    """Захватить примитив в чужом потоке и выйти из потока, не отпуская его (мёртвый держатель).

    `fillers` — потоков-прокладок после смерти держателя: ОС отдаёт идентификатор мёртвого потока следующему
    рождённому, и ожидающий с тем же идентификатором выглядел бы для реентерабельного замка его хозяином.
    """
    from sync.signals import ManualResetEvent
    from sync.threads import spawn_thread
    held = ManualResetEvent(name='held-and-dying')

    def body():
        acquire(deadline_sanity(), QUANTUM)
        held.set()

    handle = spawn_thread(body, sanity=deadline_sanity(), name='dying-holder')
    held.wait(deadline_sanity(), QUANTUM)
    handle.join(deadline_sanity(), QUANTUM)
    if fillers:
        release = ManualResetEvent(name='release-fillers')
        threads = [spawn_thread(lambda: release.wait(deadline_sanity(), QUANTUM), sanity=deadline_sanity(),
                                name=f'filler-{i}') for i in range(fillers)]
        test.addCleanup(lambda: [f.join(deadline_sanity(), QUANTUM) for f in threads])
        test.addCleanup(release.set)
    return handle


def expect_exhausted(test, action, ceiling=1.0):
    """Действие в своём потоке обязано упасть `WaitExhaustedError` не позже `ceiling` секунд: при константном
    `sanity` оно висело бы вечно, и тест обязан это увидеть, а не повиснуть вместе с ним."""
    from sync.errors import WaitExhaustedError
    from sync.threads import spawn_thread
    outcome = []

    def body():
        try:
            action()
            outcome.append(None)
        except Exception as error:           # любая ошибка — в вердикт теста, не в молчание потока
            outcome.append(error)

    handle = spawn_thread(body, sanity=deadline_sanity(), name='waiter')
    test.assertTrue(wait_until(handle.is_done, ceiling), 'ожидающий не получил ошибку за потолок: sanity — константа')
    test.assertIsInstance(outcome[0], WaitExhaustedError, repr(outcome))


def wait_until(predicate, seconds=DEADLINE):
    """Дождаться истинности предиката лестницей `SpinWait` (без сна на фиксированное время).

    Возвращает `True`, если дождались, `False` — если вышел дедлайн; ассерт делает вызывающий.
    """
    spin = SpinWait()
    stop_at = time.monotonic() + seconds
    while not predicate():
        if time.monotonic() >= stop_at:
            return False
        spin.spin_once()
    return True


class _SyncSettingsMixin:
    """Настройки слоя на время теста: `verbose`, малый квант; после теста — прежние."""

    def _configure_sync(self):
        self._saved_settings = sync_settings.current()
        sync_settings.configure(sync_settings.SyncSettings(
            debug=sync_settings.DEBUG_VERBOSE, quantum=QUANTUM, heavy_quantum=QUANTUM))
        self.addCleanup(sync_settings.configure, self._saved_settings)


    def _configure_mass(self):
        """Для стресса с тысячей потоков (слой `soak`, под `--slow`): квант слоя 100 мс — при массе ожидающих квант в 5 мс даёт шторм
        пробуждений (каждый ожидающий просыпается 200 раз в секунду), см. канон `006` §2 по вердикту
        ревизии 1.1, вопрос 14; на свободно-поточной сборке шторм настоящий, а не сериализованный GIL."""
        sync_settings.configure(sync_settings.SyncSettings(
            debug=sync_settings.DEBUG_VERBOSE, quantum=MASS_QUANTUM, heavy_quantum=MASS_QUANTUM))


class SyncContractCase(_SyncSettingsMixin, FmaosTestCase):
    def setUp(self):
        super().setUp()
        self._configure_sync()


class SyncAsyncContractCase(_SyncSettingsMixin, FmaosAsyncTestCase):
    def setUp(self):
        super().setUp()
        self._configure_sync()
