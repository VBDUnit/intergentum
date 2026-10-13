# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 1.15а п.4, 5, 7, 10 (040 §5б; записка §1.6–1.7): инициатор под своим замком — четыре такта по дереву;
неответивший мир — отмена с «отомри» и `world_lock.aborted`; подтверждение чужой волны не засчитано; первый носитель
`kernel_check_activities_exist_long_atomic` — локально без токена, по дереву с токеном."""
from kernel.entities.activity import AgentActivityParams
from kernel.world_lock import WorldLockAbortedError
from sync.threads import spawn_thread
from tests.contract.kernel.world_lock._support import (LOCK_SETTINGS, QUEUE_TIMEOUT, WAVE_DO, WAVE_DONE, WAVE_FREEZE,
                                                       WAVE_FROZEN, WAVE_THAW, WAVE_THAWED, WorldLockContractCase,
                                                       as_module, is_lock_request, token_bytes, wait_until, wave)
from tests.contract.sync._support import deadline_sanity


class ExecutivePhaseTest(WorldLockContractCase):
    """Синхронно: исполнительная фаза блокирует поток вызывающего (мир стоит), поэтому носитель запускается в
    отдельном потоке, а дочерние миры изображает тест через собеседников."""

    def _kernel_with_room(self):
        kernel, _ = self.make_lock_kernel()
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_agent_room_atomic(None, AgentActivityParams())
        return kernel, room_id

    def _run_check(self, kernel, ids, token):
        def body():
            with as_module('tester'):
                return kernel.world_lock.kernel_check_activities_exist_long_atomic(ids, grant_token=token)
        return spawn_thread(body, sanity=deadline_sanity(), name='carrier')

    def _grant(self, kernel):
        import asyncio
        with as_module('tester'):
            return asyncio.run(kernel.world_lock.kernel_world_lock_acquire_async(QUEUE_TIMEOUT))

    def test_without_a_token_the_check_is_local_under_the_process_lock(self):
        kernel, room_id = self._kernel_with_room()
        _a, peer_a = self.world(kernel, 'a')
        with as_module('tester'):
            result = kernel.world_lock.kernel_check_activities_exist_long_atomic((room_id, 'act_none_0001'))
        self.assertEqual(result, {room_id: True, 'act_none_0001': False})
        self.assertFalse([u for u in peer_a.units(0.2) if is_lock_request(u)], 'без токена запросов лока нет')

    def test_four_tacts_across_two_children_and_results_are_merged(self):
        kernel, room_id = self._kernel_with_room()
        _a, peer_a = self.world(kernel, 'a')
        _b, peer_b = self.world(kernel, 'b')
        token = self._grant(kernel)
        carrier = self._run_check(kernel, (room_id, 'act_far_0002'), token)
        for peer, name in ((peer_a, 'a'), (peer_b, 'b')):
            freeze = self.wave_from(peer, WAVE_FREEZE)
            self.assertEqual(freeze.value.payload['token'], token.value)
            peer.send_object(wave(WAVE_FROZEN, token=token.value, world=[name], children=0))
        self.assertFalse(carrier.is_done(), 'после такта 1 инициатор ждёт результатов')
        for peer, name, found in ((peer_a, 'a', False), (peer_b, 'b', True)):
            do = self.wave_from(peer, WAVE_DO)
            self.assertEqual(do.value.payload['operation'], 'activities.exists_many')
            self.assertEqual(do.value.payload['arguments'], [room_id.value, 'act_far_0002'])
            peer.send_object(wave(WAVE_DONE, token=token.value, world=[name],
                                  result={room_id.value: False, 'act_far_0002': found}))
        for peer, name in ((peer_a, 'a'), (peer_b, 'b')):
            thaw = self.wave_from(peer, WAVE_THAW)
            self.assertEqual(thaw.value.payload['token'], token.value)
            peer.send_object(wave(WAVE_THAWED, token=token.value, world=[name]))
        result = carrier.result(deadline_sanity())
        self.assertEqual(result, {room_id: True, 'act_far_0002': True}, 'своё «есть» и чужое «есть» через «или»')
        self.assert_no_warnings(kernel)

    def test_grandchildren_are_counted_through_the_children_report(self):
        kernel, room_id = self._kernel_with_room()
        _a, peer_a = self.world(kernel, 'a')
        token = self._grant(kernel)
        carrier = self._run_check(kernel, (room_id,), token)
        self.wave_from(peer_a, WAVE_FREEZE)
        peer_a.send_object(wave(WAVE_FROZEN, token=token.value, world=['a'], children=1))
        self.assertIsNone(self.wave_from(peer_a, WAVE_DO, 0.2), 'внук ещё не доложил — такт 2 не начат')
        peer_a.send_object(wave(WAVE_FROZEN, token=token.value, world=['a', 'grand'], children=0))
        self.assertIsNotNone(self.wave_from(peer_a, WAVE_DO), 'доложили все — «делай X»')
        peer_a.send_object(wave(WAVE_DONE, token=token.value, world=['a'], children=1, result={room_id.value: False}))
        peer_a.send_object(wave(WAVE_DONE, token=token.value, world=['a', 'grand'], result={room_id.value: False}))
        self.wave_from(peer_a, WAVE_THAW)
        peer_a.send_object(wave(WAVE_THAWED, token=token.value, world=['a'], children=1))
        peer_a.send_object(wave(WAVE_THAWED, token=token.value, world=['a', 'grand']))
        self.assertEqual(carrier.result(deadline_sanity()), {room_id: True})

    def test_a_world_that_does_not_freeze_in_time_aborts_the_operation_with_thaw_to_the_rest(self):
        kernel, room_id = self._kernel_with_room()
        _a, peer_a = self.world(kernel, 'a')
        _b, peer_b = self.world(kernel, 'b')
        token = self._grant(kernel)
        carrier = self._run_check(kernel, (room_id,), token)
        self.wave_from(peer_a, WAVE_FREEZE)
        self.wave_from(peer_b, WAVE_FREEZE)
        peer_a.send_object(wave(WAVE_FROZEN, token=token.value, world=['a'], children=0))   # b молчит
        thaw = self.wave_from(peer_a, WAVE_THAW, LOCK_SETTINGS['world_lock_ack_deadline'] + 2.0)
        self.assertIsNotNone(thaw, 'подтвердившему — «отомри» немедленно после дедлайна')
        self.assertIsNone(self.wave_from(peer_a, WAVE_DO, 0.2), 'X не исполнялся нигде')
        with self.assertRaises(WorldLockAbortedError) as caught:
            carrier.result(deadline_sanity())
        self.assertIn('b', str(caught.exception), 'неответивший назван')
        aborted = self.notifications(kernel, 'world_lock.aborted', 'WARNING')
        self.assertEqual(len(aborted), 1)
        self.assertIn('b', str(aborted[0].payload))

    def test_a_world_that_refuses_the_freeze_aborts_the_operation_like_a_silent_one(self):
        """ТЗ 1.15ж, пакет 1.15 (WL-01): ответ-ошибка на «замри» — не подтверждение: операция отменена, «делай X»
        никому, подтвердившему — «отомри», отказавший назван вместе с причиной."""
        kernel, room_id = self._kernel_with_room()
        _a, peer_a = self.world(kernel, 'a')
        _b, peer_b = self.world(kernel, 'b')
        token = self._grant(kernel)
        carrier = self._run_check(kernel, (room_id,), token)
        self.wave_from(peer_a, WAVE_FREEZE)
        self.wave_from(peer_b, WAVE_FREEZE)
        peer_a.send_object(wave(WAVE_FROZEN, token=token.value, world=['a'], children=0))
        peer_b.send_object(wave(WAVE_FROZEN, token=token.value, world=['b'], error='WorldLockError: занят (1992)'))
        self.assertIsNotNone(self.wave_from(peer_a, WAVE_THAW, 2.0), 'подтвердившему — «отомри» сразу, не по дедлайну')
        self.assertIsNone(self.wave_from(peer_a, WAVE_DO, 0.2), 'X не исполнялся нигде')
        with self.assertRaises(WorldLockAbortedError) as caught:
            carrier.result(deadline_sanity())
        self.assertIn('b', str(caught.exception))
        self.assertIn('1992', str(caught.exception), 'причина отказа — в тексте')
        self.assertEqual(caught.exception.missing, ('b',))
        self.assertEqual(len(self.notifications(kernel, 'world_lock.aborted', 'WARNING')), 1)

    def test_frozen_with_a_stale_token_is_not_counted(self):
        kernel, room_id = self._kernel_with_room()
        _a, peer_a = self.world(kernel, 'a')
        token = self._grant(kernel)
        carrier = self._run_check(kernel, (room_id,), token)
        self.wave_from(peer_a, WAVE_FREEZE)
        peer_a.send_object(wave(WAVE_FROZEN, token=token_bytes(), world=['a'], children=0))
        self.assertIsNone(self.wave_from(peer_a, WAVE_DO, 0.2), 'чужой токен — не подтверждение')
        with self.assertRaises(WorldLockAbortedError):
            carrier.result(deadline_sanity())

    def test_operation_without_children_runs_the_phase_locally(self):
        kernel, room_id = self._kernel_with_room()
        token = self._grant(kernel)
        with as_module('tester'):
            result = kernel.world_lock.kernel_check_activities_exist_long_atomic((room_id,), grant_token=token)
        self.assertEqual(result, {room_id: True})
        with as_module('tester'):
            import asyncio
            asyncio.run(kernel.world_lock.kernel_world_lock_release_async(token))
        self.assert_no_warnings(kernel)

    def test_token_that_is_not_the_grant_is_refused_before_any_wave(self):
        from kernel.world_lock import GrantToken, WorldLockTokenError
        kernel, room_id = self._kernel_with_room()
        _a, peer_a = self.world(kernel, 'a')
        with self.assertRaises(WorldLockTokenError):
            with as_module('tester'):
                kernel.world_lock.kernel_check_activities_exist_long_atomic((room_id,),
                                                                           grant_token=GrantToken(token_bytes(), 1.0))
        self.assertFalse([u for u in peer_a.units(0.2) if is_lock_request(u)], 'ни одного запроса лока')
        self.assertTrue(wait_until(lambda: kernel.lock.current_operation() is None))
