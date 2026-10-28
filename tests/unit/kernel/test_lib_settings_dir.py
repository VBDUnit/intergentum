# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Папка настроек пользователя по ОС (ТЗ `TZ_kernel_settings_storage_and_timers` §0, §4 п.1): чистая функция над
подставленными платформой, окружением, домашней и текущей папками — без настоящей ОС."""
import ntpath
import posixpath
import unittest

from kernel.lib.settings_dir import SETTINGS_DIR_NAME, settings_dir_for


class SettingsDirTest(unittest.TestCase):
    def test_name(self):
        self.assertEqual(SETTINGS_DIR_NAME, 'Intergentum')

    def test_windows_uses_appdata(self):
        got = settings_dir_for('win32', {'APPDATA': r'C:\Users\u\AppData\Roaming'}, r'C:\Users\u', r'C:\work')
        self.assertEqual(got, ntpath.join(r'C:\Users\u\AppData\Roaming', 'Intergentum'))

    def test_windows_without_appdata_falls_back_to_current_dir(self):
        self.assertEqual(settings_dir_for('win32', {}, r'C:\Users\u', r'C:\work'), ntpath.join(r'C:\work', 'Intergentum'))

    def test_macos_and_ios_use_application_support(self):
        for platform in ('darwin', 'ios'):
            got = settings_dir_for(platform, {}, '/Users/u', '/work')
            self.assertEqual(got, posixpath.join('/Users/u', 'Library', 'Application Support', 'Intergentum'))

    def test_unix_family_uses_xdg_config_home(self):
        for platform in ('linux', 'android', 'freebsd14', 'openbsd7', 'netbsd10'):
            got = settings_dir_for(platform, {'XDG_CONFIG_HOME': '/home/u/cfg'}, '/home/u', '/work')
            self.assertEqual(got, posixpath.join('/home/u/cfg', 'Intergentum'), platform)

    def test_unix_without_xdg_uses_dot_config(self):
        self.assertEqual(settings_dir_for('linux', {}, '/home/u', '/work'), '/home/u/.config/Intergentum')

    def test_relative_xdg_is_ignored(self):
        """Спецификация XDG: относительный путь в переменной недействителен — берётся `~/.config`."""
        self.assertEqual(settings_dir_for('linux', {'XDG_CONFIG_HOME': 'cfg'}, '/home/u', '/work'),
                         '/home/u/.config/Intergentum')

    def test_no_home_falls_back_to_current_dir(self):
        self.assertEqual(settings_dir_for('linux', {}, None, '/work'), '/work/Intergentum')
        self.assertEqual(settings_dir_for('darwin', {}, None, '/work'), '/work/Intergentum')

    def test_unknown_os_uses_current_dir(self):
        for platform in ('emscripten', 'wasi', 'plan9', ''):
            self.assertEqual(settings_dir_for(platform, {'XDG_CONFIG_HOME': '/x'}, '/home/u', '/work'),
                             '/work/Intergentum', platform)


if __name__ == '__main__':
    unittest.main()
