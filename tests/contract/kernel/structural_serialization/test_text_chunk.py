# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11а §3.3: текстовый чанк — текст, подсказка, расширение, мета и идентификатор round-trip точные;
без режима сохранения идентификатор новый, остальное прежнее."""
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.serialization import kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from kernel.serialization.structural import LABEL_TEXT_CHUNK, KernelUnpackContext, PackContext
from tests.contract.kernel.structural_serialization._support import StructuralContractCase, as_module, modes


class TextChunkTest(StructuralContractCase):
    def _chunk(self):
        chunk = TextChunk('многострочный\nтекст с \v и 日本語', type_hint='text/markdown', extension='md',
                          identifier=new_identifier_with_custom_tail(ChunkId, 'отчёт за март'))
        with as_module('mod_a'):
            chunk.meta.set(AREA_SEMILOCAL, 'mod_a.lines', 2)
        return chunk

    def test_round_trip_is_exact_with_identifier_kept(self):
        kernel = self.make_kernel_for_structures()
        chunk = self._chunk()
        generation = chunk.change_counter
        record = PackContext(modes(), kernel=kernel).pack_text_chunk_non_atomic(chunk)
        self.assertEqual(record.label, LABEL_TEXT_CHUNK)
        (back,), _ = kernel_deserialize_non_atomic(kernel_serialize_non_atomic((record,)))
        restored = KernelUnpackContext(kernel).unpack_non_atomic(back)
        self.assertIsInstance(restored, TextChunk)
        self.assertEqual(restored.text, chunk.text)
        self.assertEqual(restored.type_hint, 'text/markdown')
        self.assertEqual(restored.extension, 'md')
        self.assertEqual(restored.id, chunk.id)
        self.assertEqual(restored.visible_name, 'отчёт за март.md')
        self.assertEqual(restored.meta.all_pairs_raw(), chunk.meta.all_pairs_raw())
        self.assertEqual(chunk.change_counter, generation, 'укладка не мутирует исходный чанк')
        self.assert_no_warnings(kernel)

    def test_without_keep_ids_identifier_is_fresh_and_content_is_the_same(self):
        kernel = self.make_kernel_for_structures()
        chunk = self._chunk()
        record = PackContext(modes(keep_ids=False), kernel=kernel).pack_text_chunk_non_atomic(chunk)
        restored = KernelUnpackContext(kernel).unpack_non_atomic(record)
        self.assertNotEqual(restored.id, chunk.id)
        self.assertFalse(restored.identifier_generated, 'идентификатор ленивый: до обращения не рождается')
        self.assertEqual(restored.text, chunk.text)
        self.assertEqual(restored.extension, 'md')

    def test_generic_pack_chunk_accepts_text_and_refuses_foreign_objects(self):
        kernel = self.make_kernel_for_structures()
        context = PackContext(modes(), kernel=kernel)
        record = context.pack_chunk_non_atomic(TextChunk('t'))
        self.assertEqual(record.label, LABEL_TEXT_CHUNK)
        with self.assertRaises(TypeError):
            context.pack_chunk_non_atomic('не чанк')
