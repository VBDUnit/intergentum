# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Фикстуры модулей и файлы настроек для тестов.

Наборы модулей-фикстур лежат в `tests/_dummies/<группа>/<набор>/`; пакет модуля в процессе один — `modules.<имя>`,
поэтому состояние фикстуры читается из `sys.modules`. Файл настроек пишется напрямую (оснастка — не образец; ядро,
которое будет его читать, ещё не собрано).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import sys

from tests.base import ROOT

__all__ = ('DUMMIES_DIR', 'SETTINGS_FILE', 'set_dir', 'module_state', 'toml_value', 'write_settings')

#: Папка всех фикстур; наборы — по группам (имя захода-владельца: `modules_manager`, `process_rooms`, `snapshots`).
DUMMIES_DIR = os.path.join(ROOT, 'tests', '_dummies')
#: Имя файла глобальных настроек процесса системы — то, что читает `launch.main` (070 §2).
SETTINGS_FILE = 'global_settings.toml'


def set_dir(group, name):
    """Абсолютный путь набора фикстур — папка модулей одного сценария; отсутствие — ошибка, не пустая строка."""
    path = os.path.join(DUMMIES_DIR, group, name)
    if not os.path.isdir(path):
        raise FileNotFoundError(f'набора фикстур {group}/{name} нет: {path}')
    return path


def module_state(name):
    """Модуль `state` фикстуры по внутреннему имени пакета (`modules.<имя>.state`), уже импортированный её `init`."""
    return sys.modules[f'modules.{name}.state']


def toml_value(value):
    """Значение в синтаксисе TOML: булево, число, строка, таблица в строке (`{ a = 1 }`)."""
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, dict):
        return '{ ' + ', '.join(f'{key} = {toml_value(item)}' for key, item in value.items()) + ' }'
    return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"') + '"'


def write_settings(folder, **values):
    """Записать `global_settings.toml` с плоскими ключами `values` в `folder`; вернуть путь к файлу."""
    path = os.path.join(folder, SETTINGS_FILE)
    with open(path, 'w', encoding='utf-8') as stream:
        stream.write(''.join(f'{key} = {toml_value(value)}\n' for key, value in values.items()))
    return path
