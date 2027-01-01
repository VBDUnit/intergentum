# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Внешний JSON локального источника ввода. Разбор только внутри актов GUI."""
import json


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate field')
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError('invalid number')


def _version(value):
    if not isinstance(value, str) or not value.isascii():
        return False
    parts = value.split('.')
    return len(parts) in (3, 4) and all(1 <= len(p) <= 4 and p.isdecimal() for p in parts)


def parse_greeting(text):
    """Формируем новый ответ по белому списку. Неизвестные данные не пересекают границу акта."""
    if not text.lstrip(' \r\n\t').startswith('{'):
        return {'status': 'unexpected'}
    try:
        info = json.loads(text, object_pairs_hook=_object, parse_constant=_invalid_constant)
    except (ValueError, RecursionError):
        return {'status': 'invalid'}
    if info.get('type') != 'server.info.notify.M2A':
        return {'status': 'unexpected'}
    version = info.get('version')
    protocol = info.get('protocol_version')
    if not _version(version) or not _version(protocol):
        return {'status': 'invalid_version'}
    return {'status': 'greeting', 'version': version, 'protocol_version': protocol}
