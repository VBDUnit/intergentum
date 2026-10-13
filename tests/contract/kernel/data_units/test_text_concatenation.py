# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Склейка соседних текстовых чанков (вердикт к отчёту 1.15б, вопрос 3): чистая функция над набором чанков, обёртка у
сообщения (операция ядра с парой событий), опция автосклейки у «добавить чанк» — по умолчанию выключена.

Правило «тупо»: все соседние текстовые чанки сливаются в один; границы, которые склейка не пересекает, — бинарный чанк,
смена расширения или подсказки типа, чанк с собственной метой (его мета — данные, терять их молча нельзя; свою мету
отдаёт только первый чанк ряда, он же даёт расширение и подсказку)."""
from kernel.entities.chunks import TextChunk, concatenate_text_chunks
from kernel.entities.message import Message, MessageNotInFeedError
from kernel.entities.meta import AREA_GLOBAL
from tests.contract.kernel.data_units._support import UnitsContractCase, as_module


class ConcatenateFunctionTest(UnitsContractCase):
    def test_adjacent_text_chunks_merge_and_boundaries_hold(self):
        kernel = self.make_units_kernel()
        binary = kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'\x05' * 9, extension='bin')
        single = TextChunk('one')
        chunks = (TextChunk('a'), TextChunk('b'), TextChunk('c'), binary, single, TextChunk('x', extension='md'),
                  TextChunk('y', extension='md'), TextChunk('z', type_hint='code'))
        out = concatenate_text_chunks(chunks)
        self.assertEqual([getattr(c, 'text', None) for c in out], ['abc', None, 'one', 'xy', 'z'])
        self.assertIs(out[1], binary, 'бинарный — граница и едет как есть')
        self.assertIs(out[2], single, 'одиночный текстовый — тот же объект, без копии')
        self.assertEqual(out[3].extension, 'md')
        self.assertEqual(out[4].type_hint, 'code', 'смена подсказки типа — граница')
        self.assertEqual(concatenate_text_chunks(()), ())

    def test_merged_chunk_inherits_the_born_id_of_the_first(self):
        """ТЗ 1.15ж, пакет 6.24 (вердикт 8.2, старые-11): склейка наследует рождённый id первого чанка ряда (мета
        получателя по id не теряется); не рождённый — склейка рождает свой."""
        self.make_units_kernel()                      # рождение id — актами времени и случайности
        first = TextChunk('19')
        born = first.id
        out = concatenate_text_chunks((first, TextChunk('92')))
        self.assertEqual(out[0].id, born)
        lazy = concatenate_text_chunks((TextChunk('09'), TextChunk('05')))
        self.assertIsNotNone(lazy[0].id)

    def test_meta_of_the_first_chunk_is_kept_and_a_chunk_with_meta_starts_a_new_run(self):
        first = TextChunk('x')
        with as_module('m'):
            first.meta.set(AREA_GLOBAL, 'k', 1)
        tagged = TextChunk('t')
        with as_module('m'):
            tagged.meta.set(AREA_GLOBAL, 'k', 2)
        out = concatenate_text_chunks((first, TextChunk('y'), tagged, TextChunk('u')))
        self.assertEqual([c.text for c in out], ['xy', 'tu'])
        self.assertEqual(out[0].meta.get(AREA_GLOBAL, 'k'), 1, 'мета первого чанка ряда переезжает на склейку')
        self.assertEqual(out[1].meta.get(AREA_GLOBAL, 'k'), 2, 'чанк со своей метой не поглощается — начинает ряд')


class AppendWithConcatenationTest(UnitsContractCase):
    def _message(self, kernel):
        _, root = self.room(kernel)
        with as_module('a'):
            mid = kernel.activities.kernel_add_message_atomic(root, Message((TextChunk('hello'),)))
        return root, mid, kernel.activities.kernel_get_message_atomic(root, mid)

    def test_default_append_keeps_chunks_apart(self):
        kernel = self.make_units_kernel()
        root, mid, live = self._message(kernel)
        with as_module('a'):
            live.append_chunk_atomic(TextChunk(' world'))
        self.assertEqual([c.text for c in live.chunks_non_atomic()], ['hello', ' world'])

    def test_append_with_concatenate_merges_into_the_last_text_chunk(self):
        kernel = self.make_units_kernel()
        root, mid, live = self._message(kernel)
        seen = []
        self.subscribe(kernel, 'after_kernel_append_chunk_atomic', lambda p: seen.append(p.data_changed))
        with as_module('a'):
            live.append_chunk_atomic(TextChunk(' world'), concatenate=True)
            kernel.activities.kernel_append_chunk_atomic(root, mid, TextChunk('!'), concatenate=True)
        chunks = live.chunks_non_atomic()
        self.assertEqual([c.text for c in chunks], ['hello world!'])
        self.assertEqual(seen, [True, True], 'пара событий добавления чанка — та же, что без склейки')
        binary = kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'\x19\x92', extension='bin')
        with as_module('a'):
            live.append_chunk_atomic(binary, concatenate=True)
            live.append_chunk_atomic(TextChunk('tail'), concatenate=True)
        self.assertEqual(len(live.chunks_non_atomic()), 3, 'после бинарного текст не склеивается — новый чанк')
        self.assertEqual(live.chunks_non_atomic()[2].text, 'tail')

    def test_message_wrapper_merges_all_runs_and_reports_how_many_chunks_went_away(self):
        kernel = self.make_units_kernel()
        root, mid, live = self._message(kernel)
        binary = kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'\x09\x05', extension='bin')
        with as_module('a'):
            live.append_chunk_atomic(TextChunk(' a'))
            live.append_chunk_atomic(TextChunk(' b'))
            live.append_chunk_atomic(binary)
            live.append_chunk_atomic(TextChunk('c'))
            live.append_chunk_atomic(TextChunk('d'))
        seen = []
        self.subscribe(kernel, 'after_kernel_concatenate_text_chunks_atomic', lambda p: seen.append(p.change))
        generation = live.change_counter
        with as_module('a'):
            removed = live.concatenate_text_chunks_atomic()
        self.assertEqual(removed, 3)
        self.assertEqual([getattr(c, 'text', None) for c in live.chunks_non_atomic()], ['hello a b', None, 'cd'])
        self.assertEqual(len(seen), 1)
        self.assertGreater(live.change_counter, generation)
        with as_module('a'):
            self.assertEqual(kernel.activities.kernel_concatenate_text_chunks_atomic(root, mid), 0,
                             'склеивать нечего — ноль, без события')
        self.assertEqual(len(seen), 1)
        with self.assertRaises(MessageNotInFeedError):
            Message((TextChunk('x'), TextChunk('y'))).concatenate_text_chunks_atomic()
