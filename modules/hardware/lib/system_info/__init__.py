# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Сведения о видимой ОС. Результат ручки — словарь status, data, issues, scope.

Пакет можно импортировать с каталогом modules/hardware/lib в пути импорта.
Обращения к ОС начинаются в ручках, платформенный код загружается при первом запросе.
"""
import sys

from ._common import result, unavailable
from .fields import FIELDS, WINDOWS_DISPLAY_FIELDS, project_field, valid_names

__all__ = ('get_os_info', 'get_cpu_info', 'get_memory_info', 'get_gpu_info',
           'get_system_volume', 'get_storage_devices', 'get_environment')


def _read(operation, properties=None):
    if sys.platform.startswith('linux'):
        from . import _linux as backend
    elif sys.platform == 'win32':
        from . import _windows as backend
    elif sys.platform == 'darwin':
        from . import _macos as backend
    else:
        return result('unsupported', issues=({'field': None, 'reason': 'platform'},))
    try:
        probe = getattr(backend, operation)
        return probe() if properties is None else probe(properties)
    except PermissionError:
        return unavailable('permission_denied')
    except (OSError, AttributeError):
        return unavailable()


def get_os_info():
    return _read('os_info')


def get_cpu_info():
    return _read('cpu_info')


def get_memory_info():
    return _read('memory_info')


def get_gpu_info():
    return _read('gpu_info')


def get_system_volume():
    return _read('system_volume')


def get_storage_devices():
    return _read('storage_devices')


def get_environment():
    return _read('execution_environment')


def collect(fields):
    """Прочитать выбранные поля и вернуть только их безопасное представление."""
    if not valid_names(fields):
        raise ValueError('invalid hardware fields')
    unsupported = WINDOWS_DISPLAY_FIELDS if sys.platform != 'win32' else frozenset()
    if sys.platform != 'win32' and not sys.platform.startswith('linux'):
        unsupported = unsupported | {'gpu_board_vendor'}
    groups = {}
    for name in fields:
        if name in unsupported:
            continue
        group, prop, _kind = FIELDS[name]
        groups.setdefault(group, set()).add(prop)
    reports = {group: _read(group, props) for group, props in groups.items()}
    return {'scope': 'visible_os',
            'fields': {name: {'status': 'unsupported', 'value': None} if name in unsupported
                       else project_field(name, reports[FIELDS[name][0]]) for name in fields}}
