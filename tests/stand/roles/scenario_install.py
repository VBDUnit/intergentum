# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «установка, снятие, опознание» (ТЗ 2.5 §2.7; решения 22.10 Ро2, Ро3, Ро11): сборка вне
замка, финал — одна атомарная операция ядра «заменить все сообщения с `role_filepath` по всей ленте набором, не нашлось
— положить в начало»; снятие — та же операция с пустым набором; опознание — по `role` и `role_filepath` вместе. Роли в
ядре нет: только сообщения ленты."""
import asyncio

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC
from kernel.snapshots import CaptureSettings
from tests.stand.roles._support import MODULE, TESTER, RolesStandCase, as_module, role_text

RIGHT_PLAIN = 'tools:\n  - tool: shelf_plain\n'
RIGHT_READ = '''tools:
  - tool: shelf_read
    arguments:
      path:
        constraint: |
          assert: const.true
'''


def text(message):
    return message.chunks_non_atomic()[0].text


def meta(message, key):
    found, value = message.meta.find_visible(key)
    return value if found else None


class InstallTest(RolesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.agent_id = self.agent(self.kernel, self.room_id)
        self.coding = self.put_role('coding.md', role_text('coding', tools=RIGHT_PLAIN, prose='You code.\n'))
        self.review = self.put_role('review.md', role_text('review', tools=RIGHT_READ, prose='You review.\n'))

    def feed(self):
        return self.acts.kernel_get_feed_messages_non_atomic(self.agent_id)

    def say(self, words, extended=False):
        message = Message((TextChunk(words),))
        if extended:
            message.meta.set_many(AREA_GLOBAL, [('type', 'tool'), ('extended_tool', True)])
        with as_module(TESTER):
            self.acts.kernel_add_message_atomic(self.agent_id, message)

    def roles_in_feed(self):
        return [meta(message, 'role') for message in self.feed() if meta(message, 'role_filepath') is not None]

    async def test_role_survives_a_snapshot_round_trip(self):
        """Роль — только мета набора в ленте (полулокальные ключи модуля): после снимка и загрузки замещением роль
        опознаётся, а новая установка заменяет прежний набор, а не кладёт второй рядом."""
        await self.call_async('roles_set', self.agent_id, 'coding')
        self.say('hello')
        with as_module(TESTER):
            context = self.kernel.snapshots.kernel_create_capture_context_atomic(CaptureSettings())
            try:
                frame = context.capture_frame()
            finally:
                self.kernel.snapshots.kernel_release_capture_context_atomic(context)
            await self.call_async('roles_set', self.agent_id, 'review')
            review_set = self.roles_in_feed()
            materialized = await self.kernel.snapshots.kernel_materialize_snapshot_async(frame, (), None, None)
            self.kernel.snapshots.kernel_set_snapshot_long_atomic(materialized, None)
        self.assertEqual(self.call_atomic('roles_identify', self.agent_id), ('coding', self.coding))
        await self.call_async('roles_set', self.agent_id, 'review')
        self.assertEqual(self.roles_in_feed(), review_set, 'набор заменён, не удвоен')
        self.assertEqual(set(review_set), {'review'})
        self.assertEqual(text(self.feed()[-1]), 'hello')

    async def test_skill_marker_before_role_is_not_its_identity(self):
        await self.call_async('roles_set', self.agent_id, 'coding')
        grant = Message((TextChunk('tool: shelf_read'),))
        with as_module(MODULE):
            grant.meta.set_many(AREA_SEMILOCAL, [('skill_name', 'example'), ('role_filepath', self.coding)])
            self.acts.kernel_insert_message_at_atomic(self.agent_id, 0, grant)
        self.assertEqual(self.call_atomic('roles_identify', self.agent_id), ('coding', self.coding))
        await self.call_async('roles_set', self.agent_id, 'review')
        self.assertNotIn(grant, self.feed())
        self.assertEqual(self.call_atomic('roles_identify', self.agent_id), ('review', self.review))

    async def test_first_role_goes_to_the_start_of_the_feed(self):
        self.say('hello')
        self.assertEqual(await self.call_async('roles_set', self.agent_id, 'coding'), ('coding', self.coding))
        feed = self.feed()
        self.assertEqual([meta(message, 'role') for message in feed[:2]], ['coding', 'coding'])
        self.assertEqual(text(feed[-1]), 'hello')
        self.assertEqual(self.call_atomic('roles_identify', self.agent_id), ('coding', self.coding))

    async def test_change_replaces_the_whole_set_and_keeps_extended_rights(self):
        await self.call_async('roles_set', self.agent_id, 'coding')
        self.say('delegated', extended=True)
        self.say('hello')
        await self.call_async('roles_set', self.agent_id, 'review')
        self.assertEqual(set(self.roles_in_feed()), {'review'}, 'права старой роли ушли целиком')
        self.assertIn('delegated', [text(message) for message in self.feed()], 'extended_tool переживает смену роли')
        self.assertEqual(self.call_atomic('roles_identify', self.agent_id), ('review', self.review))

    async def test_set_by_params_renders_the_prose(self):
        self.put_role('task.md', role_text('tasked', prose='Do {{task}}.\n'))
        await self.call_async('roles_set', self.agent_id, 'tasked', {'task': 'the thing'})
        self.assertIn('Do the thing.\n', [text(message) for message in self.feed()])

    async def test_remove(self):
        await self.call_async('roles_set', self.agent_id, 'coding')
        self.say('hello')
        self.assertIs(self.call_atomic('roles_remove', self.agent_id), True)
        self.assertEqual(self.roles_in_feed(), [])
        self.assertEqual([text(message) for message in self.feed()], ['hello'])
        self.assertIsNone(self.call_atomic('roles_identify', self.agent_id))
        self.assertIs(self.call_atomic('roles_remove', self.agent_id), False, 'снимать нечего')

    async def test_agent_without_role(self):
        self.say('hello')
        self.assertIsNone(self.call_atomic('roles_identify', self.agent_id))

    async def test_two_parallel_installs_leave_one_whole_set(self):
        self.say('hello')
        for _ in range(5):
            await asyncio.gather(self.call_async('roles_set', self.agent_id, 'coding'),
                                 self.call_async('roles_set', self.agent_id, 'review'))
            names = self.roles_in_feed()
            self.assertEqual(len(set(names)), 1, f'ровно один набор: {names}')
            sizes = {'coding': 2, 'review': 3}                # право + проза (+ additionalmessages у shelf_read)
            self.assertEqual(len(names), sizes[names[0]], f'набор целиком: {names}')

    async def test_unknown_role_changes_nothing(self):
        self.allow_loud('roles.role_not_found')
        await self.call_async('roles_set', self.agent_id, 'coding')
        with self.assertRaises(self.code('build.errors').RoleNotFoundError):
            await self.call_async('roles_set', self.agent_id, 'nobody')
        self.assertEqual(self.call_atomic('roles_identify', self.agent_id), ('coding', self.coding))

    async def test_public_function_classes(self):
        functions = {item.name: item for item in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        self.assertEqual(functions['roles_set'].function_class, FUNCTION_ASYNC)
        self.assertEqual(functions['roles_remove'].function_class, FUNCTION_ATOMIC)
        self.assertEqual(functions['roles_identify'].function_class, FUNCTION_ATOMIC)
