# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проверка репозитория `tools/check_ignored.py` (ТЗ `TZ_kernel_protected_settings` §2.6): файлы защищённых настроек
модулей и главный ключ не попадают в git."""
import unittest

from tools import check_ignored


class CheckIgnoredTest(unittest.TestCase):
    def test_repository_is_clean(self):
        self.assertEqual(check_ignored.check(), [])

    def test_missing_lines_are_named(self):
        self.assertEqual(check_ignored.missing_lines(''), check_ignored.REQUIRED)
        self.assertEqual(check_ignored.missing_lines('\n'.join(check_ignored.REQUIRED)), ())
        partial = '\n'.join(check_ignored.REQUIRED[1:])
        self.assertEqual(check_ignored.missing_lines(partial), check_ignored.REQUIRED[:1])

    def test_tracked_store_files_are_found(self):
        tracked = ('modules/inference/settings.bin', 'modules/inference/settings.bin.2', 'modules/mcp/settings.lock',
                   'local.bin', 'local.bin.lock', 'modules/inference/settings.toml', 'modules/x/lib/settings.bin',
                   'tests/settings.bin', 'docs_ru/local.bin', 'modules/inference/settings.bin.old')
        self.assertEqual(check_ignored.tracked_protected(tracked),
                         ('modules/inference/settings.bin', 'modules/inference/settings.bin.2',
                          'modules/mcp/settings.lock', 'local.bin', 'local.bin.lock'))


if __name__ == '__main__':
    unittest.main()
