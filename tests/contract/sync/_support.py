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
