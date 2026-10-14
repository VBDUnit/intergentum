# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 1.15а п.4, 6, 7 (040 §5б поточная тропа; записка §1.2, §1.5): «замри» берёт замок потоком-держателем,
«залочился» несёт число дочерних миров, «делай X» исполняет держатель, «отомри» отпускает, без «отомри» — самоотпуск;
читатель канала при замершем мире не блокирован; чужой токен — тишина."""

import threading

from kernel.entities.activity import AgentActivityParams
from sync.threads import spawn_thread
from tests._support.messages import token_bytes
from tests._support.waiting import SILENCE
from tests.contract.kernel.world_lock._support import (WAVE_DO, WAVE_DONE, WAVE_EXPIRED, WAVE_FREEZE, WAVE_FROZEN,
                                                       WAVE_THAW, WAVE_THAWED, Peer, Wave, WorldLockContractCase,
                                                       as_module, is_lock_request, token_bytes, wait_until, wave)
from tests.contract.sync._support import deadline_sanity

HOLD = 'world_lock.freeze'


class FreezeHolderTest(WorldLockContractCase):
    """Синхронные тесты: цикла событий нет, поэтому замок держит только поток-держатель, а проверки идут из других
    потоков (`spawn_thread`) — как и в живой системе, где цикл в это время стоит."""

    def _frozen_kernel(self, children=2, self_release=1.0):
        """Ядро с одной комнатой (создана до заморозки), `children` дочерних миров и источником «замри»."""
        kernel, _ = self.make_lock_kernel()
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_agent_room_atomic(None, AgentActivityParams())
        peers = [self.world(kernel, name)[1] for name in 'abc'[:children]]
        _c, source = self.world(kernel, 'source')
        token = token_bytes()
        source.send_object(wave(WAVE_FREEZE, token=token, self_release=self_release))
        frozen = self.wave_from(source, WAVE_FROZEN)
        self.assertIsNotNone(frozen, 'мир замер и доложил')
        return kernel, room_id, peers, source, token, frozen.value.payload

    @staticmethod
    def _atomic_from_thread(kernel):
        """Атомарная операция из чужого потока: при замершем мире ждёт по Правилу 3, после «отомри» проходит."""
        return spawn_thread(lambda: kernel.activities.kernel_activity_exists_atomic(None), sanity=deadline_sanity(),
                            name='probe')

    def test_freeze_takes_the_lock_in_a_holder_thread_and_reports_children_it_forwarded_to(self):
        kernel, _room, peers, source, token, payload = self._frozen_kernel(children=2)
        self.assertEqual(payload['token'], token)
        self.assertEqual(payload['children'], 2, 'доложено ровно столько миров, скольким переслано «замри»')
        self.assertEqual(payload['world'], list(kernel.world_lock.world_identity))
        for peer in peers:
            relayed = self.wave_from(peer, WAVE_FREEZE)
            self.assertIsNotNone(relayed, '«замри» переслал держатель каждому дочернему миру')
            self.assertEqual(relayed.value.payload['token'], token)
        self.assertFalse([u for u in source.units(SILENCE) if is_lock_request(u, WAVE_FREEZE)], 'источнику не возвращается')
        name, _held = kernel.lock.current_operation()
        self.assertEqual(name, HOLD, 'замок держит операция держателя')
        probe = self._atomic_from_thread(kernel)
        self.assertFalse(wait_until(lambda: probe.is_done(), SILENCE), 'атомарная операция ждёт: мир стоит')
        source.send_object(wave(WAVE_THAW, token=token))
        thawed = self.wave_from(source, WAVE_THAWED)
        self.assertEqual(thawed.value.payload['token'], token)
        self.assertTrue(wait_until(lambda: probe.is_done()), 'после «отомри» операция прошла')
        self.assertIsNone(kernel.lock.current_operation())
        self.assert_no_warnings(kernel)

    def test_do_is_executed_by_the_holder_under_the_lock_and_answered_with_done(self):
        kernel, room_id, _peers, source, token, _ = self._frozen_kernel(children=0)
        source.send_object(wave(WAVE_DO, token=token, operation='activities.exists_many',
                                arguments=[room_id.value, 'act_nothing_0000']))
        done = self.wave_from(source, WAVE_DONE)
        self.assertIsNotNone(done, 'держатель исполнил операцию и ответил')
        self.assertEqual(done.value.payload['token'], token)
        self.assertEqual(done.value.payload['result'], {room_id.value: True, 'act_nothing_0000': False})
        self.assertEqual(kernel.lock.current_operation()[0], HOLD, 'после X замок всё ещё у держателя')
        source.send_object(wave(WAVE_THAW, token=token))
        self.assertIsNotNone(self.wave_from(source, WAVE_THAWED))
        self.assert_no_warnings(kernel)

    def test_unknown_operation_is_answered_with_an_error_not_executed(self):
        kernel, _room, _peers, source, token, _ = self._frozen_kernel(children=0)
        source.send_object(wave(WAVE_DO, token=token, operation='activities.no_such_operation', arguments=[]))
        done = self.wave_from(source, WAVE_DONE)
        self.assertIn('no_such_operation', done.value.payload['error'])
        self.assertNotIn('result', done.value.payload)
        source.send_object(wave(WAVE_THAW, token=token))
        self.assertIsNotNone(self.wave_from(source, WAVE_THAWED))
        self.assertTrue(self.notifications(kernel, 'world_lock.unknown_operation', 'WARNING'))

    def test_without_thaw_the_holder_releases_itself_after_the_duration_loudly(self):
        kernel, _room, _peers, source, token, _ = self._frozen_kernel(children=0, self_release=0.3)
        probe = self._atomic_from_thread(kernel)
        expired = self.wave_from(source, WAVE_EXPIRED, 3.0)
        self.assertIsNotNone(expired, 'самоотпуск доложен вверх')
        self.assertEqual(expired.value.payload['token'], token)
        self.assertTrue(wait_until(lambda: probe.is_done()), 'замок отпущен')
        self.assertEqual(len(self.notifications(kernel, 'world_lock.self_released', 'WARNING')), 1)

    def test_foreign_token_is_ignored_and_a_second_freeze_is_refused_loudly(self):
        kernel, _room, _peers, source, token, _ = self._frozen_kernel(children=0)
        other = token_bytes()
        source.send_object(wave(WAVE_THAW, token=other))
        source.send_object(wave(WAVE_DO, token=other, operation='activities.exists_many', arguments=[]))
        for kind in (WAVE_THAWED, WAVE_DONE):               # 1.15е §2.7: незамерший этим токеном мир отвечает сразу ошибкой
            answer = self.wave_from(source, kind, token=other)
            self.assertIn('NotFrozenError', answer.value.payload['error'], 'чужой токен — честный отказ, замок на месте')
        self.assertEqual(kernel.lock.current_operation()[0], HOLD)
        source.send_object(wave(WAVE_FREEZE, token=other, self_release=1.0))
        refused = self.wave_from(source, WAVE_FROZEN, token=other)   # 1.15е: отказ — ответом с ошибкой, не молчанием
        self.assertIn('error', refused.value.payload, 'второго «залочился» нет — честный отказ')
        self.assertTrue(wait_until(lambda: self.notifications(kernel, 'world_lock.double_freeze', 'WARNING')))
        source.send_object(wave(WAVE_THAW, token=token))
        self.assertIsNotNone(self.wave_from(source, WAVE_THAWED))

    def test_a_room_started_during_the_freeze_is_born_after_thaw_and_is_not_in_the_census(self):
        """ТЗ §1 п.24: пока замок у держателя, процессную комнату не создать — создание ждёт «отомри» и в доложенное
        число миров не попадает."""
        kernel, _room, _peers, source, token, payload = self._frozen_kernel(children=1)
        self.assertEqual(payload['children'], 1)

        def create():                                   # создание любой комнаты — атомарная операция под замком
            with as_module('tester'):
                return kernel.activities.kernel_create_agent_room_atomic(None, AgentActivityParams())
        creation = spawn_thread(create, sanity=deadline_sanity(), name='late_room')
        self.assertFalse(wait_until(lambda: creation.is_done(), SILENCE), 'создание комнаты ждёт: мир стоит')
        self.assertEqual(kernel.lock.current_operation()[0], HOLD)
        source.send_object(wave(WAVE_THAW, token=token))
        self.assertIsNotNone(self.wave_from(source, WAVE_THAWED))
        self.assertTrue(wait_until(lambda: creation.is_done()), 'после «отомри» комната создана')
        self.assertIsNotNone(creation.result(deadline_sanity()))
        self.assertEqual(len(kernel.channels.world_channels()), 2, 'каналов миров столько же, сколько доложено + источник')

    def test_reader_thread_relays_ordinary_waves_while_the_world_is_frozen(self):
        """Читатель канала замок ядра не берёт (записка §1.2): волна, пришедшая в замерший мир, пересылается сразу."""
        kernel, _room, peers, source, token, _ = self._frozen_kernel(children=1)
        self.wave_from(peers[0], WAVE_FREEZE)
        source.send_object(Wave(token_bytes(), 'test.during_freeze', {'k': 1}))
        relayed = self.wave_from(peers[0], 'test.during_freeze', 1.0)
        self.assertIsNotNone(relayed, 'переслана, пока мир стоит')
        self.assertEqual(kernel.lock.current_operation()[0], HOLD, 'и мир всё ещё стоит')
        source.send_object(wave(WAVE_THAW, token=token))
        self.assertIsNotNone(self.wave_from(source, WAVE_THAWED))


class HolderAcquisitionTest(WorldLockContractCase):
    """ТЗ 1.15ж, пакет 1.15 (WL-02, WL-05, WL-09): держатель, не взявший замок, детям «замри» не пересылает и отвечает
    честным отказом; «отомри», пришедшее раньше захвата, и длительность от момента приёма снимают ожидание захвата;
    два «замри» из двух потоков — один держатель; недоставленный «отмер» — WARNING."""

    def _busy_kernel(self, children=1):
        """Ядро с замком, занятым чужим потоком (долгая операция), дочерними мирами и источником «замри»."""
        kernel, _ = self.make_lock_kernel()
        peers = [self.world(kernel, name)[1] for name in 'ab'[:children]]
        _c, source = self.world(kernel, 'source')
        release, taken = threading.Event(), threading.Event()

        def busy():
            with kernel.lock.held('test.busy_1992', deadline_sanity()):
                taken.set()
                release.wait(10.0)
        worker = spawn_thread(busy, sanity=deadline_sanity(), name='busy')
        self.assertTrue(taken.wait(5.0))
        self.addCleanup(release.set)
        return kernel, peers, source, release, worker

    def test_thaw_before_the_lock_is_taken_means_no_freeze_for_children_and_an_honest_refusal(self):
        kernel, peers, source, release, worker = self._busy_kernel()
        token = token_bytes()
        source.send_object(wave(WAVE_FREEZE, token=token, self_release=5.0))
        self.assertIsNone(self.wave_from(source, WAVE_FROZEN, SILENCE), 'замок занят — «залочился» нет')
        source.send_object(wave(WAVE_THAW, token=token))                # инициатор отменил, не дождавшись
        thawed = self.wave_from(source, WAVE_THAWED, 3.0)
        self.assertIn('NotFrozenError', thawed.value.payload['error'], 'незамерший мир честно отвечает на «отомри»')
        frozen = self.wave_from(source, WAVE_FROZEN, 3.0)
        self.assertIn('error', frozen.value.payload, 'на «замри» — отказ, не «залочился» задним числом')
        release.set()
        worker.result(deadline_sanity())
        self.assertFalse([u for u in peers[0].units(SILENCE) if is_lock_request(u, WAVE_FREEZE)],
                         'детям «замри» не переслано: мир так и не замер')
        self.assertTrue(wait_until(lambda: kernel.lock.current_operation() is None))
        self.assertEqual(self.notifications(kernel, 'world_lock.self_released', 'WARNING'), ())

    def test_the_duration_counts_from_receipt_so_a_long_busy_lock_is_never_taken(self):
        kernel, peers, source, release, worker = self._busy_kernel()
        token = token_bytes()
        source.send_object(wave(WAVE_FREEZE, token=token, self_release=0.3))
        frozen = self.wave_from(source, WAVE_FROZEN, 3.0)
        self.assertIn('error', frozen.value.payload, 'длительность вышла до захвата — отказ')
        release.set()
        worker.result(deadline_sanity())
        self.assertFalse([u for u in peers[0].units(SILENCE) if is_lock_request(u, WAVE_FREEZE)])
        self.assertTrue(wait_until(lambda: kernel.lock.current_operation() is None))
        self.assertTrue(wait_until(lambda: self.notifications(kernel, 'world_lock.freeze_refused', 'WARNING')),
                        'отказ замереть — WARNING (оповещение рождается под замком, потому после его освобождения)')
        self.assertEqual(self.notifications(kernel, 'world_lock.self_released', 'WARNING'), ())
        self.assertIsNone(self.wave_from(source, WAVE_EXPIRED, SILENCE), '«отмер» — только у замиравшего мира')

    def test_two_freezes_from_two_channels_make_one_holder(self):
        kernel, _ = self.make_lock_kernel()
        _c1, first = self.world(kernel, 'first')
        _c2, second = self.world(kernel, 'second')
        for _round in range(10):
            tokens = (token_bytes(), token_bytes())
            first.send_object(wave(WAVE_FREEZE, token=tokens[0], self_release=2.0))
            second.send_object(wave(WAVE_FREEZE, token=tokens[1], self_release=2.0))
            replies = [self.wave_from(first, WAVE_FROZEN, 3.0, token=tokens[0]),
                       self.wave_from(second, WAVE_FROZEN, 3.0, token=tokens[1])]
            winners = [i for i, reply in enumerate(replies) if 'error' not in reply.value.payload]
            self.assertEqual(len(winners), 1, 'ровно один держатель на раунд')
            winner = winners[0]
            (first, second)[winner].send_object(wave(WAVE_THAW, token=tokens[winner]))
            self.assertIsNotNone(self.wave_from((first, second)[winner], WAVE_THAWED, 3.0, token=tokens[winner]))
            self.assertTrue(wait_until(lambda: kernel.lock.current_operation() is None))

    def test_an_undeliverable_expired_is_a_warning_not_a_dead_thread(self):
        kernel, _ = self.make_lock_kernel()
        _c, source = self.world(kernel, 'source')
        token = token_bytes()
        source.send_object(wave(WAVE_FREEZE, token=token, self_release=0.3))
        self.assertIsNotNone(self.wave_from(source, WAVE_FROZEN))
        source.close()                                                     # канал инициатора умер до «отмер»
        self.assertTrue(wait_until(lambda: self.notifications(kernel, 'world_lock.self_released', 'WARNING')))
        self.assertTrue(wait_until(lambda: kernel.lock.current_operation() is None))
        self.assertTrue(wait_until(lambda: self.notifications(kernel, 'world_lock.expired_undelivered', 'WARNING')),
                        'недоставленный «отмер» — WARNING, не молчание')
