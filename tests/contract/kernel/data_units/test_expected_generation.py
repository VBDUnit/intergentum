# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ожидаемое поколение у операций над существующим сообщением (арх 040 §3 «Изменить, если не менялось»; ТЗ 2.6
часть I): восемь операций принимают именованный `expected_generation`; ядро сверяет его с поколением сообщения под
замком до события «перед»; несовпадение — `MessageGenerationMismatchError` с текущим поколением, сообщение не тронуто,
событий нет; не передан — поведение прежнее. Поколение растёт при любом изменении, включая мету."""
from kernel.activities import MessageGenerationMismatchError, REPLACE_ALL
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, MetaMutation, OP_SET
from tests._support.frames import as_module
from tests.contract.kernel.data_units._support import UnitsContractCase, text_message

OPERATIONS = ('kernel_replace_message_content_atomic', 'kernel_remove_message_atomic', 'kernel_append_chunk_atomic',
              'kernel_insert_chunk_at_atomic', 'kernel_remove_chunk_atomic', 'kernel_attach_chunk_by_id_atomic',
              'kernel_change_message_meta_atomic', 'kernel_concatenate_text_chunks_atomic')


class ExpectedGenerationTest(UnitsContractCase):
    def _feed(self):
        kernel = self.make_units_kernel()
        room_id, root = self.room(kernel)
        acts = kernel.activities
        with as_module('tester'):
            message_id = acts.kernel_add_message_atomic(root, Message((TextChunk('a'), TextChunk('b')), author=root))
            donor_id = acts.kernel_add_message_atomic(root, text_message('donor'))
        message = acts.kernel_get_message_atomic(root, message_id)
        donor_chunk = acts.kernel_get_message_atomic(root, donor_id).chunks_non_atomic()[0]
        return kernel, acts, root, message, donor_chunk

    def _calls(self, acts, root, message, donor_chunk):
        """Вызов каждой из восьми операций с `expected_generation` из `gen` — по одному на операцию."""
        mutation = MetaMutation(OP_SET, AREA_GLOBAL, 'k', 'tester', value=1992)
        return {
            'kernel_replace_message_content_atomic': lambda gen: acts.kernel_replace_message_content_atomic(
                root, message.id, text_message('new'), REPLACE_ALL, expected_generation=gen),
            'kernel_remove_message_atomic': lambda gen: acts.kernel_remove_message_atomic(
                root, message.id, expected_generation=gen),
            'kernel_append_chunk_atomic': lambda gen: acts.kernel_append_chunk_atomic(
                root, message.id, TextChunk('c'), expected_generation=gen),
            'kernel_insert_chunk_at_atomic': lambda gen: acts.kernel_insert_chunk_at_atomic(
                root, message.id, 0, TextChunk('z'), expected_generation=gen),
            'kernel_remove_chunk_atomic': lambda gen: acts.kernel_remove_chunk_atomic(
                root, message.id, 0, expected_generation=gen),
            'kernel_attach_chunk_by_id_atomic': lambda gen: acts.kernel_attach_chunk_by_id_atomic(
                root, message.id, donor_chunk.id, expected_generation=gen),
            'kernel_change_message_meta_atomic': lambda gen: acts.kernel_change_message_meta_atomic(
                root, message.id, mutation, expected_generation=gen),
            'kernel_concatenate_text_chunks_atomic': lambda gen: acts.kernel_concatenate_text_chunks_atomic(
                root, message.id, expected_generation=gen),
        }

    def test_all_eight_operations_take_the_keyword(self):
        kernel, acts, root, message, donor_chunk = self._feed()
        self.assertEqual(set(self._calls(acts, root, message, donor_chunk)), set(OPERATIONS))

    def test_matching_generation_applies_and_bumps(self):
        kernel, acts, root, message, donor_chunk = self._feed()
        calls = self._calls(acts, root, message, donor_chunk)
        for name in OPERATIONS:
            if name == 'kernel_remove_message_atomic':
                continue
            with self.subTest(name):
                gen = acts.kernel_get_generation_atomic(message)
                with as_module('tester'):
                    calls[name](gen)
                self.assertGreater(acts.kernel_get_generation_atomic(message), gen, 'поколение выросло')
        gen = acts.kernel_get_generation_atomic(message)
        with as_module('tester'):
            calls['kernel_remove_message_atomic'](gen)
        self.assertTrue(message.is_deleted)

    def test_stale_generation_refuses_without_touching_or_events(self):
        kernel, acts, root, message, donor_chunk = self._feed()
        calls = self._calls(acts, root, message, donor_chunk)
        seen = []
        for name in OPERATIONS:
            self.subscribe(kernel, f'before_{name}', lambda payload, n=name: seen.append(('before', n)))
            self.subscribe(kernel, f'after_{name}', lambda payload, n=name: seen.append(('after', n)))
        for name in OPERATIONS:
            with self.subTest(name):
                gen = acts.kernel_get_generation_atomic(message)
                chunks = message.chunks_non_atomic()
                with as_module('tester'), self.assertRaises(MessageGenerationMismatchError) as caught:
                    calls[name](gen - 1)
                self.assertEqual(caught.exception.current_generation, gen, 'ошибка несёт текущее поколение')
                self.assertEqual(acts.kernel_get_generation_atomic(message), gen, 'сообщение не тронуто')
                self.assertEqual(message.chunks_non_atomic(), chunks)
                self.assertFalse(message.is_deleted)
        self.assertEqual(seen, [], 'при отказе событий нет — ни «перед», ни «после»')

    def test_meta_change_bumps_generation_so_the_check_sees_it(self):
        kernel, acts, root, message, donor_chunk = self._feed()
        gen = acts.kernel_get_generation_atomic(message)
        with as_module('tester'):
            message.meta.set(AREA_GLOBAL, 'stage', 905)
        self.assertGreater(acts.kernel_get_generation_atomic(message), gen, 'мета — тоже изменение сообщения')
        with as_module('tester'), self.assertRaises(MessageGenerationMismatchError):
            acts.kernel_append_chunk_atomic(root, message.id, TextChunk('c'), expected_generation=gen)

    def test_none_keeps_the_old_behaviour(self):
        kernel, acts, root, message, donor_chunk = self._feed()
        with as_module('tester'):
            acts.kernel_append_chunk_atomic(root, message.id, TextChunk('c'))
            acts.kernel_append_chunk_atomic(root, message.id, TextChunk('d'), expected_generation=None)
        self.assertEqual(message.chunk_count_non_atomic(), 4)

    def test_generation_must_be_an_int(self):
        kernel, acts, root, message, donor_chunk = self._feed()
        for bad in (True, '3', 3.0):
            with self.subTest(bad), as_module('tester'), self.assertRaises(TypeError):
                acts.kernel_append_chunk_atomic(root, message.id, TextChunk('c'), expected_generation=bad)

    def test_check_happens_before_the_no_op_shortcut(self):
        """Склейка без соседних текстовых чанков — ноль без события; но устаревшее поколение — всё равно отказ:
        вызывающий просил «если не менялось», и оно менялось."""
        kernel, acts, root, message, donor_chunk = self._feed()
        with as_module('tester'):
            acts.kernel_concatenate_text_chunks_atomic(root, message.id)
        gen = acts.kernel_get_generation_atomic(message)
        with as_module('tester'):
            self.assertEqual(acts.kernel_concatenate_text_chunks_atomic(root, message.id, expected_generation=gen), 0)
            with self.assertRaises(MessageGenerationMismatchError):
                acts.kernel_concatenate_text_chunks_atomic(root, message.id, expected_generation=gen - 1)

    def test_live_objects_carry_the_keyword_too(self):
        kernel, acts, root, message, donor_chunk = self._feed()
        gen = acts.kernel_get_generation_atomic(message)
        with as_module('tester'):
            with self.assertRaises(MessageGenerationMismatchError):
                message.append_chunk_atomic(TextChunk('c'), expected_generation=gen - 1)
            message.append_chunk_atomic(TextChunk('c'), expected_generation=gen)
            with self.assertRaises(MessageGenerationMismatchError):
                message.remove_atomic(expected_generation=gen)
        activity = acts.kernel_get_activity_atomic(root)
        gen = acts.kernel_get_generation_atomic(message)
        with as_module('tester'):
            with self.assertRaises(MessageGenerationMismatchError):
                activity.replace_message_content_atomic(message.id, text_message('x'), REPLACE_ALL,
                                                        expected_generation=gen - 1)
            activity.remove_message_atomic(message.id, expected_generation=gen)
        self.assertTrue(message.is_deleted)
