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

__all__ = ('DUMMIES_DIR', 'SETTINGS_FILE', 'set_dir', 'module_state', 'toml_value', 'write_settings',
           'forget_foreign_packages')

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


def forget_foreign_packages(folder):
    """Забыть пакеты `modules.<имя>`, которые прежний стенд загрузил из ДРУГОЙ папки, для модулей набора `folder`.

    Ядро держит правило «один модуль — одна папка на процесс» (`kernel/modules/loader.py`), а раннер гоняет все стенды
    в одном процессе; стенды, чьи наборы несут один и тот же модуль (TyphonHeavy и изображения, оболочка и
    изображения), иначе зависели бы от порядка прогона. Зовётся перед загрузкой набора, когда прежнее ядро уже
    остановлено; пакеты из той же папки не трогаются."""
    root = sys.modules.get('modules')
    for name in sorted(os.listdir(folder)):
        full = f'modules.{name}'
        package = sys.modules.get(full)
        paths = list(getattr(package, '__path__', ()) or ())
        if package is None or (paths and os.path.normpath(paths[0]) == os.path.normpath(os.path.join(folder, name))):
            continue
        for loaded in [key for key in sys.modules if key == full or key.startswith(full + '.')]:
            del sys.modules[loaded]
        if root is not None and getattr(root, name, None) is package:
            delattr(root, name)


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
