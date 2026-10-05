# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11а §3.4: горячий бинарный чанк — тело внутри байт-в-байт; дедупликация: одно тело на блок, второе
вхождение — ссылка на запись тела; ссылка без тела — «висячая ссылка»."""
from kernel.entities.chunks import BinaryChunk
from kernel.serialization import kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from kernel.serialization.structural import (LABEL_BINARY_CHUNK_BODY_REF, LABEL_BINARY_CHUNK_INLINE, LABEL_BODY,
                                             DanglingBodyError, KernelUnpackContext, PackContext)
from tests.contract.kernel.structural_serialization._support import StructuralAsyncContractCase, modes, payload


class HotBinaryChunkTest(StructuralAsyncContractCase):
    async def test_hot_body_travels_inline_byte_for_byte(self):
        kernel = self.make_kernel_for_structures()
        chunk = self.hot_chunk(kernel, payload(300, 3), type_hint='image/png', extension='png')
        context = PackContext(modes(dedup_bodies=False), kernel=kernel)
        record = context.pack_chunk_non_atomic(chunk)
        self.assertEqual(record.label, LABEL_BINARY_CHUNK_INLINE)
        result = context.finish_non_atomic()
        self.assertEqual(result.bodies, ())
        self.assertEqual(result.holds, (), 'горячее тело скоупа не оставляет')
        (back,), _ = kernel_deserialize_non_atomic(kernel_serialize_non_atomic((record,)))
        restored = KernelUnpackContext(kernel).unpack_non_atomic(back)
        self.assertIsInstance(restored, BinaryChunk)
        self.assertEqual(restored.size, 300)
        self.assertEqual(bytes(restored.try_read_all_atomic()), payload(300, 3))
        self.assertEqual(restored.type_hint, 'image/png')
        self.assertEqual(restored.extension, 'png')
        self.assertEqual(restored.id, chunk.id)
        self.assertEqual(bytes(chunk.try_read_all_atomic()), payload(300, 3), 'исходный чанк прежний')
        self.assert_no_warnings(kernel)

    async def test_dedup_writes_the_body_once_and_references_it_afterwards(self):
        kernel = self.make_kernel_for_structures()
        chunk = self.hot_chunk(kernel, payload(500, 4))
        context = PackContext(modes(dedup_bodies=True), kernel=kernel)
        first = context.pack_chunk_non_atomic(chunk)
        second = context.pack_chunk_non_atomic(chunk)
        result = context.finish_non_atomic()
        self.assertEqual(first.label, LABEL_BINARY_CHUNK_BODY_REF)
        self.assertEqual(second.label, LABEL_BINARY_CHUNK_BODY_REF)
        self.assertEqual(len(result.bodies), 1, 'одно тело на блок')
        self.assertEqual(result.bodies[0].label, LABEL_BODY)
        block = kernel_serialize_non_atomic(result.bodies + (first, second))
        values, _ = kernel_deserialize_non_atomic(block)
        unpack = KernelUnpackContext(kernel)
        unpack.feed_body_non_atomic(values[0])
        a = unpack.unpack_non_atomic(values[1])
        b = unpack.unpack_non_atomic(values[2])
        self.assertEqual(bytes(a.try_read_all_atomic()), payload(500, 4))
        self.assertEqual(bytes(b.try_read_all_atomic()), payload(500, 4))
        self.assertEqual(a.id, b.id, 'оба вхождения — один чанк по идентификатору')

    async def test_reference_without_a_body_is_a_dangling_reference(self):
        kernel = self.make_kernel_for_structures()
        chunk = self.hot_chunk(kernel, payload(200, 5))
        context = PackContext(modes(dedup_bodies=True), kernel=kernel)
        record = context.pack_chunk_non_atomic(chunk)
        context.finish_non_atomic()
        with self.assertRaises(DanglingBodyError) as caught:
            KernelUnpackContext(kernel).unpack_non_atomic(record)
        self.assertIn(chunk.visible_name, str(caught.exception))

    async def test_small_body_travels_inline_even_when_file_refs_are_allowed(self):
        kernel = self.make_kernel_for_structures()
        chunk = self.hot_chunk(kernel, b'tiny')
        from kernel.serialization.structural import BODY_FILE_REF, RECIPIENT_PROCESS_WITHOUT_KERNEL
        context = PackContext(modes(recipient=RECIPIENT_PROCESS_WITHOUT_KERNEL, own_file_body=BODY_FILE_REF,
                                    dedup_bodies=False), kernel=kernel)
        record = context.pack_chunk_non_atomic(chunk)
        self.assertEqual(record.label, LABEL_BINARY_CHUNK_INLINE, 'горячее тело — всегда байтами')
        self.assertEqual(context.finish_non_atomic().holds, ())
