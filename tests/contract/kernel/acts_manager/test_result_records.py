# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Результаты встроенных актов — именованные кортежи, объявленные ядром (вердикт архитектора по S-15 второго
ревью): одна форма записи на каталог 041_builtin, поля по имени, граница типов (арх 041 §4) знает ровно эти
записи — чужой именованный кортеж за границу не проходит, граница остаётся замкнутой."""
import collections
import datetime
import os
import tempfile

from kernel.acts import ActProtocolError, boundary
from kernel.acts import names as act_names
from kernel.acts import results
from tests.contract.kernel.acts_manager._support import ActsContractCase

Foreign = collections.namedtuple('Foreign', 'a b')


class ResultRecordsTest(ActsContractCase):
    def test_declared_records_cross_the_boundary_as_themselves(self):
        samples = (
            results.FileInfo(1, datetime.datetime.now().astimezone(), datetime.datetime.now().astimezone(), False, True, 0o644),
            results.DirEntry('a', False, True, 3), results.DriveInfo('/', 10, 4, 6),
            results.LocalTime(2026, 1, 2, 3, 4, 5, 6, 0), results.PlatformInfo('Linux', 'r', 'x86_64', '3.11'),
            results.MemoryInfo(8, 4), results.FileStamp(10, 123),
        )
        for sample in samples:
            with self.subTest(record=type(sample).__name__):
                self.assertIn(type(sample), results.RECORDS)
                boundary.measure(sample, 1000, 10_000, where='тест')
                clone = boundary.clone(sample)
                self.assertIs(type(clone), type(sample))
                self.assertEqual(clone, sample)
                self.assertIsNot(clone, sample)

    def test_foreign_named_tuple_is_refused(self):
        with self.assertRaises(ActProtocolError):
            boundary.measure(Foreign(1, 2), 1000, 10_000, where='тест')

    def test_builtin_acts_return_the_records(self):
        kernel = self.make_acts_kernel()
        get = kernel.acts.kernel_get_act_atomic
        folder = tempfile.mkdtemp(prefix='fmaos-records-')
        self.addCleanup(lambda: __import__('shutil').rmtree(folder, ignore_errors=True))
        path = os.path.join(folder, 'a.bin')
        get(act_names.FS_FILE_WRITE_ACT_NAME).run(path, b'hello')
        info = get(act_names.FS_FILE_INFO_ACT_NAME).run(path).value
        self.assertIs(type(info), results.FileInfo)
        self.assertEqual((info.size, info.is_file, info.is_dir), (5, True, False))
        listing = get(act_names.FS_DIR_LIST_ACT_NAME).run(folder).value
        self.assertEqual([type(entry) for entry in listing], [results.DirEntry])
        self.assertEqual(listing[0].name, 'a.bin')
        drives = get(act_names.FS_DRIVE_LIST_ACT_NAME).run().value
        self.assertTrue(drives and all(type(drive) is results.DriveInfo for drive in drives))
        local = get(act_names.LOCAL_TIME_ACT_NAME).run().value
        self.assertIs(type(local), results.LocalTime)
        self.assertEqual(len(local), 8)
        platform = get(act_names.PLATFORM_ACT_NAME).run().value
        self.assertIs(type(platform), results.PlatformInfo)
        self.assertTrue(platform.system)
        memory = get(act_names.MEMORY_ACT_NAME).run().value
        self.assertIs(type(memory), results.MemoryInfo)
        stamp = get(act_names.BLOCK_STAT_ACT_NAME).run(path).value
        self.assertIs(type(stamp), results.FileStamp)
        self.assertEqual(stamp.size, 5)
