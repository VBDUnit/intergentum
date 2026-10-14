# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Байты источника ложатся в блок ровно один раз (вердикт архитектора при 1.11а: снимки пойдут через этот путь часто).
Крупная байтовая нагрузка не копируется ни в рабочий буфер, ни при сборке конверта: пик выделений при укладке —
меньше полутора размеров нагрузки (было больше трёх); свёртка по сегментам равна свёртке целого при любых границах;
блок с крупной нагрузкой байт-в-байт равен собранному по-старому и читается обратно."""
import tracemalloc

from kernel.serialization import format as fmt, kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from tests._support import world
from tests.contract.kernel.serialization_078._support import SerializationContractCase, raw_block, u16, vint

PAYLOAD = 16 * 1024 * 1024


def _peak_extra(action):
    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        before, _ = tracemalloc.get_traced_memory()
        result = action()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return result, peak - before


class SingleCopyTest(SerializationContractCase):
    def test_large_bytes_are_copied_once_into_the_block(self):
        payload = bytes(PAYLOAD)
        block, extra = _peak_extra(lambda: kernel_serialize_non_atomic(({'frame': payload, 'n': 1},)))
        self.assertGreater(len(block), PAYLOAD)
        self.assertLess(extra, PAYLOAD * 1.5, f'пик {extra / PAYLOAD:.2f} размера нагрузки: байты копируются больше одного раза')
        values, _ = kernel_deserialize_non_atomic(block)
        self.assertEqual(values[0]['frame'], payload)

    def test_memoryview_and_bytearray_payloads_are_not_materialised_before_the_block(self):
        source = bytearray(PAYLOAD)
        view = memoryview(source)
        block, extra = _peak_extra(lambda: kernel_serialize_non_atomic(([view, 'x'],)))
        self.assertLess(extra, PAYLOAD * 1.5)
        values, _ = kernel_deserialize_non_atomic(block)
        self.assertEqual(values[0][0], bytes(source))
        block2, extra2 = _peak_extra(lambda: kernel_serialize_non_atomic((source,)))
        self.assertLess(extra2, PAYLOAD * 1.5)
        self.assertEqual(kernel_deserialize_non_atomic(block2)[0][0], bytes(source))

    def test_block_with_large_payload_is_byte_identical_to_the_canonical_layout(self):
        payload = bytes(range(256)) * 4096 + b'tail'                   # не кратно восьми: хвост свёртки с дополнением
        block = kernel_serialize_non_atomic((payload, 7))
        body = u16(fmt.T_BYTES) + vint(len(payload)) + payload + u16(fmt.T_U8) + bytes([7])
        self.assertEqual(block, raw_block(body))
        compressed = kernel_serialize_non_atomic((payload, 7), compress=True)
        self.assertEqual(kernel_deserialize_non_atomic(compressed)[0], (payload, 7))

    def test_fold_checksum_over_segments_equals_fold_over_the_whole(self):
        rng = world.seeded_random(78)
        for _ in range(200):
            whole = bytes(rng.randrange(256) for _ in range(rng.randrange(0, 70)))
            cuts = sorted(rng.randrange(0, len(whole) + 1) for _ in range(rng.randrange(0, 5)))
            bounds = [0] + cuts + [len(whole)]
            pieces = [memoryview(whole)[a:b] for a, b in zip(bounds, bounds[1:])]
            self.assertEqual(fmt.fold_checksum_segments(pieces), fmt.fold_checksum(whole), (whole, bounds))
        self.assertEqual(fmt.fold_checksum_segments([]), 0)
