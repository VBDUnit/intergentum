# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 1.15а п.2, 3, 6, 12 на настоящих процессах (040 §5б; записка §1.3–§1.5): корень — арбитр грантов, просители
и замиравшие миры — процессные комнаты общего набора стендов. Очередь двух просителей в разных процессах идёт в порядке
запросов (FIFO); проситель, не дождавшийся гранта, отзывает запрос и не оставляет в очереди призрака; грант держателя,
не отпустившего его к «дедлайн + запас», протухает и уходит следующему, а запоздалое освобождение старым токеном
отвергнуто и нового держателя не трогает; замиравший мир, не дождавшийся «отомри», отпускает замок сам и докладывает
инициатору «отмер». В цикле стенда каждое ожидание — предикат с дедлайном, не сон; дети прибираются в cleanup."""
from kernel.channels.errors import ReplyError
from kernel.channels.kinds import SCOPE_TREE
from kernel.entities.activity import ToolLaunchParams
from kernel.events import FORM_SYNC
from kernel.world_lock import KIND_FREEZE, KIND_THAW
from kernel.world_lock.model import KEY_SELF_RELEASE, KEY_TOKEN
from tests._support.messages import token_bytes
from tests.stand.process_rooms._support import CHILD_DEADLINE, ProcessRoomStandCase, as_module, text, wait_until_async

#: Дедлайн операции под грантом корня, пока тест расставляет детей: заведомо длиннее любой расстановки.
HOLD = 1992.0
#: Короткие сроки лока родителя-арбитра: грант ребёнка протухает за доли секунды; инвариант реестра
#: `world_lock_self_release > world_lock_grant_deadline + world_lock_ack_deadline + world_lock_expiry_margin` цел.
LOCK_TIMES = dict(world_lock_grant_deadline=0.5, world_lock_expiry_margin=0.25, world_lock_ack_deadline=2.0,
                  world_lock_self_release=3.0)
#: Сколько ребёнок-проситель ждёт гранта в очереди, прежде чем отозвать запрос: хватает, чтобы второй проситель встал
#: в очередь следом (проверка размера очереди — предикат, не сон), и не затягивает прогон.
SHORT_QUEUE_TIMEOUT = '3.05'


class WorldLockArbiterStandTest(ProcessRoomStandCase):
    def _room(self, kernel, tool, **arguments):
        with as_module('tester'):
            return kernel.activities.kernel_create_tool_room_atomic(
                None, ToolLaunchParams(tool, tuple((name, str(value)) for name, value in arguments.items())), 'process')

    def _set_flag(self, kernel, flag):
        with as_module('tester'):
            kernel.globals.kernel_global_set_atomic(flag, 1)

    def _watch(self, kernel):
        """Тексты, пришедшие в ленты-зеркала, по порядку прихода: `[(комната, текст)]`; подписка — до создания комнат."""
        seen = []

        def keep(payload):
            if payload.message is not None:
                seen.append((payload.activity_id, ' '.join(chunk.text for chunk in payload.message.chunks_non_atomic()
                                                           if hasattr(chunk, 'text'))))
            return None
        with as_module('observer'):
            kernel.events.kernel_subscribe_atomic('after_kernel_add_message_if_absent_atomic', keep, FORM_SYNC)
        return seen

    @staticmethod
    def _arbiter(kernel):
        return kernel.world_lock.debug_snapshot()

    async def _queue_reaches(self, kernel, size):
        self.assertTrue(await wait_until_async(lambda: self._arbiter(kernel)['queue'] == size, CHILD_DEADLINE),
                        f'в очереди арбитра {size} проситель(ей): {self._arbiter(kernel)}')

    async def _stop(self, kernel, *rooms):
        for room in rooms:
            with as_module('tester'):
                kernel.activities.kernel_add_message_atomic(room, text('стоп'))
            await self.gone(kernel, room)

    async def test_two_processes_queue_up_and_get_the_grant_in_the_order_of_asking(self):
        kernel = await self.parent_kernel()
        seen = self._watch(kernel)
        with as_module('tester'):
            token = await kernel.world_lock.kernel_world_lock_acquire_async(CHILD_DEADLINE, HOLD)
        room_a = self._room(kernel, 'stand_lock_hold_until', flag='fifo_a')
        await self._queue_reaches(kernel, 1)                      # первый проситель — в очереди, второго ещё нет
        room_b = self._room(kernel, 'stand_lock_hold_until', flag='fifo_b')
        await self._queue_reaches(kernel, 2)
        self.assertEqual(self._arbiter(kernel)['holder'], token.value, 'держит корень: оба ребёнка стоят')
        with as_module('tester'):
            await kernel.world_lock.kernel_world_lock_release_async(token)

        def granted(room):
            return (room, 'granted') in seen
        self.assertTrue(await wait_until_async(lambda: granted(room_a), CHILD_DEADLINE), 'первому — грант первым')
        arbiter = self._arbiter(kernel)
        self.assertEqual((arbiter['queue'], arbiter['holder'] is not None), (1, True),
                         'второй ждёт, пока первый держит грант')
        self.assertFalse(granted(room_b), 'второй проситель гранта не получал')
        self._set_flag(kernel, 'fifo_a')
        self.assertTrue(await wait_until_async(lambda: granted(room_b), CHILD_DEADLINE), 'второму — после первого')
        self._set_flag(kernel, 'fifo_b')
        await self.gone(kernel, room_a)
        await self.gone(kernel, room_b)
        grants = [room for room, label in seen if label == 'granted']
        self.assertEqual(grants, [room_a, room_b], 'гранты выданы в порядке запросов')
        self.assertTrue(await wait_until_async(lambda: self._arbiter(kernel)['holder'] is None, CHILD_DEADLINE))
        self.assertEqual(self._arbiter(kernel)['queue'], 0)
        self.assert_no_warnings(kernel)

    async def test_a_waiter_that_gave_up_withdraws_its_request_and_leaves_no_ghost_in_the_queue(self):
        kernel = await self.parent_kernel()
        seen = self._watch(kernel)
        with as_module('tester'):
            token = await kernel.world_lock.kernel_world_lock_acquire_async(CHILD_DEADLINE, HOLD)
        room_y = self._room(kernel, 'stand_lock_hold_until', flag='withdraw_y')
        await self._queue_reaches(kernel, 1)
        room_x = self._room(kernel, 'stand_lock_queue_timeout', seconds=SHORT_QUEUE_TIMEOUT)
        await self._queue_reaches(kernel, 2)
        await self.gone(kernel, room_x)                           # X не дождался: отозвал запрос и ушёл
        self.assertIn((room_x, 'timeout'), seen, 'X доложил исход «не дождался»')
        self.assertEqual(self._arbiter(kernel)['queue'], 1, 'отзыв дошёл до арбитра: в очереди остался только Y')
        with as_module('tester'):
            await kernel.world_lock.kernel_world_lock_release_async(token)
        self.assertTrue(await wait_until_async(lambda: (room_y, 'granted') in seen, CHILD_DEADLINE),
                        'грант достался Y, не отозванному запросу')
        self.assertEqual(self._arbiter(kernel)['queue'], 0, 'призрака X в очереди нет')
        self._set_flag(kernel, 'withdraw_y')
        await self.gone(kernel, room_y)
        self.assertTrue(await wait_until_async(lambda: self._arbiter(kernel)['holder'] is None, CHILD_DEADLINE),
                        'после Y лок свободен: призрак X грант не получил')
        self.assertEqual(self.notifications(kernel, 'world_lock.grant_expired'), ())
        self.assert_no_warnings(kernel)

    async def test_a_grant_that_was_not_released_in_time_expires_and_goes_to_the_next(self):
        kernel = await self.parent_kernel(**LOCK_TIMES)
        seen = self._watch(kernel)
        room = self._room(kernel, 'stand_lock_hold_unreleased', flag='expiry_release', deadline='0.5')
        self.assertTrue(await wait_until_async(lambda: (room, 'granted') in seen, CHILD_DEADLINE),
                        'ребёнок взял грант с дедлайном 0.5 с и не отпускает его')
        with as_module('tester'):
            # Просителю корня грант достаётся только после протухания чужого (дедлайн + запас, такт арбитра).
            mine = await kernel.world_lock.kernel_world_lock_acquire_async(CHILD_DEADLINE, HOLD)
        self.assertEqual(len(self.notifications(kernel, 'world_lock.grant_expired', 'WARNING')), 1,
                         'протухание гранта ребёнка — WARNING с виновником, не тишина')
        self.assertEqual(self._arbiter(kernel)['holder'], mine.value, 'грант ушёл следующему')
        self._set_flag(kernel, 'expiry_release')                  # ребёнок отпускает уже протухший токен
        await self.gone(kernel, room)
        self.assertEqual(seen[-1], (room, 'stale'), 'арбитр отверг освобождение старым токеном, ребёнок это знает')
        stale = self.notifications(kernel, 'world_lock.stale_release', 'WARNING')
        self.assertEqual(len(stale), 1, 'запоздалое освобождение отвергнуто с оповещением')
        self.assertEqual(self._arbiter(kernel)['holder'], mine.value, 'новый держатель запоздалым токеном не тронут')
        with as_module('tester'):
            await kernel.world_lock.kernel_world_lock_release_async(mine)
        self.assertIsNone(self._arbiter(kernel)['holder'])
        self.assert_no_warnings(kernel, allowed=('world_lock.grant_expired', 'world_lock.stale_release'))

    async def test_a_frozen_child_without_thaw_releases_the_lock_itself_and_reports_to_the_initiator(self):
        """Инициатор замирает после «замри» (в жизни — завис или умер): «отомри» не придёт. Роль инициатора играет сам
        тест — шлёт ребёнку «замри» запросом и не шлёт «отомри», а цикл родителя при этом живёт и принимает «отмер»
        (в настоящей исполнительной фазе «отмер» может прийти и в такт, и между тактами — оба пути покрыты contract-
        тестами; стенду нужен путь вне такта)."""
        kernel = await self.parent_kernel(**LOCK_TIMES)
        beat_room = self._room(kernel, 'stand_beat', name='beat')
        self.assertTrue(await wait_until_async(lambda: kernel.globals.kernel_global_try_get_atomic('beat')[0],
                                               CHILD_DEADLINE), 'пульс ребёнка пошёл')

        def beat():
            return kernel.globals.kernel_global_try_get_atomic('beat')[1]
        token = token_bytes()
        freeze = await kernel.channels.kernel_request_async(
            KIND_FREEZE, {KEY_TOKEN: token, KEY_SELF_RELEASE: LOCK_TIMES['world_lock_self_release']},
            scope=SCOPE_TREE, deadline=CHILD_DEADLINE)
        self.assertEqual((list(freeze.replies.values()), freeze.missing, freeze.pending), ([True], (), 0),
                         'ребёнок залочился и это подтвердил')
        stalled_at = beat()
        self.assertTrue(await wait_until_async(
            lambda: self.notifications(kernel, 'world_lock.child_expired', 'INFO'), CHILD_DEADLINE),
            'ребёнок отпустил замок сам и доложил инициатору «отмер» адресно')
        self.assertTrue(await wait_until_async(lambda: beat() != stalled_at, CHILD_DEADLINE),
                        'мир ребёнка снова идёт: пульс, стоявший под замком, двинулся')
        thaw = await kernel.channels.kernel_request_async(KIND_THAW, {KEY_TOKEN: token}, scope=SCOPE_TREE,
                                                          deadline=CHILD_DEADLINE)
        (answer,) = thaw.replies.values()
        self.assertIsInstance(answer, ReplyError, 'опоздавшее «отомри»: мир честно отвечает, что уже не стоит')
        self.assertIn('NotFrozenError', str(answer))
        await self._stop(kernel, beat_room)
        self.assertEqual(kernel.rooms.exit_code_of(beat_room), 0, 'после самоотпуска ребёнок жил штатно')
        self.assert_no_warnings(kernel)
