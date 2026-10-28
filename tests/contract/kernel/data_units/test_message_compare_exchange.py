# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Сравнить и заменить» содержимое сообщения и копия чанка с другим содержимым (ТЗ
`TZ_kernel_message_compare_exchange`, решение архитектора 21.10): четыре безликие двери; равенство с образцом — по
настройкам `ContentComparison`; мета — только та, что вызывающий вправе писать; копия чанка переносит мету как есть."""
import threading

from kernel.activities import (CONTENT_COMPARISON, MESSAGE_CHANGED_EVENTS, ContentComparison, FEED_EDITED,
                               feed_changes)
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_LOCAL, AREA_SEMILOCAL
from kernel.events import HandlerResult
from kernel.events.errors import EventVetoedError
from kernel.modules.context import ModuleContext
from tests._support.frames import as_module
from tests.contract.kernel.data_units._support import UnitsContractCase

DOORS = ('kernel_compare_exchange_message_content_atomic', 'kernel_compare_exchange_message_content_and_meta_atomic',
         'kernel_exchange_message_content_atomic', 'kernel_exchange_message_content_and_meta_atomic')
METHODS = ('compare_exchange_content_atomic', 'compare_exchange_content_and_meta_atomic', 'exchange_content_atomic',
           'exchange_content_and_meta_atomic')


class _Case(UnitsContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_units_kernel()
        self.acts = self.kernel.activities
        _room, self.root = self.room(self.kernel)

    def message(self, *texts, meta=()):
        with as_module('tester'):
            message = Message(tuple(TextChunk(text) for text in texts), author=self.root)
            for area, key, value in meta:
                message.meta.set(area, key, value)
            return self.acts.kernel_add_message_atomic(self.root, message)

    def chunks(self, message_id):
        return self.acts.kernel_get_message_atomic(self.root, message_id).chunks_non_atomic()

    def texts(self, message_id):
        return [chunk.text for chunk in self.chunks(message_id)]

    def events(self):
        seen = []
        for event in DOORS:
            self.subscribe(self.kernel, f'after_{event}', seen.append)
        return seen


class ContentCompareExchangeTest(_Case):
    def test_equal_replaces_and_returns_previous(self):
        message_id = self.message('a', 'b')
        current = self.chunks(message_id)
        seen = self.events()
        with as_module('tester'):
            exchanged, previous = self.acts.kernel_compare_exchange_message_content_atomic(
                self.root, message_id, (TextChunk('x'),), current)
        self.assertTrue(exchanged)
        self.assertEqual(previous, current)
        self.assertEqual(self.texts(message_id), ['x'])
        self.assertEqual(len(seen), 1)
        self.assertEqual([change.kind for _, change in feed_changes(seen[0])], [FEED_EDITED])

    def test_different_changes_nothing_and_is_silent(self):
        message_id = self.message('a', 'b')
        seen = self.events()
        with as_module('tester'):
            exchanged, current = self.acts.kernel_compare_exchange_message_content_atomic(
                self.root, message_id, (TextChunk('x'),), (TextChunk('a'), TextChunk('other')))
        self.assertFalse(exchanged)
        self.assertEqual([chunk.text for chunk in current], ['a', 'b'])
        self.assertEqual(self.texts(message_id), ['a', 'b'])
        self.assertEqual(seen, [])

    def test_veto_applies_nothing(self):
        message_id = self.message('a')
        self.subscribe(self.kernel, 'before_kernel_compare_exchange_message_content_atomic',
                       lambda payload: HandlerResult.veto('нельзя'))
        with as_module('tester'), self.assertRaises(EventVetoedError):
            self.acts.kernel_compare_exchange_message_content_atomic(self.root, message_id, (TextChunk('x'),),
                                                                      self.chunks(message_id))
        self.assertEqual(self.texts(message_id), ['a'])

    def test_exchange_returns_previous(self):
        message_id = self.message('a')
        current = self.chunks(message_id)
        with as_module('tester'):
            previous = self.acts.kernel_exchange_message_content_atomic(self.root, message_id, (TextChunk('y'),))
        self.assertEqual(previous, current)
        self.assertEqual(self.texts(message_id), ['y'])

    def test_compare_exchange_loop_from_two_threads_loses_nothing(self):
        message_id = self.message('0')

        def bump():
            for _ in range(25):
                with as_module('tester'):
                    while True:
                        current = self.chunks(message_id)
                        new = (TextChunk(str(int(current[0].text) + 1)),)
                        exchanged, _ = self.acts.kernel_compare_exchange_message_content_atomic(
                            self.root, message_id, new, current, comparison=ContentComparison(identity=True))
                        if exchanged:
                            break
        threads = [threading.Thread(target=bump) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual(self.texts(message_id), ['50'])


class ComparisonFieldsTest(_Case):
    def equal(self, message_id, comparand, comparison):
        with as_module('tester'):
            exchanged, _ = self.acts.kernel_compare_exchange_message_content_atomic(
                self.root, message_id, self.chunks(message_id), comparand, comparison=comparison)
        return exchanged

    def test_defaults_consider_everything_but_identity(self):
        self.assertEqual((CONTENT_COMPARISON.order, CONTENT_COMPARISON.text, CONTENT_COMPARISON.body,
                          CONTENT_COMPARISON.type_hint, CONTENT_COMPARISON.extension, CONTENT_COMPARISON.meta,
                          CONTENT_COMPARISON.identity), (True, True, True, True, True, True, False))

    def test_equal_copy_by_value_is_equal_by_default_not_by_identity(self):
        message_id = self.message('a', 'b')
        self.assertTrue(self.equal(message_id, (TextChunk('a'), TextChunk('b')), CONTENT_COMPARISON))
        self.assertFalse(self.equal(message_id, (TextChunk('a'), TextChunk('b')), ContentComparison(identity=True)))
        self.assertTrue(self.equal(message_id, self.chunks(message_id), ContentComparison(identity=True)))

    def test_order(self):
        message_id = self.message('a', 'b')
        swapped = (TextChunk('b'), TextChunk('a'))
        self.assertFalse(self.equal(message_id, swapped, CONTENT_COMPARISON))
        self.assertTrue(self.equal(message_id, swapped, ContentComparison(order=False)))
        self.assertFalse(self.equal(message_id, (TextChunk('a'), TextChunk('a')), ContentComparison(order=False)))

    def test_count_and_kind_always_count(self):
        message_id = self.message('a')
        loose = ContentComparison(text=False, type_hint=False, extension=False, meta=False, body=False)
        self.assertFalse(self.equal(message_id, (TextChunk('a'), TextChunk('a')), loose))
        with as_module('tester'):
            binary = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'a')
        self.assertFalse(self.equal(message_id, (binary,), loose))

    def test_text(self):
        message_id = self.message('a')
        self.assertFalse(self.equal(message_id, (TextChunk('z'),), CONTENT_COMPARISON))
        self.assertTrue(self.equal(message_id, (TextChunk('z'),), ContentComparison(text=False)))

    def test_type_hint_and_extension(self):
        message_id = self.message('a')
        self.assertFalse(self.equal(message_id, (TextChunk('a', type_hint='text/x-python'),), CONTENT_COMPARISON))
        self.assertTrue(self.equal(message_id, (TextChunk('a', type_hint='text/x-python'),),
                                   ContentComparison(type_hint=False)))
        self.assertFalse(self.equal(message_id, (TextChunk('a', extension='md'),), CONTENT_COMPARISON))
        self.assertTrue(self.equal(message_id, (TextChunk('a', extension='md'),), ContentComparison(extension=False)))

    def test_chunk_meta(self):
        message_id = self.message('a')
        marked = TextChunk('a')
        with as_module('tester'):
            marked.meta.set(AREA_GLOBAL, 'mark', 1992)
        self.assertFalse(self.equal(message_id, (marked,), CONTENT_COMPARISON))
        self.assertTrue(self.equal(message_id, (marked,), ContentComparison(meta=False)))

    def test_binary_by_body_without_reading(self):
        with as_module('tester'):
            cold = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'\x09' * 8192, want_cold=True)
            same_bytes = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'\x09' * 8192, want_cold=True)
            message_id = self.acts.kernel_add_message_atomic(self.root, Message((cold,), author=self.root))
        blocks = self.kernel.blocks
        reads = []
        original = blocks.kernel_try_read_block_atomic
        blocks.kernel_try_read_block_atomic = lambda *a, **k: reads.append(a) or original(*a, **k)
        try:
            self.assertTrue(self.equal(message_id, self.chunks(message_id), CONTENT_COMPARISON))
            self.assertFalse(self.equal(message_id, (same_bytes,), CONTENT_COMPARISON),
                             'тело — тот же блок; одинаковые байты в другом блоке — не то же тело')
            self.assertTrue(self.equal(message_id, (same_bytes,), ContentComparison(body=False)))
        finally:
            blocks.kernel_try_read_block_atomic = original
        self.assertEqual(reads, [], 'холодное тело при сравнении не читается')


class MetaCompareExchangeTest(_Case):
    def setUp(self):
        super().setUp()
        self.message_id = self.message('a', meta=((AREA_GLOBAL, 'shared', 1), (AREA_SEMILOCAL, 'mine', 2)))
        with as_module('other'):
            self.acts.kernel_get_message_atomic(self.root, self.message_id).meta.set(AREA_SEMILOCAL, 'theirs', 3)
            self.acts.kernel_get_message_atomic(self.root, self.message_id).meta.set(AREA_LOCAL, 'secret', 4)

    def visible(self, module):
        with as_module(module):
            return {key.name: value for key, value in self.acts.kernel_get_message_atomic(self.root, self.message_id).meta.pairs()}

    def test_compares_and_replaces_only_what_the_caller_may_write(self):
        current = self.chunks(self.message_id)
        with as_module('tester'):
            exchanged, previous_chunks, previous_meta = \
                self.acts.kernel_compare_exchange_message_content_and_meta_atomic(
                    self.root, self.message_id, (TextChunk('x'),), current,
                    ((AREA_GLOBAL, 'shared', 10),), ((AREA_GLOBAL, 'shared', 1), (AREA_SEMILOCAL, 'mine', 2)))
        self.assertTrue(exchanged)
        self.assertEqual(previous_chunks, current)
        self.assertEqual(set(previous_meta), {(AREA_GLOBAL, 'shared', 1), (AREA_SEMILOCAL, 'mine', 2)})
        self.assertEqual(self.texts(self.message_id), ['x'])
        self.assertEqual(self.visible('tester'), {'shared': 10, 'theirs': 3})
        self.assertEqual(self.visible('other'), {'shared': 10, 'theirs': 3, 'secret': 4},
                         'чужое полулокальное и локальное — на месте')

    def test_meta_mismatch_with_equal_chunks_changes_nothing(self):
        with as_module('tester'):
            exchanged, _, current_meta = self.acts.kernel_compare_exchange_message_content_and_meta_atomic(
                self.root, self.message_id, (TextChunk('x'),), self.chunks(self.message_id),
                (), ((AREA_GLOBAL, 'shared', 1),))
        self.assertFalse(exchanged)
        self.assertEqual(set(current_meta), {(AREA_GLOBAL, 'shared', 1), (AREA_SEMILOCAL, 'mine', 2)})
        self.assertEqual(self.texts(self.message_id), ['a'])

    def test_unconditional_with_meta_returns_previous(self):
        with as_module('tester'):
            previous_chunks, previous_meta = self.acts.kernel_exchange_message_content_and_meta_atomic(
                self.root, self.message_id, (TextChunk('y'),), ((AREA_SEMILOCAL, 'mine', 5),))
        self.assertEqual([chunk.text for chunk in previous_chunks], ['a'])
        self.assertEqual(set(previous_meta), {(AREA_GLOBAL, 'shared', 1), (AREA_SEMILOCAL, 'mine', 2)})
        self.assertEqual(self.visible('tester'), {'mine': 5, 'theirs': 3})


class CopyChunkTest(_Case):
    def test_text_copy_keeps_meta_of_every_owner(self):
        chunk = TextChunk('pw0905', type_hint='text/x-yaml', extension='yaml')
        with as_module('inference'):
            chunk.meta.set(AREA_SEMILOCAL, 'inference.field', 'tool_calls')
        with as_module('recognizer'):
            copy = self.acts.kernel_copy_chunk_atomic(chunk, content='[secret]')
        self.assertIsNot(copy, chunk)
        self.assertEqual((copy.text, copy.type_hint, copy.extension), ('[secret]', 'text/x-yaml', 'yaml'))
        self.assertEqual(copy.meta.all_pairs_raw(), chunk.meta.all_pairs_raw())
        self.assertEqual(chunk.text, 'pw0905', 'исходный не тронут')

    def test_binary_copy(self):
        with as_module('tester'):
            chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'old', extension='bin')
            chunk.meta.set(AREA_GLOBAL, 'mark', 5)
            copy = self.acts.kernel_copy_chunk_atomic(chunk, content=b'new body')
        self.assertEqual(copy.try_read_all().tobytes(), b'new body')
        self.assertEqual(copy.meta.all_pairs_raw(), chunk.meta.all_pairs_raw())

    def test_kind_mismatch_is_type_error(self):
        with as_module('tester'), self.assertRaises(TypeError):
            self.acts.kernel_copy_chunk_atomic(TextChunk('a'), content=b'bytes')

    def test_new_type_hint_keeps_the_same_block(self):
        with as_module('tester'):
            chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'\x89PNG' + bytes(19), extension='bin')
            chunk.meta.set(AREA_GLOBAL, 'mark', 9)
            copy = self.acts.kernel_copy_chunk_atomic(chunk, type_hint='image/png')
        self.assertIsNot(copy, chunk)
        self.assertEqual(copy.body_token, chunk.body_token, 'тот же блок: байты не копировались')
        self.assertEqual((copy.type_hint, copy.extension), ('image/png', 'bin'))
        self.assertIsNone(chunk.type_hint, 'исходный не тронут')
        self.assertEqual(copy.meta.all_pairs_raw(), chunk.meta.all_pairs_raw())
        self.assertEqual(copy.try_read_all().tobytes(), chunk.try_read_all().tobytes())

    def test_new_extension_and_identifier_keep_the_block(self):
        from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
        with as_module('tester'):
            chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'body', extension='bin')
            identifier = new_identifier_with_custom_tail(ChunkId, 'renamed')
            copy = self.acts.kernel_copy_chunk_atomic(chunk, extension='txt', identifier=identifier)
        self.assertEqual(copy.body_token, chunk.body_token)
        self.assertEqual(copy.extension, 'txt')
        self.assertEqual(copy.id, identifier)

    def test_nothing_given_is_a_copy_of_the_same_content(self):
        with as_module('tester'):
            chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'same', type_hint='x/y', extension='z')
            copy = self.acts.kernel_copy_chunk_atomic(chunk)
            text = TextChunk('words', type_hint='text/markdown', extension='md')
            text_copy = self.acts.kernel_copy_chunk_atomic(text, type_hint='text/plain')
        self.assertIsNot(copy, chunk)
        self.assertEqual((copy.body_token, copy.type_hint, copy.extension), (chunk.body_token, 'x/y', 'z'))
        self.assertEqual((text_copy.text, text_copy.type_hint, text_copy.extension), ('words', 'text/plain', 'md'))

    def test_new_content_is_a_new_block(self):
        with as_module('tester'):
            chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'old', extension='bin')
            copy = self.acts.kernel_copy_chunk_atomic(chunk, content=b'other', type_hint='a/b')
        self.assertNotEqual(copy.body_token, chunk.body_token)
        self.assertEqual((copy.try_read_all().tobytes(), copy.type_hint), (b'other', 'a/b'))

    def test_copy_then_compare_exchange_keeps_foreign_chunk_meta_in_the_feed(self):
        chunk = TextChunk('password: pw1992')
        with as_module('inference'):
            chunk.meta.set(AREA_SEMILOCAL, 'inference.field', 'tool_calls')
            message_id = self.acts.kernel_add_message_atomic(self.root, Message((chunk,), author=self.root))
        with as_module('recognizer'):
            current = self.chunks(message_id)
            new = (self.acts.kernel_copy_chunk_atomic(current[0], content='password: [hidden]'),)
            exchanged, _ = self.acts.kernel_compare_exchange_message_content_atomic(self.root, message_id, new, current)
        self.assertTrue(exchanged)
        stored = self.chunks(message_id)[0]
        self.assertEqual(stored.text, 'password: [hidden]')
        with as_module('inference'):
            self.assertEqual(stored.meta.find_visible('inference.field'), (True, 'tool_calls'))


class SurfaceTest(_Case):
    def test_doors_methods_events(self):
        for name in DOORS:
            self.assertTrue(callable(getattr(self.acts, name, None)), name)
            self.assertTrue(callable(getattr(ModuleContext, name, None)), f'ModuleContext.{name}')
            self.assertIn(f'after_{name}', MESSAGE_CHANGED_EVENTS)
        self.assertTrue(callable(getattr(ModuleContext, 'kernel_copy_chunk_atomic', None)))
        self.assertIsNone(getattr(self.acts, 'kernel_copy_chunk_with_content_atomic', None), 'прежней двери нет')
        self.assertIsNone(getattr(ModuleContext, 'kernel_copy_chunk_with_content_atomic', None))
        message = self.acts.kernel_get_message_atomic(self.root, self.message('a'))
        for name in METHODS:
            self.assertTrue(callable(getattr(message, name, None)), f'Message.{name}')

    def test_live_message_methods_delegate(self):
        message_id = self.message('a')
        message = self.acts.kernel_get_message_atomic(self.root, message_id)
        with as_module('tester'):
            exchanged, _ = message.compare_exchange_content_atomic((TextChunk('m'),), message.chunks_non_atomic())
        self.assertTrue(exchanged)
        self.assertEqual(self.texts(message_id), ['m'])


class VisibleNameTest(_Case):
    """Видимое имя вложения переживает замену содержимого (решение архитектора 21.10): модель не путается."""

    def place(self, chunk):
        with as_module('tester'):
            return self.acts.kernel_add_message_atomic(self.root, Message((chunk,), author=self.root))

    def replace_with_copy(self, message_id, content):
        with as_module('tester'):
            current = self.chunks(message_id)
            copy = self.acts.kernel_copy_chunk_atomic(current[0], content=content)
            exchanged, _ = self.acts.kernel_compare_exchange_message_content_atomic(self.root, message_id, (copy,),
                                                                                    current)
        self.assertTrue(exchanged)
        return self.chunks(message_id)[0]

    def test_named_attachment_keeps_its_name(self):
        with as_module('tester'):
            image = self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                b'\x89PNG', extension='png', identifier=new_identifier_with_custom_tail(ChunkId, 'image'))
        message_id = self.place(image)
        self.assertEqual(self.chunks(message_id)[0].visible_name, 'image.png')
        stored = self.replace_with_copy(message_id, b'\x89PNG other')
        self.assertEqual(stored.visible_name, 'image.png', 'было image.png — и осталось, без « (2)»')
        self.assertNotEqual(stored.id, image.id, 'чанк новый — id другой')

    def test_unnamed_chunk_keeps_its_visible_id(self):
        message_id = self.message('секрет pw')
        before = self.chunks(message_id)[0].visible_name
        stored = self.replace_with_copy(message_id, 'секрет [hidden]')
        self.assertEqual(stored.visible_name, before)

    def test_name_held_elsewhere_in_the_feed_stays_unique(self):
        with as_module('tester'):
            image = self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                b'img', extension='png', identifier=new_identifier_with_custom_tail(ChunkId, 'photo'))
        message_id = self.place(image)
        with as_module('tester'):
            other = self.acts.kernel_add_message_atomic(self.root, Message((), author=self.root))
            self.acts.kernel_attach_chunk_by_id_atomic(self.root, other, image.id)
        stored = self.replace_with_copy(message_id, b'img 2')
        self.assertEqual(stored.visible_name, 'photo (2).png',
                         'тот же чанк лежит и в другом сообщении: имя photo.png занято им, копия — с приписью')
