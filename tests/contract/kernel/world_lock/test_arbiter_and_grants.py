# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 1.15а п.1–3, 11 (040 §5б грант-схема; записка §1.3–1.4): арбитр в корне — грант сразу / очередь FIFO /
протухание по «дедлайн + запас» / вложенный захват — отказ / чужое освобождение — отказ; проситель ждёт грант живым."""
import asyncio

from kernel.world_lock import Arbiter, GrantToken, WorldLockNestedError, WorldLockTokenError
from tests.contract.kernel.world_lock._support import (LOCK_SETTINGS, WAVE_FREEZE, WAVE_FROZEN, WAVE_GRANT,
                                                       WAVE_RELEASE, WAVE_REQUEST, WAVE_THAW, WAVE_THAWED,
                                                       WorldLockAsyncContractCase, WorldLockContractCase, as_module,
                                                       token_bytes, wait_until, wave)


class ArbiterLogicTest(WorldLockContractCase):
    """Чистая логика арбитра — без каналов: монотонное время передаётся числом."""

    def test_free_lock_grants_at_once_and_busy_lock_queues_fifo(self):
        arbiter = Arbiter()
        a, b, c = token_bytes(), token_bytes(), token_bytes()
        self.assertTrue(arbiter.request(a, 1.0, 'a', now=0.0), 'свободен — грант сразу')
        self.assertEqual(arbiter.holder, a)
        self.assertFalse(arbiter.request(b, 1.0, 'b', now=0.1), 'занят — в очередь')
        self.assertFalse(arbiter.request(c, 1.0, 'c', now=0.2))
        self.assertEqual(arbiter.queue, (b, c))
        self.assertEqual(arbiter.release(a, now=0.3), b, 'освобождение — грант следующему по порядку')
        self.assertEqual(arbiter.release(b, now=0.4), c)
        self.assertIsNone(arbiter.release(c, now=0.5))
        self.assertIsNone(arbiter.holder)

    def test_nested_request_from_the_holder_is_refused(self):
        arbiter = Arbiter()
        a = token_bytes()
        arbiter.request(a, 1.0, 'a', now=0.0)
        with self.assertRaises(WorldLockNestedError):
            arbiter.request(a, 1.0, 'a', now=0.1)
        self.assertEqual(arbiter.queue, (), 'отказ ничего не кладёт в очередь')

    def test_release_by_a_stranger_or_a_stale_token_is_refused(self):
        arbiter = Arbiter()
        a, b = token_bytes(), token_bytes()
        arbiter.request(a, 1.0, 'a', now=0.0)
        with self.assertRaises(WorldLockTokenError):
            arbiter.release(b, now=0.1)
        self.assertEqual(arbiter.holder, a, 'держатель не сменился')

    def test_expiry_after_deadline_plus_margin_hands_the_grant_over(self):
        arbiter = Arbiter()
        a, b = token_bytes(), token_bytes()
        arbiter.request(a, 1.0, 'a', now=0.0)
        arbiter.request(b, 1.0, 'b', now=0.0)
        self.assertEqual(arbiter.expire(now=1.0, margin=0.5), (None, None), 'до «дедлайн + запас» ничего не протухает')
        self.assertEqual(arbiter.expire(now=1.6, margin=0.5), (a, b), 'протух a, грант b')
        self.assertEqual(arbiter.holder, b)
        with self.assertRaises(WorldLockTokenError):
            arbiter.release(a, now=1.7)                                 # запоздалое освобождение протухшего

    def test_queued_request_also_expires_if_its_deadline_passed_waiting(self):
        """Проситель, чей собственный дедлайн операции истёк в очереди, грант не получает: он уже не ждёт."""
        arbiter = Arbiter()
        a, b, c = token_bytes(), token_bytes(), token_bytes()
        arbiter.request(a, 10.0, 'a', now=0.0)
        arbiter.request(b, 0.5, 'b', now=0.0)
        arbiter.request(c, 10.0, 'c', now=0.0)
        self.assertEqual(arbiter.release(a, now=5.0), c, 'b протух в очереди — грант c')


class RootDoorsTest(WorldLockAsyncContractCase):
    async def test_root_acquires_itself_without_waves_and_nested_is_refused(self):
        kernel, _ = self.make_lock_kernel()
        self.assertTrue(kernel.world_lock.is_arbiter, 'без канала вверх процесс — корень и арбитр')
        with as_module('tester'):
            token = await kernel.world_lock.kernel_world_lock_acquire_async()
        self.assertIsInstance(token, GrantToken)
        self.assertEqual(len(token.value), 16)
        self.assertEqual(token.deadline, LOCK_SETTINGS['world_lock_grant_deadline'], 'дедлайн по умолчанию — из настроек')
        with self.assertRaises(WorldLockNestedError):
            with as_module('tester'):
                await kernel.world_lock.kernel_world_lock_acquire_async()
        with self.assertRaises(WorldLockTokenError):
            with as_module('tester'):
                await kernel.world_lock.kernel_world_lock_release_async(GrantToken(token_bytes(), 1.0))
        with as_module('tester'):
            await kernel.world_lock.kernel_world_lock_release_async(token)
        self.assertIsNone(kernel.world_lock.debug_snapshot()['holder'])
        self.assert_no_warnings(kernel)

    async def test_child_requests_by_wave_and_gets_the_grant_by_wave_in_fifo_order(self):
        kernel, _ = self.make_lock_kernel()
        _a, peer_a = self.world(kernel, 'a')
        _b, peer_b = self.world(kernel, 'b')
        ta, tb = token_bytes(), token_bytes()
        peer_a.send_object(wave(WAVE_REQUEST, token=ta, deadline=1.0, world=['a']))
        grant = await self.wave_from_async(peer_a, WAVE_GRANT)
        self.assertIsNotNone(grant, 'свободно — грант волной просителю')
        self.assertEqual(grant.value.payload['token'], ta)
        peer_b.send_object(wave(WAVE_REQUEST, token=tb, deadline=1.0, world=['b']))
        self.assertIsNone(await self.wave_from_async(peer_b, WAVE_GRANT, 0.3), 'занято — b в очереди')
        peer_a.send_object(wave(WAVE_RELEASE, token=ta))
        grant = await self.wave_from_async(peer_b, WAVE_GRANT)
        self.assertEqual(grant.value.payload['token'], tb, 'освобождение a — грант b')
        peer_b.send_object(wave(WAVE_RELEASE, token=tb))
        self.assertTrue(wait_until(lambda: kernel.world_lock.debug_snapshot()['holder'] is None))
        self.assert_no_warnings(kernel)

    async def test_grant_expires_with_a_warning_and_goes_to_the_next_in_queue(self):
        kernel, _ = self.make_lock_kernel()
        _a, peer_a = self.world(kernel, 'a')
        _b, peer_b = self.world(kernel, 'b')
        ta, tb = token_bytes(), token_bytes()
        peer_a.send_object(wave(WAVE_REQUEST, token=ta, deadline=0.2, world=['a']))
        self.assertIsNotNone(await self.wave_from_async(peer_a, WAVE_GRANT))
        peer_b.send_object(wave(WAVE_REQUEST, token=tb, deadline=1.0, world=['b']))
        grant = await self.wave_from_async(peer_b, WAVE_GRANT)        # a не освобождает: протухает по 0.2 + 0.1
        self.assertIsNotNone(grant, 'протухший грант уходит следующему')
        self.assertEqual(grant.value.payload['token'], tb)
        self.assertEqual(len(self.notifications(kernel, 'world_lock.grant_expired', 'WARNING')), 1)
        peer_a.send_object(wave(WAVE_RELEASE, token=ta))               # запоздалое освобождение протухшего
        self.assertTrue(wait_until(lambda: self.notifications(kernel, 'world_lock.stale_release', 'WARNING')))
        self.assertEqual(kernel.world_lock.debug_snapshot()['holder'], tb, 'держатель не сменился')

    async def test_child_awaits_the_grant_alive_and_serves_a_foreign_freeze_meanwhile(self):
        """Проситель ждёт грант обычным `await`: пока корень молчит, чужое «замри» исполняется штатно (п.11)."""
        kernel, up = self.make_lock_kernel(uplink='native')
        self.assertFalse(kernel.world_lock.is_arbiter, 'с каналом вверх арбитра у процесса нет')
        with as_module('tester'):
            waiting = asyncio.ensure_future(kernel.world_lock.kernel_world_lock_acquire_async(deadline=1.0))
        request = await self.wave_from_async(up, WAVE_REQUEST)
        self.assertIsNotNone(request, 'запрос ушёл вверх волной')
        mine = request.value.payload['token']
        self.assertEqual(request.value.payload['deadline'], 1.0)
        other = token_bytes()
        up.send_object(wave(WAVE_FREEZE, token=other, self_release=LOCK_SETTINGS['world_lock_self_release']))
        frozen = await self.wave_from_async(up, WAVE_FROZEN)
        self.assertIsNotNone(frozen, 'чужое «замри» исполнено, пока ждём свой грант')
        self.assertEqual(frozen.value.payload['token'], other)
        self.assertFalse(waiting.done(), 'своё ожидание живо')
        up.send_object(wave(WAVE_THAW, token=other))
        self.assertIsNotNone(await self.wave_from_async(up, WAVE_THAWED))
        up.send_object(wave(WAVE_GRANT, token=mine))
        token = await asyncio.wait_for(waiting, 5.0)
        self.assertEqual(token.value, mine)
        with as_module('tester'):
            await kernel.world_lock.kernel_world_lock_release_async(token)
        release = await self.wave_from_async(up, WAVE_RELEASE)
        self.assertEqual(release.value.payload['token'], mine, 'освобождение ушло вверх волной')
        self.assert_no_warnings(kernel)
