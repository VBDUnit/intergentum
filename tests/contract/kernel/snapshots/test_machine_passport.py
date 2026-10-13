# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 6.1 (вердикт 1.8; концепт 090 «Паспорт машины», арх 041_builtin `sys.machine.passport`): атомарный
акт отдаёт паспорт текущей машины (ОС и версия, архитектура, число ядер — только из стандартной библиотеки) и его хеш;
менеджер снимков берёт паспорт один раз и вшивает в каждый I- и P-кадр только хеш (32 байта, поле заголовка); дверь
читает хеш из байт кадра без полного разбора. Решений по хешу ядро не принимает."""
import hashlib

from kernel.acts import names as act_names
from kernel.acts.model import KIND_ATOMIC
from kernel.acts.results import MachinePassport
from kernel.serialization import kernel_deserialize_first_non_atomic, kernel_serialize_non_atomic
from tests.contract.kernel.snapshots._support import SnapshotsContractCase, as_module, frame_records


class MachinePassportActTest(SnapshotsContractCase):
    def test_passport_fields_and_hash(self):
        kernel = self.make_snapshot_kernel()
        act = kernel.acts.kernel_get_act_atomic(act_names.MACHINE_PASSPORT_ACT_NAME)
        self.assertEqual(act.kind, KIND_ATOMIC, 'спрашивает ОС из памяти — атомарный акт')
        with as_module('tester'):
            first = act.run().value
            second = act.run().value
        self.assertIsInstance(first, MachinePassport)
        self.assertEqual(first, second, 'паспорт машины от вызова к вызову не меняется')
        for field in ('system', 'release', 'version', 'machine'):
            self.assertIsInstance(getattr(first, field), str)
        self.assertIsInstance(first.cpu_count, int)
        self.assertGreaterEqual(first.cpu_count, 1)
        self.assertIsInstance(first.hash, bytes)
        self.assertEqual(len(first.hash), 32)
        text = '\x00'.join(str(value) for value in first[:-1]).encode('utf-8')
        self.assertEqual(first.hash, hashlib.sha256(text).digest(), 'хеш — sha256 полей паспорта по порядку')


class PassportHashInFramesTest(SnapshotsContractCase):
    def test_every_frame_carries_the_hash_and_the_door_reads_it_without_full_decode(self):
        kernel = self.make_snapshot_kernel()
        with as_module('tester'):
            passport = kernel.acts.kernel_get_act_atomic(act_names.MACHINE_PASSPORT_ACT_NAME).run().value
        self.room(kernel)
        context = self.context(kernel)
        i_frame = context.capture_frame()
        self.assertEqual(self.header(i_frame).machine_passport_hash, passport.hash)
        self.room(kernel)
        p_frame = context.try_capture_p_frame()
        self.assertFalse(p_frame.is_degenerate)
        self.assertEqual(self.header(p_frame).machine_passport_hash, passport.hash)
        read = kernel.snapshots.kernel_read_frame_passport_hash_non_atomic
        self.assertEqual(read(i_frame.bytes), passport.hash)
        self.assertEqual(read(p_frame.bytes), passport.hash)
        self.assertIsNone(read(context.try_capture_p_frame().bytes), 'вырожденный P заголовка не несёт')
        with self.assertRaises(ValueError):
            read(kernel_serialize_non_atomic([19, 92]))     # первая запись — не заголовок кадра
        self.release(kernel, context)


class FirstValueOfBlockTest(SnapshotsContractCase):
    def test_first_value_and_the_end_of_the_block(self):
        data = kernel_serialize_non_atomic(['первое', 1992, b'\x09\x05'])
        self.assertEqual(kernel_deserialize_first_non_atomic(data), ('первое', len(data)))
        empty = kernel_serialize_non_atomic([])
        self.assertEqual(kernel_deserialize_first_non_atomic(empty)[0], None)
