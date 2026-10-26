# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «публичное событие `grants_changed`» (арх ролей §8а, §13, §16; конвенция публичных событий
060; письмо GUI 24.10 §3): права активности изменились — обработчик получает id активности, чьей ленты коснулось.
Источник — сами ленты, а не функции записи ролей: изменилось сообщение с правовой меткой (`[grants_changed].markers`),
кто бы его ни изменил. Метка смотрится до и после операции: удаление права — тоже изменение прав. Пара публичных
функций `subscribe_grants_changed_event_async` / `unsubscribe_grants_changed_event_async`; обработчик — корутина
одного аргумента; исключение обработчика изолируется (WARNING, остальные получают событие)."""
import asyncio

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.activities import KEEP_META
from kernel.entities.meta import AREA_GLOBAL
from kernel.modules import FUNCTION_ATOMIC
from tests.stand.roles._support import MODULE, TESTER, RolesStandCase, as_module, role_text

SUBSCRIBE = 'subscribe_grants_changed_event_async'
UNSUBSCRIBE = 'unsubscribe_grants_changed_event_async'
RIGHT_PLAIN = 'tools:\n  - tool: shelf_plain\n'
#: Срок, за который событие обязано дойти: задача модуля — следующие обороты цикла, секунда — с запасом машины.
DEADLINE = 5.0


def right(text='tool: shelf_plain\n', *, extended=False, kind='tool'):
    message = Message((TextChunk(text),))
    pairs = [('type', kind)]
    if extended:
        pairs.append(('extended_tool', True))
    message.meta.set_many(AREA_GLOBAL, pairs)
    return message


def plain(text='hello'):
    return Message((TextChunk(text),))


class GrantsChangedTest(RolesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.agent_id = self.agent(self.kernel, self.room_id)
        self.other_id = self.agent(self.kernel, self.room_id)
        self.put_role('coding.md', role_text('coding', tools=RIGHT_PLAIN, prose='You code.\n'))
        self.seen = []
        self.arrived = asyncio.Event()
        self.subscription = self.subscribe_grants(self.on_changed)

    async def on_changed(self, activity_id):
        self.seen.append(activity_id)
        self.arrived.set()

    def subscribe_grants(self, handler):
        return self.call_atomic(SUBSCRIBE, handler)

    def add(self, activity_id, message):
        with as_module(TESTER):
            return self.acts.kernel_add_message_atomic(activity_id, message)

    async def changed(self, activity_id):
        """Дождаться события для `activity_id`; срок вышел — провал с тем, что пришло."""
        loop = asyncio.get_running_loop()
        stop = loop.time() + DEADLINE
        while activity_id not in self.seen:
            self.arrived.clear()
            left = stop - loop.time()
            if left <= 0:
                self.fail(f'события для {activity_id.value} нет; пришло: {[item.value for item in self.seen]}')
            try:
                await asyncio.wait_for(self.arrived.wait(), left)
            except TimeoutError:
                pass

    async def only_after(self, action, activity_id):
        """`action()` не трогает прав `activity_id`: метка — событие по другой ленте сразу следом; пришло только оно."""
        action()
        self.add(self.other_id, right())
        await self.changed(self.other_id)
        self.assertNotIn(activity_id, self.seen)

    async def test_pair_is_registered_as_fast_functions(self):
        functions = {item.name: item for item in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        self.assertEqual(functions[SUBSCRIBE].function_class, FUNCTION_ATOMIC)
        self.assertEqual(functions[UNSUBSCRIBE].function_class, FUNCTION_ATOMIC)

    async def test_handler_must_be_a_coroutine_function(self):
        with self.assertRaises(TypeError):
            self.subscribe_grants(lambda activity_id: None)

    async def test_role_set_and_remove(self):
        await self.call_async('roles_set', self.agent_id, 'coding')
        await self.changed(self.agent_id)
        self.seen.clear()
        self.call_atomic('roles_remove', self.agent_id)
        await self.changed(self.agent_id)

    async def test_added_right(self):
        self.add(self.agent_id, right())
        await self.changed(self.agent_id)

    async def test_who_can_launch_tools_is_a_marker(self):
        self.add(self.agent_id, right(kind='who_can_launch_tools'))
        await self.changed(self.agent_id)

    async def test_plain_message_is_silent(self):
        await self.only_after(lambda: self.add(self.agent_id, plain()), self.agent_id)

    async def test_plain_meta_change_is_silent(self):
        message_id = self.add(self.agent_id, plain())
        message = self.acts.kernel_get_message_atomic(self.agent_id, message_id)

        def tag():
            with as_module(TESTER):
                message.meta.set(AREA_GLOBAL, 'colour', 'green')
        await self.only_after(tag, self.agent_id)

    async def test_meta_turning_a_message_into_a_right(self):
        message_id = self.add(self.agent_id, plain('tool: shelf_plain\n'))
        message = self.acts.kernel_get_message_atomic(self.agent_id, message_id)
        with as_module(TESTER):
            message.meta.set(AREA_GLOBAL, 'type', 'tool')
        await self.changed(self.agent_id)

    async def test_weak_right_turned_strong(self):
        """Сила права — мета `extended_tool`: её снятие меняет право, хотя метка `type=tool` осталась."""
        message_id = self.add(self.agent_id, right(extended=True))
        await self.changed(self.agent_id)
        self.seen.clear()
        message = self.acts.kernel_get_message_atomic(self.agent_id, message_id)
        with as_module(TESTER):
            message.meta.delete(AREA_GLOBAL, 'extended_tool')
        await self.changed(self.agent_id)

    async def test_meta_turning_a_right_into_a_plain_message(self):
        """Метка была до операции и пропала после — права изменились: смотрится и «до»."""
        message_id = self.add(self.agent_id, right())
        await self.changed(self.agent_id)
        self.seen.clear()
        message = self.acts.kernel_get_message_atomic(self.agent_id, message_id)
        with as_module(TESTER):
            message.meta.delete(AREA_GLOBAL, 'type')
        await self.changed(self.agent_id)

    async def test_right_content_replaced(self):
        message_id = self.add(self.agent_id, right())
        await self.changed(self.agent_id)
        self.seen.clear()
        with as_module(TESTER):
            self.acts.kernel_replace_message_content_atomic(self.agent_id, message_id, plain('tool: shelf_read\n'),
                                                         KEEP_META)
        await self.changed(self.agent_id)

    async def test_right_removed(self):
        message_id = self.add(self.agent_id, right())
        await self.changed(self.agent_id)
        self.seen.clear()
        with as_module(TESTER):
            self.acts.kernel_remove_message_atomic(self.agent_id, message_id)
        await self.changed(self.agent_id)

    async def test_right_dropped_by_a_range_replacement(self):
        """Пачечная замена отдаёт «после» только id убранных: метку убранного права модуль видит в «перед»."""
        message_id = self.add(self.agent_id, right())
        self.add(self.agent_id, plain())
        await self.changed(self.agent_id)
        self.seen.clear()
        with as_module(TESTER):
            self.acts.kernel_replace_feed_range_atomic(self.agent_id, message_id, message_id, (plain('gone'),))
        await self.changed(self.agent_id)

    async def test_plain_range_replacement_is_silent(self):
        first = self.add(self.agent_id, plain('one'))

        def replace():
            with as_module(TESTER):
                self.acts.kernel_replace_feed_range_atomic(self.agent_id, first, first, (plain('two'),))
        await self.only_after(replace, self.agent_id)

    async def test_burst_is_coalesced_and_not_lost(self):
        """Пачка изменений одной ленты подряд — хотя бы одно событие и не больше числа изменений."""
        for _ in range(5):
            self.add(self.agent_id, right())
        await self.changed(self.agent_id)
        await asyncio.sleep(0.05)
        self.assertLessEqual(self.seen.count(self.agent_id), 5)

    async def test_unsubscribe(self):
        self.assertIs(self.call_atomic(UNSUBSCRIBE, self.subscription), True)
        self.assertIs(self.call_atomic(UNSUBSCRIBE, self.subscription), False)
        later = []

        async def other(activity_id):
            later.append(activity_id)
        self.subscribe_grants(other)
        self.add(self.agent_id, right())
        loop = asyncio.get_running_loop()
        stop = loop.time() + DEADLINE
        while not later and loop.time() < stop:
            await asyncio.sleep(0.01)
        self.assertEqual(later, [self.agent_id])
        self.assertEqual(self.seen, [], 'снятая подписка событий не получает')

    async def test_failing_handler_is_isolated(self):
        self.allow_loud('roles.public_event_handler_failed')
        self.call_atomic(UNSUBSCRIBE, self.subscription)

        async def broken(activity_id):
            raise RuntimeError('обработчик подписчика упал')
        self.subscribe_grants(broken)
        self.subscribe_grants(self.on_changed)
        self.add(self.agent_id, right())
        await self.changed(self.agent_id)
        codes = [item.code for item in self.kernel.notifications.ring_snapshot()]
        self.assertIn('roles.public_event_handler_failed', codes)
