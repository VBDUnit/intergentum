# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейство «сравнить поколение и изменить» (ТЗ `TZ_kernel_cas`, решения архитектора 23.10): двери
`kernel_cas_<операция>_atomic` и методы живых объектов `cas_<операция>_atomic`; первым аргументом — ожидаемое поколение
ТОГО объекта, который операция меняет (лента — поколение ленты, сообщение — поколение сообщения). Сверка под замком до
события «перед»: совпало — операция как обычная (те же проверки, своя пара событий), исход `CasOutcome(applied=True,
result, generation)`; не совпало — ничего не тронуто, событий нет, `CasOutcome(applied=False, None, текущее)`;
`bool(исход) == applied`. У прежних дверей параметра `expected_generation` больше нет. Поколение ленты растёт и от
правки любого её сообщения (лента — контейнер сообщений)."""
from kernel.activities import REPLACE_ALL
from kernel.entities.cas import CasOutcome
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from tests._support.frames import as_module
from tests.contract.kernel.data_units._support import UnitsContractCase, text_message

#: Двери сообщения: ожидается поколение сообщения.
MESSAGE_DOORS = ('kernel_cas_replace_message_content_atomic', 'kernel_cas_append_chunk_atomic',
                 'kernel_cas_insert_chunk_at_atomic', 'kernel_cas_remove_chunk_atomic',
                 'kernel_cas_attach_chunk_by_id_atomic', 'kernel_cas_concatenate_text_chunks_atomic')
#: Двери ленты: ожидается поколение ленты.
FEED_DOORS = ('kernel_cas_add_message_atomic', 'kernel_cas_insert_message_after_atomic',
              'kernel_cas_insert_message_at_atomic', 'kernel_cas_remove_message_atomic',
              'kernel_cas_replace_messages_by_indexes_atomic', 'kernel_cas_replace_feed_range_atomic',
              'kernel_cas_replace_messages_by_meta_atomic')
#: Прежние двери, у которых был `expected_generation`: параметра больше нет.
PLAIN_DOORS = ('kernel_replace_message_content_atomic', 'kernel_remove_message_atomic', 'kernel_append_chunk_atomic',
               'kernel_insert_chunk_at_atomic', 'kernel_remove_chunk_atomic', 'kernel_attach_chunk_by_id_atomic',
               'kernel_concatenate_text_chunks_atomic')


class CasCase(UnitsContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_units_kernel()

    def _feed(self):
        """Свежая комната с тремя сообщениями (ядро в процессе одно — комната на каждую проверку)."""
        kernel = self.kernel
        room_id, root = self.room(kernel)
        acts = kernel.activities
        with as_module('tester'):
            message_id = acts.kernel_add_message_atomic(root, Message((TextChunk('a'), TextChunk('b')), author=root))
            donor_id = acts.kernel_add_message_atomic(root, text_message('donor'))
            marked = text_message('marked')
            marked.meta.set(AREA_GLOBAL, 'mark', 905)
            acts.kernel_add_message_atomic(root, marked)
        message = acts.kernel_get_message_atomic(root, message_id)
        donor = acts.kernel_get_message_atomic(root, donor_id)
        return kernel, acts, root, message, donor

    def message_calls(self, acts, root, message, donor):
        chunk = donor.chunks_non_atomic()[0]
        return {
            'kernel_cas_replace_message_content_atomic': lambda gen: acts.kernel_cas_replace_message_content_atomic(
                gen, root, message.id, text_message('new'), REPLACE_ALL),
            'kernel_cas_append_chunk_atomic': lambda gen: acts.kernel_cas_append_chunk_atomic(
                gen, root, message.id, TextChunk('c')),
            'kernel_cas_insert_chunk_at_atomic': lambda gen: acts.kernel_cas_insert_chunk_at_atomic(
                gen, root, message.id, 0, TextChunk('z')),
            'kernel_cas_remove_chunk_atomic': lambda gen: acts.kernel_cas_remove_chunk_atomic(gen, root, message.id, 0),
            'kernel_cas_attach_chunk_by_id_atomic': lambda gen: acts.kernel_cas_attach_chunk_by_id_atomic(
                gen, root, message.id, chunk.id),
            'kernel_cas_concatenate_text_chunks_atomic': lambda gen: acts.kernel_cas_concatenate_text_chunks_atomic(
                gen, root, message.id),
        }

    def feed_calls(self, acts, root, message, donor):
        return {
            'kernel_cas_add_message_atomic': lambda gen: acts.kernel_cas_add_message_atomic(gen, root, text_message('x')),
            'kernel_cas_insert_message_after_atomic': lambda gen: acts.kernel_cas_insert_message_after_atomic(
                gen, root, message.id, text_message('after')),
            'kernel_cas_insert_message_at_atomic': lambda gen: acts.kernel_cas_insert_message_at_atomic(
                gen, root, 0, text_message('first')),
            'kernel_cas_remove_message_atomic': lambda gen: acts.kernel_cas_remove_message_atomic(gen, root, donor.id),
            'kernel_cas_replace_messages_by_indexes_atomic': lambda gen:
                acts.kernel_cas_replace_messages_by_indexes_atomic(gen, root, 0, 0, (text_message('head'),)),
            'kernel_cas_replace_feed_range_atomic': lambda gen: acts.kernel_cas_replace_feed_range_atomic(
                gen, root, message.id, message.id, (text_message('range'),)),
            'kernel_cas_replace_messages_by_meta_atomic': lambda gen: acts.kernel_cas_replace_messages_by_meta_atomic(
                gen, root, 'mark', (text_message('remarked'),), False),
        }


class MessageCasTest(CasCase):
    def test_every_message_door_exists(self):
        kernel, acts, root, message, donor = self._feed()
        self.assertEqual(set(self.message_calls(acts, root, message, donor)), set(MESSAGE_DOORS))

    def test_matching_generation_applies_and_bumps(self):
        for name in MESSAGE_DOORS:
            with self.subTest(name):
                kernel, acts, root, message, donor = self._feed()
                gen = message.generation_atomic()
                with as_module('tester'):
                    outcome = self.message_calls(acts, root, message, donor)[name](gen)
                self.assertIsInstance(outcome, CasOutcome)
                self.assertTrue(outcome.applied)
                self.assertTrue(outcome)
                self.assertGreater(message.generation_atomic(), gen)
                self.assertEqual(outcome.generation, message.generation_atomic())

    def test_stale_generation_refuses_without_touching_or_events(self):
        for name in MESSAGE_DOORS:
            with self.subTest(name):
                kernel, acts, root, message, donor = self._feed()
                seen = []
                self.subscribe(kernel, f'before_{name}', lambda payload: seen.append('before'))
                self.subscribe(kernel, f'after_{name}', lambda payload: seen.append('after'))
                gen = message.generation_atomic()
                chunks = message.chunks_non_atomic()
                with as_module('tester'):
                    outcome = self.message_calls(acts, root, message, donor)[name](gen - 1)
                self.assertFalse(outcome)
                self.assertEqual((outcome.applied, outcome.result, outcome.generation), (False, None, gen))
                self.assertEqual(message.generation_atomic(), gen, 'сообщение не тронуто')
                self.assertEqual(message.chunks_non_atomic(), chunks)
                self.assertEqual(seen, [], 'при отказе событий нет')

    def test_meta_change_bumps_the_message_generation(self):
        kernel, acts, root, message, donor = self._feed()
        gen = message.generation_atomic()
        with as_module('tester'):
            message.meta.set(AREA_GLOBAL, 'stage', 905)
            self.assertFalse(acts.kernel_cas_append_chunk_atomic(gen, root, message.id, TextChunk('c')))

    def test_check_happens_before_the_no_op_shortcut(self):
        """Склейка без соседних текстовых — ноль без события; но устаревшее поколение — всё равно отказ."""
        kernel, acts, root, message, donor = self._feed()
        with as_module('tester'):
            acts.kernel_concatenate_text_chunks_atomic(root, message.id)
            gen = message.generation_atomic()
            self.assertEqual(acts.kernel_cas_concatenate_text_chunks_atomic(gen, root, message.id).result, 0)
            self.assertFalse(acts.kernel_cas_concatenate_text_chunks_atomic(gen - 1, root, message.id))

    def test_generation_must_be_an_int(self):
        kernel, acts, root, message, donor = self._feed()
        for bad in (True, '3', 3.0, None):
            with self.subTest(bad), as_module('tester'), self.assertRaises(TypeError):
                acts.kernel_cas_append_chunk_atomic(bad, root, message.id, TextChunk('c'))

    def test_live_message_methods(self):
        kernel, acts, root, message, donor = self._feed()
        gen = message.generation_atomic()
        with as_module('tester'):
            self.assertFalse(message.cas_append_chunk_atomic(gen - 1, TextChunk('c')))
            self.assertTrue(message.cas_append_chunk_atomic(gen, TextChunk('c')))
            self.assertFalse(message.cas_remove_atomic(gen), 'поколение сообщения уже другое')
            self.assertFalse(message.is_deleted)
            self.assertTrue(message.cas_remove_atomic(message.generation_atomic()))
        self.assertTrue(message.is_deleted)


class FeedCasTest(CasCase):
    def test_every_feed_door_exists(self):
        kernel, acts, root, message, donor = self._feed()
        self.assertEqual(set(self.feed_calls(acts, root, message, donor)), set(FEED_DOORS))

    def test_matching_feed_generation_applies(self):
        for name in FEED_DOORS:
            with self.subTest(name):
                kernel, acts, root, message, donor = self._feed()
                gen = acts.kernel_get_feed_generation_atomic(root)
                length = acts.kernel_get_feed_length_atomic(root)
                with as_module('tester'):
                    outcome = self.feed_calls(acts, root, message, donor)[name](gen)
                self.assertTrue(outcome.applied, name)
                self.assertGreater(acts.kernel_get_feed_generation_atomic(root), gen)
                self.assertEqual(outcome.generation, acts.kernel_get_feed_generation_atomic(root))
                self.assertNotEqual((acts.kernel_get_feed_length_atomic(root), outcome.result), (length, None))

    def test_stale_feed_generation_refuses_without_touching_or_events(self):
        for name in FEED_DOORS:
            with self.subTest(name):
                kernel, acts, root, message, donor = self._feed()
                seen = []
                self.subscribe(kernel, f'before_{name}', lambda payload: seen.append('before'))
                self.subscribe(kernel, f'after_{name}', lambda payload: seen.append('after'))
                gen = acts.kernel_get_feed_generation_atomic(root)
                before = acts.kernel_get_feed_messages_non_atomic(root)
                with as_module('tester'):
                    outcome = self.feed_calls(acts, root, message, donor)[name](gen - 1)
                self.assertEqual((outcome.applied, outcome.result, outcome.generation), (False, None, gen))
                self.assertEqual(acts.kernel_get_feed_messages_non_atomic(root), before, 'лента не тронута')
                self.assertEqual(seen, [], 'при отказе событий нет')

    def test_editing_a_message_moves_the_feed_generation(self):
        """Лента — контейнер своих сообщений: правка сообщения (чанк, мета) сдвигает поколение ленты — CAS ленты после
        неё отказывает. На этом стоит «добавить ответ, только если слот ребёнка ещё пуст»."""
        kernel, acts, root, message, donor = self._feed()
        for edit in (lambda: message.append_chunk_atomic(TextChunk('c')),
                     lambda: message.meta.set(AREA_GLOBAL, 'stage', 509)):
            gen = acts.kernel_get_feed_generation_atomic(root)
            with as_module('tester'):
                edit()
                self.assertFalse(acts.kernel_cas_add_message_atomic(gen, root, text_message('late')))

    def test_two_removal_forms_check_different_objects(self):
        """«Удалить, если лента не менялась» отказывает после правки соседа; «если сообщение не менялось» — нет."""
        kernel, acts, root, message, donor = self._feed()
        feed_gen = acts.kernel_get_feed_generation_atomic(root)
        message_gen = message.generation_atomic()
        with as_module('tester'):
            donor.append_chunk_atomic(TextChunk('neighbour edit'))
            self.assertFalse(acts.kernel_cas_remove_message_atomic(feed_gen, root, message.id))
            self.assertTrue(message.cas_remove_atomic(message_gen))
        self.assertTrue(message.is_deleted)

    def test_events_join_the_feed_sets(self):
        from kernel.activities import MESSAGE_ADDED_EVENTS, MESSAGE_CHANGED_EVENTS
        self.assertIn('after_kernel_cas_add_message_atomic', MESSAGE_ADDED_EVENTS)
        for name in FEED_DOORS[1:] + MESSAGE_DOORS:
            with self.subTest(name):
                self.assertIn(f'after_{name}', MESSAGE_CHANGED_EVENTS)

    def test_feed_changes_reads_cas_payloads(self):
        from kernel.activities import feed_changes
        kernel, acts, root, message, donor = self._feed()
        caught = []
        for name in ('kernel_cas_remove_message_atomic', 'kernel_cas_insert_message_at_atomic'):
            self.subscribe(kernel, f'after_{name}', lambda payload: caught.extend(feed_changes(payload)))
        with as_module('tester'):
            acts.kernel_cas_remove_message_atomic(acts.kernel_get_feed_generation_atomic(root), root, donor.id)
            acts.kernel_cas_insert_message_at_atomic(acts.kernel_get_feed_generation_atomic(root), root, 0,
                                                     text_message('head'))
        self.assertEqual([change.kind for _activity, change in caught], ['removed', 'inserted'])


class PlainDoorsTest(CasCase):
    def test_plain_doors_no_longer_take_expected_generation(self):
        kernel, acts, root, message, donor = self._feed()
        for name in PLAIN_DOORS:
            with self.subTest(name), as_module('tester'), self.assertRaises(TypeError):
                getattr(acts, name)(root, message.id, expected_generation=1)

    def test_universal_generation_door_is_gone(self):
        kernel, acts, root, message, donor = self._feed()
        self.assertFalse(hasattr(acts, 'kernel_get_generation_atomic'))
        self.assertEqual(acts.kernel_get_message_generation_atomic(root, message.id), message.generation_atomic())


class MessageMetaCasTest(CasCase):
    """Вердикт В4 (а): `kernel_cas_change_message_meta_atomic(ожидаемое поколение сообщения, активность, сообщение,
    мутация)` — сверка поколения сообщения и та же механика меты (мутация применяется как у обычной двери, в том
    числе её `compare_exchange`); метода у `Meta` нет."""
    DOOR = 'kernel_cas_change_message_meta_atomic'

    def test_matching_generation_applies_the_mutation(self):
        from kernel.entities.meta import MetaMutation, OP_SET
        kernel, acts, root, message, donor = self._feed()
        gen = message.generation_atomic()
        with as_module('tester'):
            outcome = acts.kernel_cas_change_message_meta_atomic(
                gen, root, message.id, MetaMutation(OP_SET, AREA_GLOBAL, 'stage', 'tester', value=1992))
        self.assertTrue(outcome)
        self.assertEqual(message.meta.get(AREA_GLOBAL, 'stage'), 1992)
        self.assertEqual(outcome.generation, message.generation_atomic())

    def test_stale_generation_refuses_without_events(self):
        from kernel.entities.meta import MetaMutation, OP_SET
        kernel, acts, root, message, donor = self._feed()
        seen = []
        self.subscribe(kernel, f'before_{self.DOOR}', lambda payload: seen.append('before'))
        self.subscribe(kernel, f'after_{self.DOOR}', lambda payload: seen.append('after'))
        gen = message.generation_atomic()
        with as_module('tester'):
            outcome = acts.kernel_cas_change_message_meta_atomic(
                gen - 1, root, message.id, MetaMutation(OP_SET, AREA_GLOBAL, 'stage', 'tester', value=1992))
        self.assertEqual((outcome.applied, outcome.result, outcome.generation), (False, None, gen))
        self.assertFalse(message.meta.has(AREA_GLOBAL, 'stage'))
        self.assertEqual(seen, [])

    def test_it_wraps_the_compare_exchange_of_the_meta(self):
        """Мутация — `compare_exchange` меты: поколение совпало — мета решает сама по значению ключа."""
        from kernel.entities.meta import MetaMutation, OP_COMPARE_EXCHANGE
        kernel, acts, root, message, donor = self._feed()
        with as_module('tester'):
            message.meta.set(AREA_GLOBAL, 'stage', 509)
            swap = MetaMutation(OP_COMPARE_EXCHANGE, AREA_GLOBAL, 'stage', 'tester', value=905, comparand=509)
            self.assertTrue(acts.kernel_cas_change_message_meta_atomic(message.generation_atomic(), root, message.id,
                                                                       swap))
            self.assertEqual(message.meta.get(AREA_GLOBAL, 'stage'), 905)
            stale_value = MetaMutation(OP_COMPARE_EXCHANGE, AREA_GLOBAL, 'stage', 'tester', value=1, comparand=509)
            acts.kernel_cas_change_message_meta_atomic(message.generation_atomic(), root, message.id, stale_value)
        self.assertEqual(message.meta.get(AREA_GLOBAL, 'stage'), 905, 'значение ключа не совпало — мета не тронула')

    def test_events_join_the_feed_and_meta_sets_and_the_context_has_the_door(self):
        from kernel.activities import MESSAGE_CHANGED_EVENTS
        from kernel.modules.context import ModuleContext
        from kernel.snapshots.manager import META_CHANGED_EVENTS
        self.assertIn(f'after_{self.DOOR}', MESSAGE_CHANGED_EVENTS)
        self.assertIn(f'after_{self.DOOR}', META_CHANGED_EVENTS, 'журнал меты снимков слышит и CAS-дверь')
        self.assertTrue(callable(getattr(ModuleContext, self.DOOR)))
