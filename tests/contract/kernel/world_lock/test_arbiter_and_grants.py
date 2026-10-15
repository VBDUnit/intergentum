# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 1.15а п.1–3, 11 (040 §5б грант-схема; записка §1.3–1.4): арбитр в корне — грант сразу / очередь FIFO /
протухание по «дедлайн + запас» / вложенный захват — отказ / чужое освобождение — отказ; проситель ждёт грант живым."""
import asyncio

from kernel.world_lock import (Arbiter, GrantToken, WorldLockNestedError, WorldLockTimeoutError,
                               WorldLockTokenError)
from tests._support import world
from tests.contract.kernel.world_lock._support import (LOCK_SETTINGS, QUEUE_TIMEOUT, WAVE_FREEZE, WAVE_FROZEN,
                                                       WAVE_GRANT, WAVE_RELEASE, WAVE_REQUEST, WAVE_THAW, WAVE_THAWED,
                                                       WAVE_WITHDRAW, WorldLockAsyncContractCase,
                                                       WorldLockContractCase, as_module, token_bytes, wait_until,
                                                       wait_until_async, wave)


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

    def test_waiting_in_the_queue_has_no_deadline_of_its_own(self):
        """Дедлайн токена — длительность операции ПОСЛЕ гранта; ожидание в очереди им не ограничено: проситель ждёт
        живым сколько нужно (арх 040 §5б), а отсчёт протухания начинается с выдачи."""
        arbiter = Arbiter()
        a, b = token_bytes(), token_bytes()
        arbiter.request(a, 10.0, 'a', now=0.0)
        arbiter.request(b, 0.5, 'b', now=0.0)
        self.assertEqual(arbiter.release(a, now=5.0), b, 'b ждал дольше своего дедлайна и всё равно получил грант')
        self.assertEqual(arbiter.expire(now=5.4, margin=0.5), (None, None), 'отсчёт — от выдачи, не от запроса')
        self.assertEqual(arbiter.expire(now=6.1, margin=0.5), (b, None))

    def test_withdraw_removes_a_waiter_and_releases_a_holder(self):
        """Отзыв запроса (§1 п.30): ждущий — просто убран; токен, уже ставший держателем, — отдан следующему, как при
        освобождении; незнакомый токен — тишина (`None`)."""
        arbiter = Arbiter()
        a, b, c = token_bytes(), token_bytes(), token_bytes()
        arbiter.request(a, 1.0, 'a', now=0.0)
        arbiter.request(b, 1.0, 'b', now=0.0)
        arbiter.request(c, 1.0, 'c', now=0.0)
        self.assertIsNone(arbiter.withdraw(b, now=0.1), 'ждущий убран, грант никому не переходит')
        self.assertEqual(arbiter.queue, (c,))
        self.assertEqual(arbiter.withdraw(a, now=0.2), c, 'отзыв держателя — освобождение: грант следующему')
        self.assertEqual(arbiter.holder, c)
        self.assertIsNone(arbiter.withdraw(token_bytes(), now=0.3), 'чужой токен — ничего')
        self.assertEqual(arbiter.holder, c)


class RootDoorsTest(WorldLockAsyncContractCase):
    async def test_root_acquires_itself_without_waves_and_nested_is_refused(self):
        kernel, _ = self.make_lock_kernel()
        self.assertTrue(kernel.world_lock.is_arbiter, 'без канала вверх процесс — корень и арбитр')
        with as_module('tester'):
            token = await kernel.world_lock.kernel_world_lock_acquire_async(QUEUE_TIMEOUT)
        self.assertIsInstance(token, GrantToken)
        self.assertEqual(len(token.value), 16)
        self.assertEqual(token.deadline, LOCK_SETTINGS['world_lock_grant_deadline'], 'дедлайн по умолчанию — из настроек')
        with self.assertRaises(WorldLockNestedError):
            with as_module('tester'):
                await kernel.world_lock.kernel_world_lock_acquire_async(QUEUE_TIMEOUT)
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
        peer_a.send_object(wave(WAVE_REQUEST, token=ta, deadline=1.0, world=['a', 1, 1, 1]))
        grant = await self.wave_from_async(peer_a, WAVE_GRANT, token=ta)
        self.assertIsNotNone(grant, 'свободно — грант волной просителю')
        peer_b.send_object(wave(WAVE_REQUEST, token=tb, deadline=1.0, world=['b', 1, 1, 2]))
        self.assertIsNone(await self.wave_from_async(peer_b, WAVE_GRANT, 0.3, token=tb), 'занято — b в очереди')
        peer_a.send_object(wave(WAVE_RELEASE, token=ta))
        grant = await self.wave_from_async(peer_b, WAVE_GRANT, token=tb)
        self.assertIsNotNone(grant, 'освобождение a — грант b')
        peer_b.send_object(wave(WAVE_RELEASE, token=tb))
        self.assertTrue(await wait_until_async(lambda: kernel.world_lock.debug_snapshot()['holder'] is None))
        self.assert_no_warnings(kernel)

    async def test_grant_expires_with_a_warning_and_goes_to_the_next_in_queue(self):
        kernel, _ = self.make_lock_kernel()
        _a, peer_a = self.world(kernel, 'a')
        _b, peer_b = self.world(kernel, 'b')
        ta, tb = token_bytes(), token_bytes()
        peer_a.send_object(wave(WAVE_REQUEST, token=ta, deadline=0.2, world=['a', 1, 1, 1]))
        self.assertIsNotNone(await self.wave_from_async(peer_a, WAVE_GRANT, token=ta))
        peer_b.send_object(wave(WAVE_REQUEST, token=tb, deadline=1.0, world=['b', 1, 1, 2]))
        grant = await self.wave_from_async(peer_b, WAVE_GRANT, token=tb)   # a не освобождает: протухает по 0.2 + 0.1
        self.assertIsNotNone(grant, 'протухший грант уходит следующему')
        self.assertEqual(len(self.notifications(kernel, 'world_lock.grant_expired', 'WARNING')), 1)
        peer_a.send_object(wave(WAVE_RELEASE, token=ta))               # запоздалое освобождение протухшего
        self.assertTrue(await wait_until_async(lambda: self.notifications(kernel, 'world_lock.stale_release', 'WARNING')))
        self.assertEqual(kernel.world_lock.debug_snapshot()['holder'], tb, 'держатель не сменился')

    async def test_queue_timeout_is_mandatory_and_positive(self):
        kernel, _ = self.make_lock_kernel()
        with self.assertRaises(TypeError):
            with as_module('tester'):
                await kernel.world_lock.kernel_world_lock_acquire_async()
        for bad in (0, -1.0, True, 'soon'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                with as_module('tester'):
                    await kernel.world_lock.kernel_world_lock_acquire_async(bad)

    async def test_root_waiter_that_times_out_in_the_queue_is_withdrawn(self):
        """§1 п.30: занято → второй проситель (чужой мир волной) получил бы грант по освобождению; свой проситель с
        таймаутом очереди уходит с `WorldLockTimeoutError`, из очереди убран, освобождение держателя ему гранта не даёт."""
        kernel, _ = self.make_lock_kernel()
        _a, peer_a = self.world(kernel, 'a')
        ta = token_bytes()
        peer_a.send_object(wave(WAVE_REQUEST, token=ta, deadline=5.0, world=['a', 1, 1, 1]))
        self.assertIsNotNone(await self.wave_from_async(peer_a, WAVE_GRANT, token=ta), 'мир a держит')
        with self.assertRaises(WorldLockTimeoutError):
            with as_module('tester'):
                await kernel.world_lock.kernel_world_lock_acquire_async(0.2)
        self.assertEqual(kernel.world_lock.debug_snapshot()['queue'], 0, 'из очереди арбитра убран')
        peer_a.send_object(wave(WAVE_RELEASE, token=ta))
        self.assertTrue(await wait_until_async(lambda: kernel.world_lock.debug_snapshot()['holder'] is None),
                        'освобождение — никому: ушедший проситель грант не получает')
        with as_module('tester'):
            token = await kernel.world_lock.kernel_world_lock_acquire_async(QUEUE_TIMEOUT)
            await kernel.world_lock.kernel_world_lock_release_async(token)
        self.assertFalse(self.notifications(kernel, 'world_lock.grant_expired', 'WARNING'))

    async def test_withdraw_wave_removes_a_waiter_or_releases_the_holder(self):
        """Отзыв чужого мира волной: ждущий убран; держатель — освобождён, грант следующему."""
        kernel, _ = self.make_lock_kernel()
        _a, peer_a = self.world(kernel, 'a')
        _b, peer_b = self.world(kernel, 'b')
        ta, tb = token_bytes(), token_bytes()
        peer_a.send_object(wave(WAVE_REQUEST, token=ta, deadline=5.0, world=['a', 1, 1, 1]))
        self.assertIsNotNone(await self.wave_from_async(peer_a, WAVE_GRANT, token=ta))
        peer_b.send_object(wave(WAVE_REQUEST, token=tb, deadline=5.0, world=['b', 1, 1, 2]))
        self.assertTrue(await wait_until_async(lambda: kernel.world_lock.debug_snapshot()['queue'] == 1))
        peer_b.send_object(wave(WAVE_WITHDRAW, token=tb))
        self.assertTrue(await wait_until_async(lambda: kernel.world_lock.debug_snapshot()['queue'] == 0), 'b убран')
        peer_b.send_object(wave(WAVE_REQUEST, token=tb, deadline=5.0, world=['b', 1, 1, 2]))
        self.assertTrue(await wait_until_async(lambda: kernel.world_lock.debug_snapshot()['queue'] == 1))
        peer_a.send_object(wave(WAVE_WITHDRAW, token=ta))                # отзыв держателя = освобождение
        self.assertIsNotNone(await self.wave_from_async(peer_b, WAVE_GRANT, token=tb), 'грант ушёл b')
        peer_b.send_object(wave(WAVE_RELEASE, token=tb))
        self.assertTrue(await wait_until_async(lambda: kernel.world_lock.debug_snapshot()['holder'] is None))
        self.assert_no_warnings(kernel)

    async def test_child_that_times_out_sends_withdraw_up_and_ignores_a_late_grant(self):
        """Ребёнок: запрос вверх волной; грант не пришёл за таймаут → `withdraw` вверх, `WorldLockTimeoutError`;
        грант, долетевший после отзыва, игнорируется — мир гранта не держит."""
        kernel, up = self.make_lock_kernel(uplink='native')
        with self.assertRaises(WorldLockTimeoutError):
            with as_module('tester'):
                await kernel.world_lock.kernel_world_lock_acquire_async(0.2)
        request = await self.wave_from_async(up, WAVE_REQUEST)
        mine = request.value.payload['token']
        withdraw = await self.wave_from_async(up, WAVE_WITHDRAW, token=mine)
        self.assertIsNotNone(withdraw, 'отзыв ушёл вверх с тем же токеном')
        up.send_object(wave(WAVE_GRANT, token=mine))                    # запоздалый грант
        # Шлагбаум вместо сна: запрос «отомри» с чужим токеном идёт за грантом в том же потоке канала, и ответ на него
        # (мир не замирал — честная ошибка) доказывает, что грант уже разобран.
        barrier = token_bytes()
        up.send_object(wave(WAVE_THAW, token=barrier))
        self.assertIsNotNone(await self.wave_from_async(up, WAVE_THAWED, token=barrier), 'запоздалый грант разобран')
        self.assertIsNone(kernel.world_lock.debug_snapshot()['grant'], 'запоздалый грант не принят')
        with self.assertRaises(WorldLockTokenError):
            with as_module('tester'):
                await kernel.world_lock.kernel_world_lock_release_async(GrantToken(mine, 1.0))
        self.assert_no_warnings(kernel)

    async def test_child_awaits_the_grant_alive_and_serves_a_foreign_freeze_meanwhile(self):
        """Проситель ждёт грант обычным `await`: пока корень молчит, чужое «замри» исполняется штатно (п.11)."""
        kernel, up = self.make_lock_kernel(uplink='native')
        self.assertFalse(kernel.world_lock.is_arbiter, 'с каналом вверх арбитра у процесса нет')
        with as_module('tester'):
            waiting = asyncio.ensure_future(kernel.world_lock.kernel_world_lock_acquire_async(QUEUE_TIMEOUT, deadline=1.0))
        request = await self.wave_from_async(up, WAVE_REQUEST)
        self.assertIsNotNone(request, 'запрос ушёл вверх волной')
        mine = request.value.payload['token']
        self.assertEqual(request.value.payload['deadline'], 1.0)
        other = token_bytes()
        # Чужое «замри» и «отомри» приходят из другого процесса — здесь их шлёт отдельный поток: цикл этого мира
        # на время заморозки стоит (его задачи встают на замке), и слать «отомри» из него было бы подменой.
        from sync.threads import spawn_thread
        from tests.contract.sync._support import deadline_sanity

        def foreign_freeze():
            up.send_object(wave(WAVE_FREEZE, token=other, self_release=LOCK_SETTINGS['world_lock_self_release']))
            frozen = self.wave_from(up, WAVE_FROZEN, token=other)
            up.send_object(wave(WAVE_THAW, token=other))
            thawed = self.wave_from(up, WAVE_THAWED, token=other)
            return frozen is not None, thawed is not None
        handle = spawn_thread(foreign_freeze, sanity=deadline_sanity(), name='foreign')
        frozen_seen, thawed_seen = await handle.result_async(deadline_sanity())
        self.assertTrue(frozen_seen, 'чужое «замри» исполнено, пока ждём свой грант')
        self.assertTrue(thawed_seen)
        self.assertFalse(waiting.done(), 'своё ожидание живо')
        up.send_object(wave(WAVE_GRANT, token=mine))
        token = await asyncio.wait_for(waiting, 5.0)
        self.assertEqual(token.value, mine)
        with as_module('tester'):
            await kernel.world_lock.kernel_world_lock_release_async(token)
        release = await self.wave_from_async(up, WAVE_RELEASE)
        self.assertEqual(release.value.payload['token'], mine, 'освобождение ушло вверх волной')
        self.assert_no_warnings(kernel)


class GrantEdgesTest(WorldLockAsyncContractCase):
    """ТЗ 1.15ж, пакет 2.11 (WL-06, WL-07; вердикт 2.6): «уже держишь» — по миру, не только по токену (у арбитра и у
    себя: две корутины одного мира); протухание гранта мир оценивает по своим часам с момента получения."""

    def test_arbiter_refuses_a_second_token_of_the_same_world(self):
        arbiter = Arbiter()
        world = ('мир', 1992, 9)
        self.assertTrue(arbiter.request(token_bytes(), 1.0, world, now=0.0))
        with self.assertRaises(WorldLockNestedError):
            arbiter.request(token_bytes(), 1.0, world, now=0.1)          # держит — другой токен того же мира
        self.assertFalse(arbiter.request(token_bytes(), 1.0, ('другой', 5, 0), now=0.2))
        with self.assertRaises(WorldLockNestedError):
            arbiter.request(token_bytes(), 1.0, ('другой', 5, 0), now=0.3)   # ждёт — другой токен того же мира

    async def test_two_coroutines_of_one_world_acquire_and_the_second_is_nested(self):
        kernel, _ = self.make_lock_kernel()
        with as_module('tester'):
            first = asyncio.ensure_future(kernel.world_lock.kernel_world_lock_acquire_async(QUEUE_TIMEOUT))
            second = asyncio.ensure_future(kernel.world_lock.kernel_world_lock_acquire_async(QUEUE_TIMEOUT))
            results = await asyncio.gather(first, second, return_exceptions=True)
        self.assertEqual(sum(isinstance(result, GrantToken) for result in results), 1)
        self.assertEqual(sum(isinstance(result, WorldLockNestedError) for result in results), 1)

    async def test_a_grant_past_its_deadline_by_own_clock_is_refused_before_the_arbiter_notices(self):
        # Запас арбитра велик (5 с), дедлайн гранта мал: «свой дедлайн вышел, у арбитра — нет» верно при любых таймингах,
        # окна между двумя малыми числами нет.
        kernel, _ = self.make_lock_kernel(world_lock_expiry_margin=5.0, world_lock_self_release=8.0)
        with as_module('tester'):
            token = await kernel.world_lock.kernel_world_lock_acquire_async(QUEUE_TIMEOUT, 0.05)
        # Дедлайн отсчитывается от момента гранта, не от просьбы: мерить от просьбы — гонка (грант позже просьбы, и
        # «вышел у теста» на 3.13 бывал раньше, чем «вышел у мира»).
        granted_at = kernel.world_lock._granted_at
        self.assertTrue(await wait_until_async(lambda: world.monotonic() > granted_at + 0.05), 'дедлайн гранта вышел')
        self.assertEqual(kernel.world_lock._arbiter.holder, token.value, 'арбитр ещё считает его держателем')
        with self.assertRaises(WorldLockTokenError):
            kernel.world_lock._check_own_token(token)
        with as_module('tester'):
            await kernel.world_lock.kernel_world_lock_release_async(token)  # отдать протухший у себя — можно
        self.assertIsNone(kernel.world_lock._arbiter.holder)
