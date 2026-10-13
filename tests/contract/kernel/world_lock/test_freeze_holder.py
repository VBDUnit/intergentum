# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 1.15а п.4, 6, 7 (040 §5б поточная тропа; записка §1.2, §1.5): «замри» берёт замок потоком-держателем,
«залочился» несёт число дочерних миров, «делай X» исполняет держатель, «отомри» отпускает, без «отомри» — самоотпуск;
читатель канала при замершем мире не блокирован; чужой токен — тишина."""

from kernel.entities.activity import AgentActivityParams
from sync.threads import spawn_thread
from tests._support.messages import token_bytes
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
        self.assertFalse([u for u in source.units(0.2) if is_lock_request(u, WAVE_FREEZE)], 'источнику не возвращается')
        name, _held = kernel.lock.current_operation()
        self.assertEqual(name, HOLD, 'замок держит операция держателя')
        probe = self._atomic_from_thread(kernel)
        self.assertFalse(wait_until(lambda: probe.is_done(), 0.3), 'атомарная операция ждёт: мир стоит')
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
        self.assertFalse(wait_until(lambda: creation.is_done(), 0.3), 'создание комнаты ждёт: мир стоит')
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
