# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проверка «держатель жив» не принимает сменившегося держателя за мёртвого (находка 3.13t отчёта 1.15з; пакет
захода 1.16, вердикт 9).

Проверка читает ссылку на поток-держатель, а затем спрашивает его живость. В этом окне держатель успевает отпустить
замок и завершиться, а замок уже берёт другой, живой поток: проверка видела мёртвый поток и отвечала «ждать нечего»
— ожидание падало с ошибкой, называвшей держателем живой поток. Окно здесь воспроизводится детерминированно:
поток-подставка в момент вопроса о живости передаёт замок живому потоку и отвечает «мёртв».

Настоящая смерть держателя (умер, не отпустив) по-прежнему видна: мёртвый поток отпустить замок не может."""
import threading

from sync.base import holders_alive_sanity
from sync.locks import Lock, ReadWriteLock, RLock
from tests.contract.sync._support import SyncContractCase, die_holding


class _HandingOverThread:
    """Подставка держателя: на вопрос о живости отдаёт замок живому потоку (как держатель, отпустивший замок и
    умерший, пока проверка шла от чтения ссылки к вопросу) и отвечает «мёртв»."""

    def __init__(self, hand_over):
        self._hand_over = hand_over

    def is_alive(self):
        self._hand_over()
        return False


class HolderHandOverTest(SyncContractCase):
    def _assert_alive_after_hand_over(self, lock, install):
        install(_HandingOverThread(lambda: install(threading.current_thread())))
        self.assertTrue(holders_alive_sanity(lock)(),
                        'держатель сменился на живой поток — ждать есть чего, «мёртв» — ложь')

    def test_lock(self):
        lock = Lock(name='hand-over')
        self._assert_alive_after_hand_over(lock, lambda thread: setattr(lock, '_owner_thread', thread))

    def test_rlock(self):
        lock = RLock(name='hand-over')
        self._assert_alive_after_hand_over(lock, lambda thread: setattr(lock, '_owner_thread', thread))

    def test_read_write_lock_writer(self):
        lock = ReadWriteLock(name='hand-over')
        self._assert_alive_after_hand_over(lock, lambda thread: setattr(lock, '_writer_thread', thread))

    def test_read_write_lock_reader(self):
        lock = ReadWriteLock(name='hand-over')
        readers = lock._reader_threads
        ident = 0x1992

        def install(thread):
            readers.clear()
            readers[ident if isinstance(thread, _HandingOverThread) else threading.get_ident()] = thread

        self._assert_alive_after_hand_over(lock, install)


class DeadHolderStillSeenTest(SyncContractCase):
    def test_lock(self):
        lock = Lock(name='dead-holder')
        die_holding(self, lock.acquire)
        self.assertFalse(holders_alive_sanity(lock)())

    def test_rlock(self):
        lock = RLock(name='dead-holder')
        die_holding(self, lock.acquire)
        self.assertFalse(holders_alive_sanity(lock)())

    def test_read_write_lock_writer(self):
        lock = ReadWriteLock(name='dead-holder')
        die_holding(self, lock.acquire_write)
        self.assertFalse(holders_alive_sanity(lock)())

    def test_read_write_lock_reader(self):
        lock = ReadWriteLock(name='dead-holder')
        die_holding(self, lock.acquire_read)
        self.assertFalse(holders_alive_sanity(lock)())
