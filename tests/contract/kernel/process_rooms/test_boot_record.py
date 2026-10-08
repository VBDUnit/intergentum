# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Запись сборки (070 §2 п.3–4; вердикт архитектора по вопросу 6 отчёта 1.14): всё, что точка входа читает мимо актов,
идёт через один маленький читатель (`launch/small_file_reader.py`) — он проверяет размер до чтения, запоминает путь
и байты и пишет строку в stderr; ядро получает прочитанное при сборке, дописывает свою запись мимо актов (boot-лог)
и строки boot-лога до «boot complete», запечатывает и отдаёт дверью `kernel_get_boot_record_atomic`."""
import dataclasses
import io
import os

from kernel.boot_record import BootRecord, FileRead, FileWrite
from launch.small_file_reader import SmallFileReader, SmallFileReaderError
from tests.contract.kernel.process_rooms._support import ChannelsContractCase


class SmallFileReaderTest(ChannelsContractCase):
    def _file(self, name, data):
        path = os.path.join(self._tmp_dir(), name)
        with open(path, 'wb') as stream:
            stream.write(data)
        return path

    def test_reads_records_and_reports_each_file(self):
        path = self._file('global_settings.toml', 'a = 1\n"имя" = "x"\n'.encode('utf-8'))
        trace = io.StringIO()
        reader = SmallFileReader(max_bytes=1024, trace=trace)
        self.assertEqual(reader.read_toml(path, 'настройки ядра'), {'a': 1, 'имя': 'x'})
        self.assertEqual(reader.reads(), (FileRead(path, 'a = 1\n"имя" = "x"\n'.encode('utf-8')),))
        self.assertIn(path, trace.getvalue(), 'строка в stderr на каждое чтение')

    def test_file_over_the_ceiling_is_refused_before_reading(self):
        path = self._file('huge.toml', b'x' * 100)
        reader = SmallFileReader(max_bytes=10, trace=io.StringIO())
        with self.assertRaises(SmallFileReaderError) as caught:
            reader.read_bytes(path, 'табель модулей')
        self.assertIn('10', str(caught.exception))
        self.assertEqual(reader.reads(), (), 'отказанное в запись сборки не попадает')

    def test_missing_file_and_bad_toml_are_diagnosable(self):
        reader = SmallFileReader(max_bytes=1024, trace=io.StringIO())
        with self.assertRaises(SmallFileReaderError):
            reader.read_bytes(os.path.join(self._tmp_dir(), 'нет.toml'), 'настройки ядра')
        bad = self._file('bad.toml', b'= = =')
        with self.assertRaises(SmallFileReaderError):
            reader.read_toml(bad, 'настройки ядра')


class BootRecordTest(ChannelsContractCase):
    def test_kernel_seals_reads_its_bootlog_write_and_lines_until_boot_complete(self):
        reads = (FileRead('/etc/global_settings.toml', b'a = 1\n'),)
        bootlog = os.path.join(self._tmp_dir(), 'boot.log')
        kernel, _ = self.make_channels_kernel(attach=False, boot_reads=reads, bootlog_path=bootlog)
        record = kernel.kernel_get_boot_record_atomic()
        self.assertIsInstance(record, BootRecord)
        self.assertEqual(record.reads, reads)
        self.assertEqual(record.writes, (FileWrite(bootlog, 'a'),), 'мимо актов пишется только boot-лог')
        self.assertTrue(record.bootlog_lines, 'строки boot-лога до «boot complete» — в записи')
        self.assertIn('boot complete', record.bootlog_lines[-1])
        with self.assertRaises(dataclasses.FrozenInstanceError):
            record.reads = ()
        self.assertIsInstance(record.bootlog_lines, tuple)

    def test_without_bootlog_and_entry_point_the_record_is_empty_but_present(self):
        kernel, _ = self.make_channels_kernel(attach=False)
        record = kernel.kernel_get_boot_record_atomic()
        self.assertEqual((record.reads, record.writes, record.bootlog_lines), ((), (), ()))

    def test_module_context_has_the_door(self):
        from kernel.modules.context import ModuleContext
        self.assertTrue(hasattr(ModuleContext, 'kernel_get_boot_record_atomic'))
