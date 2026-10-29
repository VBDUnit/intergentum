# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки ядра в точке входа (ТЗ `TZ_kernel_settings_storage_and_timers` §3.6): умолчания поставки
`kernel/settings.toml`, поверх — текущий файл ядра из папки настроек. Ключ «про запас» (в умолчаниях — только разметка,
без значения: каталог свопа, путь главного ключа) из текущего файла действует, как у двери чтения настроек; ключа,
которого нет и в разметке, — нет (строка в stderr)."""
import asyncio
import contextlib
import io
import os
import unittest

from kernel.launch_config import LaunchConfiguration
from kernel.launch_config import system_root
from launch.main import (EXIT_INTERRUPTED, _settings, _wait_for_shutdown, _with_absolute_modules_dir,
                         _with_default_modules_dir)
from sync.async_floor import AsyncManualResetEvent
from launch.small_file_reader import SmallFileReader
from tests._support import world


class LaunchSettingsTest(unittest.TestCase):
    def settings(self, current):
        folder = world.make_temp_dir('launch-settings-')
        self.addCleanup(world.remove_tree, folder, True)
        world.makedirs(os.path.join(folder, 'kernel'))
        world.write_text(os.path.join(folder, 'kernel', 'settings.toml'), current)
        trace, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(errors):
            result = _settings(LaunchConfiguration(settings_dir=folder), SmallFileReader(max_bytes=1 << 20, trace=trace))
        return result, errors.getvalue()

    def test_spare_keys_of_the_current_file_apply(self):
        swap = os.path.join(world.temp_root(), 'swap-1992')
        settings, trace = self.settings(f'block_swap_dir = "{swap}"\nkernel_language = "ru"\n')
        self.assertEqual(settings.block_swap_dir, swap)
        self.assertEqual(settings.kernel_language, 'ru')
        self.assertNotIn('block_swap_dir', trace, 'ключ «про запас» — не устаревший')

    def test_unknown_key_is_reported_and_not_applied(self):
        settings, trace = self.settings('no_such_setting_0905 = 1\n')
        self.assertIn('no_such_setting_0905', trace)
        self.assertFalse(hasattr(settings, 'no_such_setting_0905'))


class LaunchModulesDirTest(unittest.TestCase):
    """Папка модулей приводится к абсолютной до ядра: модули получают пути своих папок от ядра, и относительный путь
    `--modules modules` ломал тех, кто требует абсолютный (каталог фасадов `typhon_heavy`, находка 29.10)."""

    def test_relative_modules_dir_becomes_absolute(self):
        config = _with_absolute_modules_dir(LaunchConfiguration(modules_dir='modules'))
        self.assertTrue(os.path.isabs(config.modules_dir))
        self.assertEqual(config.modules_dir, world.abspath('modules'))

    def test_absent_modules_dir_stays_absent(self):
        self.assertIsNone(_with_absolute_modules_dir(LaunchConfiguration()).modules_dir)

    def test_default_is_the_modules_folder_of_the_system(self):
        """Решение владельца 29.10: `python -m launch.main` без флагов поднимает систему целиком — папка `modules`
        рядом с пакетами `kernel/` и `launch/`, от текущей папки процесса не зависит."""
        config = _with_default_modules_dir(LaunchConfiguration.parse([]))
        self.assertEqual(config.modules_dir, os.path.join(system_root(), 'modules'))
        self.assertTrue(os.path.isabs(config.modules_dir))

    def test_no_modules_and_explicit_folder_are_kept(self):
        self.assertIsNone(_with_default_modules_dir(LaunchConfiguration.parse(['--no_modules'])).modules_dir)
        self.assertEqual(_with_default_modules_dir(LaunchConfiguration.parse(['--modules=/m'])).modules_dir, '/m')


class _Kernel:
    """Двойник ядра для ожидания завершения: событие «завершено», код выхода, дверь завершения."""

    def __init__(self):
        self.shutdown_completed = AsyncManualResetEvent(name='test.shutdown_completed')
        self.exit_code = None
        self.requested = []

    async def kernel_shutdown_async(self, code):
        self.requested.append(code)
        self.exit_code = code
        self.shutdown_completed.set()
        return code


class InterruptTest(unittest.TestCase):
    """Ctrl+C на Windows (находка владельца 29.10): у цикла нет обработчиков сигналов, `asyncio.run` отменяет главную
    задачу точки входа; отмена не обрабатывалась — после закрытия цикла вылетал KeyboardInterrupt, перехватчик ядра
    ставил задачу завершения в закрытый цикл и падал вторично. Отмена главной задачи — просьба завершиться штатно."""

    def test_cancel_of_the_main_task_is_a_clean_shutdown(self):
        kernel = _Kernel()

        async def scenario():
            task = asyncio.ensure_future(_wait_for_shutdown(kernel))
            await asyncio.sleep(0)
            task.cancel()                       # так делает asyncio.Runner по Ctrl+C
            return await task
        self.assertEqual(asyncio.run(scenario()), EXIT_INTERRUPTED)
        self.assertEqual(kernel.requested, [EXIT_INTERRUPTED])
        self.assertEqual(EXIT_INTERRUPTED, 130, '128 + SIGINT, как у обработчика сигналов на POSIX')

    def test_normal_shutdown_returns_the_kernel_code(self):
        kernel = _Kernel()

        async def scenario():
            task = asyncio.ensure_future(_wait_for_shutdown(kernel))
            await asyncio.sleep(0)
            await kernel.kernel_shutdown_async(0)
            return await task
        self.assertEqual(asyncio.run(scenario()), 0)


if __name__ == '__main__':
    unittest.main()
