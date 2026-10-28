# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки ядра в точке входа (ТЗ `TZ_kernel_settings_storage_and_timers` §3.6): умолчания поставки
`kernel/settings.toml`, поверх — текущий файл ядра из папки настроек. Ключ «про запас» (в умолчаниях — только разметка,
без значения: каталог свопа, путь главного ключа) из текущего файла действует, как у двери чтения настроек; ключа,
которого нет и в разметке, — нет (строка в stderr)."""
import contextlib
import io
import os
import tempfile
import unittest

from kernel.launch_config import LaunchConfiguration
from launch.main import _settings
from launch.small_file_reader import SmallFileReader


class LaunchSettingsTest(unittest.TestCase):
    def settings(self, current):
        folder = tempfile.mkdtemp(prefix='launch-settings-')
        self.addCleanup(__import__('shutil').rmtree, folder, True)
        os.makedirs(os.path.join(folder, 'kernel'))
        with open(os.path.join(folder, 'kernel', 'settings.toml'), 'w', encoding='utf-8') as stream:
            stream.write(current)
        trace, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(errors):
            result = _settings(LaunchConfiguration(settings_dir=folder), SmallFileReader(max_bytes=1 << 20, trace=trace))
        return result, errors.getvalue()

    def test_spare_keys_of_the_current_file_apply(self):
        swap = os.path.join(tempfile.gettempdir(), 'swap-1992')
        settings, trace = self.settings(f'block_swap_dir = "{swap}"\nkernel_language = "ru"\n')
        self.assertEqual(settings.block_swap_dir, swap)
        self.assertEqual(settings.kernel_language, 'ru')
        self.assertNotIn('block_swap_dir', trace, 'ключ «про запас» — не устаревший')

    def test_unknown_key_is_reported_and_not_applied(self):
        settings, trace = self.settings('no_such_setting_0905 = 1\n')
        self.assertIn('no_such_setting_0905', trace)
        self.assertFalse(hasattr(settings, 'no_such_setting_0905'))


if __name__ == '__main__':
    unittest.main()
