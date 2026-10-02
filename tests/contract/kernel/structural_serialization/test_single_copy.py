# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тело горячего чанка ложится в блок ровно один раз (вердикт архитектора при 1.11а): структурный слой не
материализует байты тела — отдаёт базовому слою представление памяти блока, базовый кладёт его в блок один раз.
Пик выделений при укладке и сериализации — меньше полутора размеров тела (было около четырёх)."""
import tracemalloc

from kernel.serialization import kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from kernel.serialization.structural import KernelUnpackContext, PackContext
from tests.contract.kernel.structural_serialization._support import StructuralContractCase, modes

BODY = 8 * 1024 * 1024


class SingleCopyTest(StructuralContractCase):
    def test_hot_chunk_body_is_copied_once_into_the_block(self):
        kernel = self.make_kernel_for_structures()
        chunk = self.hot_chunk(kernel, bytes(BODY))
        context = PackContext(modes(dedup_bodies=False), kernel=kernel)

        def pack_and_serialize():
            packed = context.pack_value_non_atomic({'frame': chunk, 'quality': 90})
            return kernel_serialize_non_atomic((packed,))
        tracemalloc.start()
        try:
            tracemalloc.reset_peak()
            before, _ = tracemalloc.get_traced_memory()
            block = pack_and_serialize()
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        extra = peak - before
        self.assertLess(extra, BODY * 1.5, f'пик {extra / BODY:.2f} размера тела: тело копируется больше одного раза')
        values, _ = kernel_deserialize_non_atomic(block)
        restored = KernelUnpackContext(kernel).unpack_value_non_atomic(values[0])
        self.assertEqual(bytes(restored['frame'].try_read_all_atomic(limit=BODY)), bytes(BODY))
        self.assert_no_warnings(kernel)
