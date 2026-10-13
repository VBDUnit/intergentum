# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §2.5а (1.15г): запись тела (0x0044) версии 2 несёт знак тела во всех формах — получатель без ядра кеширует
тела по знаку; прежняя раскладка без знака не читается (ТЗ 1.15 §1 п.32: совместимости форматов нет); контекст
восстановления отдаёт знак по номеру."""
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

    def test_version_one_body_record_is_refused_and_no_kind_accepts_older_versions(self):
        import dataclasses
        from kernel.serialization.structural import StructureKind, StructureVersionError
        kernel = self.make_kernel_for_structures()
        chunk = self.hot_chunk(kernel, payload(64, 6))
        context = PackContext(modes(dedup_bodies=True), kernel=kernel)
        context.pack_chunk_non_atomic(chunk)
        body = context.finish_non_atomic().bodies[0]
        old = Record(LABEL_BODY, (VERSION, body.fields[1], body.fields[3], body.fields[4]))
        with self.assertRaises(StructureVersionError):
            DetachedUnpackContext().feed_body_non_atomic(old)
        self.assertNotIn('older_versions', {field.name for field in dataclasses.fields(StructureKind)},
                         'у вида одна текущая версия раскладки — приёма прежних нет')


class UnitContextTest(StructuralAsyncContractCase):
    """ТЗ 1.15ж, пакет 1.1 (SER-07): занятый номер тела не перезаписывается молча; контекст восстановления умеет
    родить свежий контекст той же конфигурации без тел — на каждую единицу транспорта свой."""

    def _body_record(self, kernel, data):
        context = PackContext(modes(dedup_bodies=True), kernel=kernel)
        context.pack_chunk_non_atomic(self.hot_chunk(kernel, data))
        return context.finish_non_atomic().bodies[0]

    def test_occupied_body_number_is_refused(self):
        from kernel.serialization.structural import StructureError
        kernel = self.make_kernel_for_structures()
        first, second = self._body_record(kernel, payload(100, 1)), self._body_record(kernel, payload(100, 2))
        receiver = DetachedUnpackContext()
        receiver.feed_body_non_atomic(first)
        with self.assertRaisesRegex(StructureError, 'тела №1'):
            receiver.feed_body_non_atomic(second)
        self.assertEqual(bytes(receiver.body(1, 'probe')[1]), payload(100, 1), 'первая запись осталась нетронутой')

    def test_fresh_context_keeps_the_configuration_and_has_no_bodies(self):
        from kernel.serialization.structural import DanglingBodyError, KernelUnpackContext
        kernel = self.make_kernel_for_structures()
        record = self._body_record(kernel, payload(100, 3))
        failures = []
        for template in (KernelUnpackContext(kernel, adopt_own_files=True, adopt_failed=failures.append),
                         DetachedUnpackContext(sync_file_reads=True)):
            template.feed_body_non_atomic(record)
            fresh = template.fresh_non_atomic()
            self.assertIs(type(fresh), type(template))
            self.assertEqual(fresh.configuration_non_atomic(), template.configuration_non_atomic())
            with self.assertRaises(DanglingBodyError):
                fresh.body(1, 'probe')
            self.assertIsNone(fresh.body_token(1))
            fresh.feed_body_non_atomic(record)
            self.assertIsNotNone(template.body_token(1), 'шаблон свежим контекстом не задет')
