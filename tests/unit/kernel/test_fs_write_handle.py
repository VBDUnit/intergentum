# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки метаданных при открытии и между шагами, контракт настройки записи."""
import os
import stat
from types import SimpleNamespace
from unittest import mock

from kernel.acts.builtin.fs.write_handle import open_file
from kernel.acts.errors import ActRefusedPermissionError
from kernel.settings import KernelSettings
from tests._support import world
from tests.base import FmaosTestCase


class WritePolicyTest(FmaosTestCase):
    def test_default_and_invalid_configuration(self):
        self.assertIs(KernelSettings().fs_deny_multilink_write, True)
        with self.assertRaises((ValueError, TypeError)):
            KernelSettings(fs_deny_multilink_write='false')

    def test_missing_or_unavailable_metadata_does_not_truncate(self):
        path = os.path.join(self.tmp_dir(), 'file')
        world.write_bytes(path, b'contents')
        for result in (OSError('metadata unavailable'), SimpleNamespace(st_mode=stat.S_IFREG)):
            with self.subTest(result=result), mock.patch.object(os, 'fstat', side_effect=[result]):
                with self.assertRaisesRegex(ActRefusedPermissionError, 'не удалось проверить'):
                    with open_file(path, 'wb', True):
                        self.fail('записывающий дескриптор выдан без проверки')
            self.assertEqual(world.read_bytes(path), b'contents')

    def test_failure_after_open_does_not_leave_pending_bytes(self):
        path = os.path.join(self.tmp_dir(), 'file')
        with open_file(path, 'wb', True) as stream:
            stream.write(b'first')
            with mock.patch.object(os, 'fstat', side_effect=OSError('metadata unavailable')):
                with self.assertRaises(ActRefusedPermissionError):
                    stream.write(b'second')
                with self.assertRaises(ActRefusedPermissionError):
                    stream.truncate(0)
                stream.flush()
        self.assertEqual(world.read_bytes(path), b'first')
