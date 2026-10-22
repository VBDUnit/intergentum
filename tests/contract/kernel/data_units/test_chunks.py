# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.7 §3.1–3.2: чанк неизменяем по содержимому, мета изменяема, ленивый id, видимая форма, уникальность
хвостов в ленте; текстовый чанк не имеет методов чтения тела, бинарный — четыре метода над менеджером блоков."""
from kernel.blocks import COLD, HOT
from kernel.entities.chunks import BinaryChunk, ChunkFrozenError, TextChunk
from kernel.entities.identifiers import ChunkId, custom_tail, new_identifier_with_custom_tail
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from tests._support import world
from tests.contract.kernel.data_units._support import (HEADER, UnitsAsyncContractCase, UnitsContractCase, as_module,
                                                        text_message)


class ChunkImmutabilityTest(UnitsContractCase):
    def test_content_fields_cannot_change_but_meta_can_and_moves_generation(self):
        chunk = TextChunk('hello', type_hint='text', extension='md')
        for field, value in (('text', 'x'), ('type_hint', 'thinking'), ('extension', 'txt')):
            with self.assertRaises(ChunkFrozenError):
                setattr(chunk, field, value)
        with self.assertRaises(ChunkFrozenError):
            chunk.meta = None
        before = chunk.change_counter
        with as_module('a'):
            chunk.meta.set(AREA_GLOBAL, 'label', 'x')
        self.assertEqual(chunk.change_counter, before + 1, 'мутация меты двигает поколение чанка')
        self.assertEqual(chunk.text, 'hello')

    def test_identifier_is_lazy_and_generated_once(self):
        kernel = self.make_units_kernel()
        chunk = TextChunk('t')
        self.assertFalse(chunk.identifier_generated, 'до первого обращения идентификатора нет')
        first = chunk.id
        self.assertIsInstance(first, ChunkId)
        self.assertTrue(chunk.identifier_generated)
        self.assertIs(chunk.id, first, 'кешируется: второй раз тот же объект')
        given = ChunkId.generate()
        self.assertIs(TextChunk('t', identifier=given).id, given, 'готовый id принимается как есть')
        self.assertTrue(kernel.is_alive())

    def test_visible_form_is_tail_plus_extension_or_full_id_plus_extension(self):
        kernel = self.make_units_kernel()
        named = TextChunk('csv', extension='csv', identifier=new_identifier_with_custom_tail(ChunkId, 'отчёт за март'))
        self.assertEqual(named.visible_name, 'отчёт за март.csv')
        self.assertEqual(named.custom_tail, 'отчёт за март')
        plain = TextChunk('x', extension='png')
        self.assertEqual(plain.visible_name, f'{plain.id.value}.png')
        self.assertIsNone(plain.custom_tail)
        self.assertEqual(TextChunk('x').extension, 'txt', 'текст по умолчанию txt')
        self.assertTrue(kernel.is_alive())

    def test_busy_name_in_feed_gets_a_suffix_forever(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        _, root = self.room(kernel)

        def named(text):
            return TextChunk(text, extension='txt', identifier=new_identifier_with_custom_tail(ChunkId, 'report'))

        def name(mid):
            return acts.kernel_get_message_atomic(root, mid).chunks_non_atomic()[0].visible_name
        with as_module('a'):
            first = acts.kernel_add_message_atomic(root, Message((named('1'),)))
            second = acts.kernel_add_message_atomic(root, Message((named('2'),)))
            third = acts.kernel_add_message_atomic(root, Message((named('3'),)))
            self.assertEqual([name(m) for m in (first, second, third)], ['report.txt', 'report (2).txt', 'report (3).txt'])
            # Удалили соседа — никто не переименовался; его имя свободно, новый берёт наименьший свободный номер.
            acts.kernel_remove_message_atomic(root, second)
            fourth = acts.kernel_add_message_atomic(root, Message((named('4'),)))
            self.assertEqual(name(fourth), 'report (2).txt')
            self.assertEqual(name(third), 'report (3).txt')
            # Приписка — часть хвоста идентификатора навсегда, содержимое то же.
            copy = acts.kernel_get_message_atomic(root, fourth).chunks_non_atomic()[0]
            self.assertEqual(custom_tail(copy.id), 'report (2)')
            self.assertEqual(copy.text, '4')

    def test_name_is_free_again_once_nobody_holds_it(self):
        """Имя занято, пока его держит чанк ленты (решение архитектора 22.10): удалили — создаётся заново тем же."""
        kernel = self.make_units_kernel()
        acts = kernel.activities
        _, root = self.room(kernel)

        def named():
            return TextChunk('x', extension='txt', identifier=new_identifier_with_custom_tail(ChunkId, 'x'))
        with as_module('a'):
            first = acts.kernel_add_message_atomic(root, Message((named(),)))
            acts.kernel_remove_message_atomic(root, first)
            again = acts.kernel_add_message_atomic(root, Message((named(),)))
            self.assertEqual(acts.kernel_get_message_atomic(root, again).chunks_non_atomic()[0].visible_name, 'x.txt')
            holder = acts.kernel_add_message_atomic(root, Message((named(), named())))
            chunks = acts.kernel_get_message_atomic(root, holder).chunks_non_atomic()
            self.assertEqual([c.visible_name for c in chunks], ['x (2).txt', 'x (3).txt'], 'в одном сообщении — тоже')
            acts.kernel_remove_chunk_atomic(root, holder, 0)
            third = acts.kernel_add_message_atomic(root, Message((named(),)))
            self.assertEqual(acts.kernel_get_message_atomic(root, third).chunks_non_atomic()[0].visible_name,
                             'x (2).txt', 'удалённый чанком из сообщения — тоже освободил имя')

    def test_same_tail_with_another_extension_is_another_name(self):
        """Имя — хвост и расширение вместе: `report.txt` и `report.pdf` в одной ленте — оба без приписки."""
        kernel = self.make_units_kernel()
        acts = kernel.activities
        _, root = self.room(kernel)
        with as_module('a'):
            mid = acts.kernel_add_message_atomic(root, Message(tuple(
                TextChunk('x', extension=ext, identifier=new_identifier_with_custom_tail(ChunkId, 'report'))
                for ext in ('txt', 'pdf', 'txt'))))
            names = [c.visible_name for c in acts.kernel_get_message_atomic(root, mid).chunks_non_atomic()]
            self.assertEqual(names, ['report.txt', 'report.pdf', 'report (2).txt'])

    def test_text_chunk_has_no_body_reading_methods(self):
        chunk = TextChunk('t')
        for name in ('try_read', 'read_async', 'try_read_all', 'read_all_async', 'size', 'temperature', 'is_corrupted'):
            self.assertFalse(hasattr(chunk, name), f'у текстового чанка нет {name}')

    def test_binary_chunk_is_created_only_by_the_kernel(self):
        kernel = self.make_units_kernel()
        with self.assertRaises(TypeError):
            BinaryChunk(b'raw')                 # блок — internal: чанк рождается функцией ядра
        chunk = kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'\x89PNG' + b'\x00' * 10,
                                                                               type_hint='image/png', extension='png')
        self.assertIsInstance(chunk, BinaryChunk)
        self.assertEqual(chunk.extension, 'png')
        self.assertEqual(chunk.size, 14)
        self.assertEqual(chunk.temperature, HOT)
        self.assertFalse(chunk.is_corrupted)
        self.assertFalse(hasattr(chunk, 'text'))
        self.assertEqual(kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'x').extension, 'bin')


class BinaryChunkReadingTest(UnitsAsyncContractCase):
    async def test_four_methods_over_the_block_manager_header_sync_body_async(self):
        kernel = self.make_units_kernel()
        body = bytes(range(256)) * 4              # 1 КиБ: больше шапки (64), меньше порога
        chunk = kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(body, want_cold=True)
        outcome = await chunk.request_cool_async()
        self.assertTrue(outcome.accepted or chunk.temperature == COLD)
        self.assertEqual(chunk.temperature, COLD)
        # Шапка — синхронно у любого блока; за шапкой — только асинхронно.
        self.assertEqual(bytes(chunk.try_read(0, HEADER)), body[:HEADER])
        self.assertIsNone(chunk.try_read(0, HEADER + 1))
        self.assertIsNone(chunk.try_read_all())
        self.assertEqual(bytes(await chunk.read_async(HEADER, 100)), body[HEADER:HEADER + 100])
        self.assertEqual(bytes(await chunk.read_all_async()), body)
        with self.assertRaises(ValueError):
            await chunk.read_all_async(limit=10)      # весь чанк больше X — отказ, не усечение
        with self.assertRaises(ValueError):
            chunk.try_read_all(limit=10)
        warmed = await chunk.request_warm_async()
        self.assertTrue(warmed.accepted)
        self.assertEqual(chunk.temperature, HOT)
        self.assertEqual(bytes(chunk.try_read_all()), body)

    async def test_binary_chunk_from_file_and_shared_block_between_chunks(self):
        kernel = self.make_units_kernel()
        import os
        path = os.path.join(self.tmp_dir(), 'data.bin')
        world.write_bytes(path, b'q' * 300)
        chunk = await kernel.activities.kernel_create_binary_chunk_from_file_async(path, type_hint='application/x')
        self.assertEqual(chunk.size, 300)
        self.assertEqual(bytes(await chunk.read_all_async()), b'q' * 300)
        # Сообщение с бинарным чанком в ленте; два сообщения делят один чанк по ссылке.
        _, root = self.room(kernel)
        with as_module('a'):
            first = kernel.activities.kernel_add_message_atomic(root, Message((chunk,)))
            second = kernel.activities.kernel_add_message_atomic(root, text_message('t'))
            kernel.activities.kernel_attach_chunk_by_id_atomic(root, second, chunk.id)
            m1 = kernel.activities.kernel_get_message_atomic(root, first)
            m2 = kernel.activities.kernel_get_message_atomic(root, second)
        self.assertIs(m1.chunks_non_atomic()[0], m2.chunks_non_atomic()[1], 'чанк разделён по ссылке, байты не копируются')
