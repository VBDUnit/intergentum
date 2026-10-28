# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки в тестах (ТЗ `TZ_kernel_settings_storage_and_timers` §2): изменить настройки ядра или модуля так, как это
делает человек в окне, — копия дверью чтения, значения в ней, запись дверью записи. Ядру теста нужна папка настроек
(`LaunchConfiguration(settings_dir=…)`): без неё запись честно отказывает.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**"""
import os

from kernel.modules import SettingsChangedError
from tests._support.frames import as_module

__all__ = ('write_settings_async', 'current_settings_path')


async def write_settings_async(kernel, target, changes, *, module='tester'):
    """`changes` — `{путь: значение}` (путь — кортеж частей), `None` — вернуть умолчание. → `SettingsWriteOutcome`.
    Модуль успел записать своё (состояния, найденное) — копия перечитывается и изменения ложатся заново, как в окне."""
    with as_module(module):
        while True:
            settings = await kernel.modules.kernel_read_settings_async(target)
            for path, value in changes.items():
                if value is None:
                    settings.reset(path)
                else:
                    settings.set(path, value)
            try:
                return await kernel.modules.kernel_write_settings_async(settings)
            except SettingsChangedError:
                continue


def current_settings_path(settings_dir, target):
    """Текущий файл настроек цели (`None` — ядро) в папке настроек."""
    if target is None:
        return os.path.join(settings_dir, 'kernel', 'settings.toml')
    return os.path.join(settings_dir, 'modules', target, 'settings.toml')
