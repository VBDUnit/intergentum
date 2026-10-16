# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Владение полулокальным именем — внутри записи хранилища (вердикт архитектора по вопросу 1 второго ревью, R-02):
ключ хранилища — область и голое имя (у локальных — ещё владелец, это его собственное пространство), владелец лежит в
записи рядом со значением; полное имя `*владелец/имя` — представление, не ключ. Отсюда инвариант «одно имя — один
владелец» держится одним захватом замка: ни арбитра, ни окна между двумя захватами."""
import threading

from kernel.entities.meta import (DOOR_DETACHED, AREA_GLOBAL, AREA_LOCAL, AREA_SEMILOCAL, OP_REPLACE_OWN, OP_SET, Meta,
                                  MetaAccessError, MetaKey, MetaMutation, MetaRecord)
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests.contract.kernel.data_units._support import UnitsContractCase, as_module
from tests.contract.sync._support import QUANTUM, deadline_sanity

THREADS_PER_OWNER = 8
ATTEMPTS = 300


def _semilocal_names(meta):
    return [key.full for key, _ in meta.all_pairs_raw() if key.area == AREA_SEMILOCAL]


class MetaRecordLayoutTest(UnitsContractCase):
    def test_storage_key_is_area_and_name_owner_lives_in_the_record(self):
        self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        with as_module('a'):
            meta.set(AREA_SEMILOCAL, 'flag', 1)
            meta.set(AREA_LOCAL, 'kitchen', 2)
            meta.set(AREA_GLOBAL, 'g', 3)
        stored = dict(meta._store.snapshot())          # тест смотрит на раскладку хранилища — это предмет контракта
        self.assertEqual(set(stored), {(AREA_SEMILOCAL, None, 'flag'), (AREA_LOCAL, 'a', 'kitchen'),
                                       (AREA_GLOBAL, None, 'g')}, 'ключ — область, пространство владельца, имя')
        self.assertEqual(stored[(AREA_SEMILOCAL, None, 'flag')], MetaRecord('a', 1), 'владелец — внутри записи')
        self.assertEqual(stored[(AREA_LOCAL, 'a', 'kitchen')], MetaRecord('a', 2))
        self.assertEqual(stored[(AREA_GLOBAL, None, 'g')], MetaRecord(None, 3), 'у глобального владельца нет')
        self.assertFalse(any(isinstance(key, str) for key in stored), 'строк-ключей и служебных записей нет')
        self.assertEqual(sorted(key.full for key, _ in meta.all_pairs_raw()), ['*a/flag', 'a/kitchen', 'g'],
                         'полное имя — представление для снимков и документов')

    def test_deleting_the_key_frees_the_name_and_the_next_writer_owns_it(self):
        self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        with as_module('a'):
            meta.set(AREA_SEMILOCAL, 'flag', 1)
        with as_module('b'):
            with self.assertRaises(MetaAccessError):
                meta.set(AREA_SEMILOCAL, 'flag', 2)
        with as_module('a'):
            self.assertEqual(meta.delete(AREA_SEMILOCAL, 'flag'), 1)
        with as_module('b'):
            meta.set(AREA_SEMILOCAL, 'flag', 2)
            self.assertEqual(meta.get(AREA_SEMILOCAL, 'flag'), 2)
        with as_module('a'):
            with self.assertRaises(MetaAccessError):
                meta.increment(AREA_SEMILOCAL, 'flag')
            self.assertEqual(meta.get(AREA_SEMILOCAL, 'flag'), 2, 'имя перешло к b целиком, вместе с записью')
        self.assertEqual(_semilocal_names(meta), ['*b/flag'])

    def test_mutation_carries_visible_names_not_storage_keys(self):
        self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        meta.apply_raw(MetaMutation(OP_SET, AREA_SEMILOCAL, 'flag', 'a', value=1))
        self.assertEqual(_semilocal_names(meta), ['*a/flag'])
        self.assertEqual(MetaMutation(OP_SET, AREA_SEMILOCAL, 'flag', 'a', value=1).description, 'set semilocal:flag')
        with self.assertRaises(MetaAccessError):
            meta.apply_raw(MetaMutation(OP_SET, AREA_SEMILOCAL, 'flag', 'b', value=2))
        meta.apply_raw(MetaMutation(OP_REPLACE_OWN, None, None, 'a',
                                    pairs=((MetaKey(AREA_SEMILOCAL, 'other', 'a'), 5),
                                           (MetaKey(AREA_GLOBAL, 'g', None), 6))))
        self.assertEqual(sorted(key.full for key, _ in meta.all_pairs_raw()), ['*a/other', 'g'])
        with self.assertRaises(MetaAccessError):
            meta.apply_raw(MetaMutation(OP_REPLACE_OWN, None, None, 'b',
                                        pairs=((MetaKey(AREA_SEMILOCAL, 'other', 'b'), 7),)))
        self.assertEqual(meta.get(AREA_SEMILOCAL, 'other'), 5, 'чужая замена содержимого не крадёт имя')


class MetaOwnershipRaceTest(UnitsContractCase):
    def _run_owners(self, meta, bodies):
        """`bodies` — `(владелец, функция(попытка) → None)`; все потоки стартуют по одним воротам."""
        gate = ManualResetEvent(name='owners-gate')
        failures = []

        def runner(owner, body):
            with as_module(owner):
                gate.wait(deadline_sanity(), QUANTUM)
                for attempt in range(ATTEMPTS):
                    try:
                        body(attempt)
                    except MetaAccessError:
                        continue
                    except Exception as error:                     # noqa: BLE001 — тест собирает любую чужую ошибку
                        failures.append(repr(error))
                        return
        threads = [spawn_thread(runner, sanity=deadline_sanity(), name=f'{owner}-{i}', args=(owner, body))
                   for owner, body in bodies for i in range(THREADS_PER_OWNER)]
        gate.set()
        for thread in threads:
            thread.result(deadline_sanity(), QUANTUM)
        self.assertEqual(failures, [])

    def test_new_name_goes_to_exactly_one_owner_under_race(self):
        self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        wins = {'a': 0, 'b': 0}
        counter_lock = threading.Lock()                        # оснастка теста: счётчик побед

        def writer(owner):
            def body(attempt):
                meta.set(AREA_SEMILOCAL, 'race', f'{owner}:{attempt}')
                with counter_lock:
                    wins[owner] += 1
            return body
        self._run_owners(meta, (('a', writer('a')), ('b', writer('b'))))
        holder = _semilocal_names(meta)
        self.assertEqual(len(holder), 1, f'имя — ровно у одного: {holder}')
        winner = holder[0][1]
        loser = 'b' if winner == 'a' else 'a'
        self.assertEqual(wins[winner], THREADS_PER_OWNER * ATTEMPTS, 'все записи победителя прошли')
        self.assertEqual(wins[loser], 0, 'проигравший не записал ни разу — ни рядом под своим префиксом, ни поверх')

    def test_owner_releasing_and_retaking_the_name_never_shares_it(self):
        """Владелец `a` в нескольких потоках ставит и снимает ключ, `b` пытается занять имя: в любой момент имя у одного;
        как только `b` занял — все дальнейшие записи `a` отвергаются, пока `b` держит."""
        self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        taken_by_b = ManualResetEvent(name='taken-by-b')
        a_wrote_after_b = []
        observed = []

        def a_body(attempt):
            # Флаг смотрится ДО записи: все потоки `a` — один владелец, и соседний поток `a` может снять ключ, только
            # что поставленный этим, после чего `b` займёт имя и взведёт флаг. Флаг, увиденный ПОСЛЕ успешной записи,
            # ничего не доказывает — запись могла состояться раньше захвата `b`. Флаг, увиденный ДО записи, означает:
            # `b` уже держит имя (его запись предшествует взводу флага), и запись `a` обязана быть отвергнута.
            b_holds = taken_by_b.is_set()
            meta.set(AREA_SEMILOCAL, 'n', attempt)
            if b_holds:
                a_wrote_after_b.append(attempt)
            meta.try_delete(AREA_SEMILOCAL, 'n')

        def b_body(attempt):
            if taken_by_b.is_set():
                return
            meta.set(AREA_SEMILOCAL, 'n', 'b')
            taken_by_b.set()

        def watcher(attempt):
            names = _semilocal_names(meta)
            if len(names) > 1:
                observed.append(tuple(names))
        self._run_owners(meta, (('a', a_body), ('b', b_body), ('w', watcher)))
        self.assertEqual(observed, [], 'двух записей одного имени не бывает ни в один момент')
        names = _semilocal_names(meta)
        if taken_by_b.is_set():
            self.assertEqual(names, ['*b/n'], 'b занял имя — оно у него до его собственного удаления')
            self.assertEqual(a_wrote_after_b, [], 'после захвата имени b записи a отвергались')
        else:
            self.assertLessEqual(len(names), 1)
