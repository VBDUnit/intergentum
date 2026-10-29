# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.14 §4 п.11 (§1 п.9; 070 §2 п.2): конфигурация запуска — неизменяемый разбор аргументов; тощий argv
ребёнка — без параметров корневой (они едут объектом `launch_params`)."""
import dataclasses

from kernel.launch_config import (LAUNCH_CONFIG_MAX_BYTES, ROOT_ROOM_CHANNEL, ROOT_ROOM_SETTINGS, LaunchConfiguration,
                                  LaunchConfigurationError)
from tests.contract.kernel.process_rooms._support import PROTOCOL_NATIVE, PROTOCOL_TEXT, ChannelsContractCase


class LaunchConfigurationTest(ChannelsContractCase):
    def test_defaults_and_start_message_tail(self):
        config = LaunchConfiguration.parse(['--modules=/m', 'привет,', 'мир'])
        self.assertEqual(config.stdio_protocol, PROTOCOL_TEXT)
        self.assertEqual(config.root_room, ROOT_ROOM_SETTINGS)
        self.assertEqual(config.modules_dir, '/m')
        self.assertIsNone(config.globals_segment)
        self.assertEqual(config.start_message, 'привет, мир')
        with self.assertRaises(dataclasses.FrozenInstanceError):
            config.modules_dir = '/other'

    def test_child_argv_is_thin_and_round_trips(self):
        parent = LaunchConfiguration.parse(['--modules=/m', '--settings_dir=/cfg', '--modules_table=/t.toml', 'хвост'])
        argv = parent.child_arguments(globals_segment='seg_1', kernel_language='ru')
        child = LaunchConfiguration.parse(argv)
        self.assertEqual(child.stdio_protocol, PROTOCOL_NATIVE)
        self.assertEqual(child.root_room, ROOT_ROOM_CHANNEL)
        self.assertEqual((child.modules_dir, child.settings_dir, child.modules_table_path),
                         ('/m', '/cfg', '/t.toml'))
        self.assertEqual((child.globals_segment, child.kernel_language), ('seg_1', 'ru'))
        self.assertEqual(child.start_message, '', 'стартовое сообщение ребёнка едет объектом, не в argv')

    def test_no_modules_flag_and_its_child(self):
        """Решение владельца 29.10: без `--modules` точка входа берёт папку `modules` системы, ядро без модулей —
        флагом `--no_modules`. Конфигурация без папки модулей — «модулей нет»: ребёнок получает `--no_modules` явно,
        иначе он взял бы папку по умолчанию."""
        self.assertFalse(LaunchConfiguration.parse([]).no_modules)
        alone = LaunchConfiguration.parse(['--no_modules'])
        self.assertTrue(alone.no_modules)
        self.assertIsNone(alone.modules_dir)
        for parent in (alone, LaunchConfiguration()):
            child = LaunchConfiguration.parse(parent.child_arguments(globals_segment=None, kernel_language=None))
            self.assertTrue(child.no_modules, parent)
        with_modules = LaunchConfiguration.parse(['--modules=/m'])
        child = LaunchConfiguration.parse(with_modules.child_arguments(globals_segment=None, kernel_language=None))
        self.assertFalse(child.no_modules)
        with self.assertRaises(LaunchConfigurationError):
            LaunchConfiguration.parse(['--modules=/m', '--no_modules'])

    def test_bad_arguments_are_a_diagnosable_error(self):
        with self.assertRaises(LaunchConfigurationError):
            LaunchConfiguration.parse(['--stdio_protocol=json'])
        with self.assertRaises(LaunchConfigurationError):
            LaunchConfiguration.parse(['--root_room=elsewhere'])
        with self.assertRaises(LaunchConfigurationError, msg='--settings снесён: место текущих настроек — папка'):
            LaunchConfiguration.parse(['--settings=/s.toml'])

    def test_config_ceiling_has_physics(self):
        self.assertEqual(LAUNCH_CONFIG_MAX_BYTES, 16 * 1024 * 1024)

    def test_module_reads_the_launch_configuration_through_its_context(self):
        """Модулю старта нужны источник корневой и стартовое сообщение (бутстрап §4 `init`): дверь чтения
        конфигурации запуска; без точки входа — `None`."""
        launch = LaunchConfiguration.parse(['--root_room=channel', 'старт'])
        kernel, _ = self.make_channels_kernel(launch=launch)
        self.assertIs(kernel.kernel_get_launch_configuration_atomic(), launch)
        kernel.shutdown()
        bare, _ = self.make_channels_kernel()
        self.assertIsNone(bare.kernel_get_launch_configuration_atomic())
