# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 2.6 (X-12, П-2; вердикт 3.7): гашение талона — одна операция словаря: из одновременных гашений
объект получает ровно одно; повторное гашение своего талона — тихий успех, чужого или неизвестного — ошибка."""
import itertools

from kernel.acts import TalonError
from kernel.acts.quarantine import QuarantineStore
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests.base import FmaosTestCase
from tests._support.frames import as_module
from tests.contract.sync._support import deadline_sanity

#: Потоков, гасящих один талон разом.
THREADS = 16


def _store():
    counter = itertools.count(1992)
    return QuarantineStore('tester', lambda count: next(counter).to_bytes(count, 'big'))


class TalonRevokeTest(FmaosTestCase):
    def test_sixteen_threads_revoke_one_talon_and_exactly_one_gets_the_object(self):
        store = _store()
        with as_module('tester'):
            talon = store.issue_talon('поток 0905')
        gate = ManualResetEvent('talon-gate')
        results = []

        def revoke():
            gate.wait(deadline_sanity())
            with as_module('tester'):
                results.append(store.try_revoke_talon(talon))
        handles = [spawn_thread(revoke, sanity=deadline_sanity(), name=f'revoker-{index}') for index in range(THREADS)]
        gate.set()
        for handle in handles:
            handle.result(deadline_sanity())
        self.assertEqual(sorted(results, key=lambda r: not r[0]),
                         [(True, 'поток 0905')] + [(False, None)] * (THREADS - 1))
        self.assertEqual(store.talon_count(), 0)

    def test_repeat_of_own_is_quiet_foreign_and_unknown_are_loud(self):
        store = _store()
        with as_module('tester'):
            talon = store.issue_talon('объект')
        with as_module('stranger'), self.assertRaises(TalonError):
            store.try_revoke_talon(talon)                     # чужой — громко, талон цел
        with as_module('tester'):
            self.assertEqual(store.by_talon(talon), 'объект', 'чужое гашение талон не тронуло')
            self.assertEqual(store.try_revoke_talon(talon), (True, 'объект'))
            self.assertEqual(store.try_revoke_talon(talon), (False, None), 'повтор своего — тихо')
            with self.assertRaises(TalonError):
                store.revoke_talon(talon)                     # строгая форма — ошибка
            with self.assertRaises(TalonError):
                store.try_revoke_talon('f' * 32)              # неизвестный — громко
        with as_module('stranger'), self.assertRaises(TalonError):
            store.try_revoke_talon(talon)                     # погашенный чужим владельцем — не «тихий успех» для чужого
