# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Лента — живой объект (ТЗ `TZ_kernel_cas` §2, решение архитектора 23.10, вариант А): `activity.feed` — вид ленты с
методами-делегатами в операции менеджера (реализация одна) и своим поколением; методы ленты у активности сняты.
Комната и её корневая делят одну ленту, а событие ленты несёт id того, через кого обратились, — поэтому вид привязан к
активности: у комнаты и корневой два вида над одной лентой, поколение общее."""
from kernel.entities.chunks import TextChunk
from tests._support.frames import as_module
from tests.contract.kernel.data_units._support import UnitsContractCase, text_message

#: Методы ленты: переехали с активности на вид ленты.
FEED_METHODS = ('add_message_atomic', 'insert_message_after_atomic', 'insert_message_at_atomic', 'remove_message_atomic',
                'replace_message_content_atomic', 'replace_or_add_message_atomic', 'replace_range_atomic',
                'replace_messages_by_meta_atomic', 'replace_messages_by_indexes_atomic', 'get_message_atomic',
                'get_message_at_atomic', 'messages_non_atomic', 'snapshot_non_atomic', 'length_atomic',
                'generations_atomic', 'find_messages_atomic', 'find_messages_iterative_non_atomic',
                'generation_atomic')
FEED_CAS_METHODS = ('cas_add_message_atomic', 'cas_insert_message_after_atomic', 'cas_insert_message_at_atomic',
                    'cas_remove_message_atomic', 'cas_replace_messages_by_indexes_atomic', 'cas_replace_range_atomic',
                    'cas_replace_messages_by_meta_atomic')
#: Имена, которых у активности больше нет (переехали на ленту; поколение активности врало — это было поколение ленты).
GONE_FROM_ACTIVITY = ('add_message_atomic', 'insert_message_after_atomic', 'insert_message_at_atomic',
                      'remove_message_atomic', 'replace_message_content_atomic', 'replace_or_add_message_atomic',
                      'replace_feed_range_atomic', 'replace_messages_by_meta_atomic',
                      'replace_messages_by_indexes_atomic', 'get_message_atomic', 'get_message_at_atomic',
                      'messages_non_atomic', 'feed_snapshot_non_atomic', 'feed_length_atomic',
                      'feed_generations_atomic', 'find_messages_atomic', 'find_messages_iterative_non_atomic',
                      'generation_atomic')


class FeedObjectTest(UnitsContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_units_kernel()
        self.room_id, self.root = self.room(self.kernel)
        self.acts = self.kernel.activities
        self.agent_id = self.agent(self.kernel, self.room_id)

    def test_feed_methods_moved_from_the_activity(self):
        activity = self.acts.kernel_get_activity_atomic(self.agent_id)
        for name in FEED_METHODS + FEED_CAS_METHODS:
            with self.subTest(name):
                self.assertTrue(callable(getattr(activity.feed, name)))
        for name in GONE_FROM_ACTIVITY:
            with self.subTest(name):
                self.assertFalse(hasattr(activity, name), f'{name} — метод ленты, не активности')

    def test_feed_view_delegates_to_the_same_operations(self):
        feed = self.acts.kernel_get_activity_atomic(self.agent_id).feed
        with as_module('tester'):
            message_id = feed.add_message_atomic(text_message('one'))
        self.assertEqual(feed.length_atomic(), 1)
        self.assertEqual(feed.get_message_atomic(message_id).id, message_id)
        self.assertEqual(self.acts.kernel_get_feed_length_atomic(self.agent_id), 1)
        self.assertEqual(feed.generation_atomic(), self.acts.kernel_get_feed_generation_atomic(self.agent_id))
        self.assertEqual([m.chunks[0].text for m in feed.snapshot_non_atomic().messages], ['one'])

    def test_feed_cas_add_uses_the_feed_generation(self):
        feed = self.acts.kernel_get_activity_atomic(self.agent_id).feed
        gen = feed.generation_atomic()
        with as_module('tester'):
            self.assertTrue(feed.cas_add_message_atomic(gen, text_message('first')))
            self.assertFalse(feed.cas_add_message_atomic(gen, text_message('stale')))
        self.assertEqual(feed.length_atomic(), 1)

    def test_room_and_root_views_share_one_generation_and_keep_their_ids_in_events(self):
        room = self.acts.kernel_get_activity_atomic(self.room_id)
        root = self.acts.kernel_get_activity_atomic(self.root)
        self.assertEqual(room.feed.generation_atomic(), root.feed.generation_atomic())
        seen = []
        self.subscribe(self.kernel, 'after_kernel_add_message_atomic', lambda payload: seen.append(payload.activity_id))
        with as_module('tester'):
            room.feed.add_message_atomic(text_message('via room'))
            root.feed.add_message_atomic(text_message('via root'))
        self.assertEqual(seen, [self.room_id, self.root], 'событие несёт того, через кого обратились')
        self.assertEqual(room.feed.generation_atomic(), root.feed.generation_atomic())
        self.assertEqual(room.feed.length_atomic(), 2)

    def test_message_edit_moves_the_feed_generation(self):
        feed = self.acts.kernel_get_activity_atomic(self.agent_id).feed
        with as_module('tester'):
            message = feed.get_message_atomic(feed.add_message_atomic(text_message('m')))
            gen = feed.generation_atomic()
            message.append_chunk_atomic(TextChunk('more'))
        self.assertGreater(feed.generation_atomic(), gen)
