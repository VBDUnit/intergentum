# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §2.5а (1.15г): запись тела (0x0044) версии 2 несёт знак тела во всех формах — получатель без ядра кеширует
тела по знаку; читатель принимает и запись версии 1 без знака; контекст восстановления отдаёт знак по номеру."""
from kernel.serialization import kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from kernel.serialization.record import Record
from kernel.serialization.structural import (BODY_PAYLOAD_BYTES, LABEL_BINARY_CHUNK_BODY_REF, LABEL_BODY,
                                             DetachedUnpackContext, PackContext)
from kernel.serialization.structural.kinds import BODY_VERSION, VERSION
from tests.contract.kernel.structural_serialization._support import StructuralAsyncContractCase, modes, payload


class BodyRecordTest(StructuralAsyncContractCase):
    def test_body_record_of_every_form_carries_the_token(self):
        kernel = self.make_kernel_for_structures()
        chunk = self.hot_chunk(kernel, payload(300, 5))
        context = PackContext(modes(dedup_bodies=True), kernel=kernel)
        reference = context.pack_chunk_non_atomic(chunk)
        body = context.finish_non_atomic().bodies[0]
        self.assertEqual(body.label, LABEL_BODY)
        version, number, token, form, data = body.fields
        self.assertEqual((version, number, form), (BODY_VERSION, 1, BODY_PAYLOAD_BYTES))
        self.assertEqual(BODY_VERSION, 2)
        self.assertIsInstance(token, str)
        self.assertEqual(token, str(chunk.body_token[1]), 'знак — текст ключа тела, как у отложенной формы')
        self.assertEqual(bytes(data), payload(300, 5))
        self.assertEqual(reference.label, LABEL_BINARY_CHUNK_BODY_REF)
        receiver = DetachedUnpackContext()
        (back_body, back_reference), _ = kernel_deserialize_non_atomic(kernel_serialize_non_atomic((body, reference)))
        receiver.feed_body_non_atomic(back_body)
        self.assertEqual(receiver.body_token(1), token)
        restored = receiver.unpack_non_atomic(back_reference)
        self.assertEqual(bytes(restored.try_read_all_atomic()), payload(300, 5))

    def test_version_one_body_record_without_token_is_still_read(self):
        kernel = self.make_kernel_for_structures()
        chunk = self.hot_chunk(kernel, payload(64, 6))
        context = PackContext(modes(dedup_bodies=True), kernel=kernel)
        reference = context.pack_chunk_non_atomic(chunk)
        body = context.finish_non_atomic().bodies[0]
        old = Record(LABEL_BODY, (VERSION, body.fields[1], body.fields[3], body.fields[4]))
        receiver = DetachedUnpackContext()
        receiver.feed_body_non_atomic(old)
        self.assertIsNone(receiver.body_token(1), 'у записи версии 1 знака нет')
        restored = receiver.unpack_non_atomic(reference)
        self.assertEqual(bytes(restored.try_read_all_atomic()), payload(64, 6))
