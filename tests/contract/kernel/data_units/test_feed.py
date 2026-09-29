# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.7 §3.5: пачечная вставка — один повод; вето «перед добавлением»; удалённое сообщение живо у держателя
с флагом; `max_count` — потолок; снимок неизменен после мутаций и сериализуем структурой; итерации по живой нет."""
from kernel.activities import ActivityNotFoundError, FeedRangeError, MessageNotFoundError
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message, MessageSnapshot
from kernel.entities.meta import AREA_GLOBAL
from kernel.events import EventVetoedError, HandlerResult
from tests.contract.kernel.data_units._support import UnitsContractCase, as_module, text_message


class FeedMutationTest(UnitsContractCase):
    def test_batch_insert_is_one_event_pair_and_all_or_nothing(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        _, other = self.room(kernel)
        before, after = [], []
        self.subscribe(kernel, 'before_kernel_add_multi_messages_atomic', lambda p: before.append(p))
        self.subscribe(kernel, 'after_kernel_add_multi_messages_atomic', lambda p: after.append(p))
        with as_module('a'):
            ids = acts.kernel_add_multi_messages_atomic(((root, text_message('1')), (other, text_message('2')),
                                                         (root, text_message('3'))))
        self.assertEqual(len(ids), 3)
        self.assertEqual((len(before), len(after)), (1, 1), 'одна пачка — одна пара событий')
        self.assertEqual(acts.kernel_get_feed_length_atomic(root), 3, 'первое сообщение комнаты + два')
        self.assertEqual(acts.kernel_get_feed_length_atomic(other), 2)
        with as_module('a'):
            with self.assertRaises(ActivityNotFoundError):
                acts.kernel_add_multi_messages_atomic(((root, text_message('x')), (None, text_message('y'))))
        self.assertEqual(acts.kernel_get_feed_length_atomic(root), 3, 'либо все, либо ни одной')

    def test_veto_before_add_means_not_added_and_error_to_the_caller(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        self.subscribe(kernel, 'before_kernel_add_message_atomic', lambda p: HandlerResult.veto('права'))
        with as_module('a'):
            with self.assertRaises(EventVetoedError) as caught:
                acts.kernel_add_message_atomic(root, text_message('x'))
        self.assertIn('права', str(caught.exception))
        self.assertEqual(acts.kernel_get_feed_length_atomic(root), 1, 'только первое сообщение комнаты от ядра')

    def test_removed_message_stays_alive_at_holders_with_a_flag(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        seen = []
        self.subscribe(kernel, 'after_kernel_remove_message_atomic', lambda p: seen.append(p))
        with as_module('a'):
            mid = acts.kernel_add_message_atomic(root, text_message('x'))
            live = acts.kernel_get_message_atomic(root, mid)
            self.assertFalse(live.is_deleted)
            acts.kernel_remove_message_atomic(root, mid)
            with self.assertRaises(MessageNotFoundError):
                acts.kernel_get_message_atomic(root, mid)
        self.assertTrue(live.is_deleted)
        self.assertEqual(live.chunks_non_atomic()[0].text, 'x', 'объект жив у держателя')
        self.assertEqual(seen[0].message_id, mid)
        with as_module('a'):
            live.meta.set(AREA_GLOBAL, 'k', 1)               # мета удалённого мутирует без событий ядра, не падает

    def test_insert_after_anchor_and_at_index_and_replace_or_add(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        with as_module('a'):
            a = acts.kernel_add_message_atomic(root, text_message('a'))
            c = acts.kernel_add_message_atomic(root, text_message('c'))
            b = acts.kernel_insert_message_after_atomic(root, a, text_message('b'))
            z = acts.kernel_insert_message_at_atomic(root, 0, text_message('z'))
            texts = [m.chunks_non_atomic()[0].text for m in acts.kernel_get_feed_messages_non_atomic(root) if m.author != room_id]
            self.assertEqual(texts, ['z', 'a', 'b', 'c'])
            replaced = acts.kernel_replace_or_add_message_atomic(root, b, text_message('B'))
            self.assertEqual(replaced, b, 'замена сохраняет id')
            added = acts.kernel_replace_or_add_message_atomic(root, None, text_message('d'))
            texts = [m.chunks_non_atomic()[0].text for m in acts.kernel_get_feed_messages_non_atomic(root) if m.author != room_id]
            self.assertEqual(texts, ['z', 'a', 'B', 'c', 'd'])
            self.assertNotIn(added, (z, a, b, c))
            with self.assertRaises(MessageNotFoundError):
                acts.kernel_insert_message_after_atomic(root, added.__class__.generate(), text_message('q'))

    def test_replace_feed_range_by_anchors_keeps_what_came_after(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        with as_module('a'):
            ids = [acts.kernel_add_message_atomic(root, text_message(t)) for t in 'abcde']
            new_ids = acts.kernel_replace_feed_range_atomic(root, ids[1], ids[3], (text_message('X'), text_message('Y')))
            texts = [m.chunks_non_atomic()[0].text for m in acts.kernel_get_feed_messages_non_atomic(root) if m.author != room_id]
            self.assertEqual(texts, ['a', 'X', 'Y', 'e'])
            self.assertEqual(len(new_ids), 2)
            with self.assertRaises(FeedRangeError):
                acts.kernel_replace_feed_range_atomic(root, ids[1], ids[4], ())     # якорь исчез — отказ целиком
            self.assertEqual(len(acts.kernel_get_feed_messages_non_atomic(root)), 5)

    def test_replace_by_meta_prefix_and_by_indexes(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        with as_module('roles'):
            # Как модуль ролей: ролевые сообщения вставляются в начало ленты (перед первым сообщением комнаты).
            for index, (text, role) in enumerate((('r1', True), ('r2', True), ('task', False), ('r3', True))):
                message = text_message(text)
                if role:
                    message.meta.set(AREA_GLOBAL, 'role', 'x')
                acts.kernel_insert_message_at_atomic(root, index, message)
            replacement = text_message('R')
            replacement.meta.set(AREA_GLOBAL, 'role', 'y')
            acts.kernel_replace_messages_by_meta_atomic(root, 'role', (replacement,))
            texts = [m.chunks_non_atomic()[0].text for m in acts.kernel_get_feed_messages_non_atomic(root) if m.author != room_id]
            self.assertEqual(texts, ['R', 'task', 'r3'], 'до первого сообщения без ключа')
            acts.kernel_replace_messages_by_meta_atomic(root, 'role', (), stop_when_key_not_found=False)
            texts = [m.chunks_non_atomic()[0].text for m in acts.kernel_get_feed_messages_non_atomic(root) if m.author != room_id]
            self.assertEqual(texts, ['task'])
            acts.kernel_replace_messages_by_indexes_atomic(root, 0, 1, (text_message('t1'), text_message('t2')))
            texts = [m.chunks_non_atomic()[0].text for m in acts.kernel_get_feed_messages_non_atomic(root) if m.author != room_id]
            self.assertEqual(texts, ['t1', 't2'])


class FeedReadingTest(UnitsContractCase):
    def test_live_selection_respects_max_count_as_a_ceiling(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        with as_module('a'):
            for i in range(5):
                acts.kernel_add_message_atomic(root, text_message(str(i)))
        self.assertEqual(len(acts.kernel_get_feed_messages_non_atomic(root, 0, 3)), 3)
        self.assertEqual(len(acts.kernel_get_feed_messages_non_atomic(root, 3, 100)), 3, 'потолок, не точное число')
        self.assertEqual(len(acts.kernel_get_feed_messages_non_atomic(root, 9, 100)), 0)
        self.assertEqual(len(acts.kernel_get_feed_messages_non_atomic(root)), 6, 'первое сообщение комнаты + пять')
        self.assertIsInstance(acts.kernel_get_feed_messages_non_atomic(root), tuple)
        with self.assertRaises(TypeError):
            acts.kernel_get_feed_messages_non_atomic(root, count=2)       # имя параметра — max_count

    def test_snapshot_is_self_contained_and_does_not_change_after_mutations(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        binary = acts.kernel_create_binary_chunk_from_bytes_atomic(b'\x00' * 200, extension='bin')
        with as_module('a'):
            mid = acts.kernel_add_message_atomic(root, Message((TextChunk('t'), binary)))
            live = acts.kernel_get_message_atomic(root, mid)
            live.meta.set(AREA_GLOBAL, 'k', 1)
            snapshot = acts.kernel_get_feed_snapshot_non_atomic(root)
            live.meta.set(AREA_GLOBAL, 'k', 2)
            acts.kernel_append_chunk_atomic(root, mid, TextChunk('later'))
            acts.kernel_add_message_atomic(root, text_message('second'))
        self.assertEqual(len(snapshot.messages), 2, 'первое сообщение комнаты и добавленное')
        message = snapshot.messages[1]
        self.assertIsInstance(message, MessageSnapshot)
        self.assertEqual(dict((k.name, v) for k, v in message.meta)['k'], 1, 'снимок меты — копия, не ссылка')
        self.assertEqual(len(message.chunks), 2)
        self.assertIs(message.chunks[1], binary, 'чанки неизменяемы — входят как есть')
        light = acts.kernel_get_feed_snapshot_non_atomic(root, light=True)
        stub = light.messages[1].chunks[1]
        self.assertIsNot(stub, binary)
        self.assertEqual((stub.id, stub.size), (binary.id, 200))
        with self.assertRaises(AttributeError):
            snapshot.messages = ()
        self._assert_plain_structure(snapshot.as_tuple())

    def _assert_plain_structure(self, value):
        """Структура кортежей: только замкнутый набор значений и идентификаторы, без живых объектов."""
        import datetime
        import decimal
        import fractions
        from kernel.entities.identifiers import Identifier
        if isinstance(value, (tuple, list)):
            for item in value:
                self._assert_plain_structure(item)
        elif isinstance(value, dict):
            for k, v in value.items():
                self._assert_plain_structure(k)
                self._assert_plain_structure(v)
        else:
            self.assertIsInstance(value, (str, int, float, bool, type(None), decimal.Decimal, fractions.Fraction,
                                          datetime.datetime, datetime.timedelta, Identifier, bytes))

    def test_no_iteration_over_the_live_feed(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        feed = acts._feed_of(root)                       # приватный тип; наружу не отдаётся
        with self.assertRaises(TypeError):
            iter(feed)
        info = acts.kernel_get_activity_info_atomic(root)
        self.assertFalse(hasattr(info, 'feed'), 'инфо-снимок ленту не отдаёт')

    def test_generation_grows_with_every_mutation_and_message_generation_ticks_on_meta(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        g0 = acts.kernel_get_generation_atomic(root)
        with as_module('a'):
            mid = acts.kernel_add_message_atomic(root, text_message('x'))
            g1 = acts.kernel_get_generation_atomic(root)
            self.assertGreater(g1, g0)
            live = acts.kernel_get_message_atomic(root, mid)
            live.meta.set(AREA_GLOBAL, 'k', 1)
        pairs = acts.kernel_get_feed_generations_atomic(root)
        self.assertEqual(pairs[1][0], mid, 'нулевое — первое сообщение комнаты')
        self.assertEqual(pairs[1][1], live.change_counter)
        self.assertGreater(acts.kernel_get_generation_atomic(root), g1, 'тик сообщения поднимается к ленте')
        self.assertEqual(acts.kernel_get_generation_atomic(room_id), acts.kernel_get_generation_atomic(root),
                         'поколение комнаты = поколение ленты корневой (лента одна)')
