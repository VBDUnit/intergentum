# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Договор сведений о представлении v1: никаких знаний о форматах в GUI."""


def _size(value):
    if value is not None and (type(value) is not int or not 0 <= value <= (1 << 53) - 1):
        raise ValueError('representation size must be a nonnegative safe integer or None')
    return value


def description(value, settings, limit):
    """Нормализовать сведения поставщика; None означает старого поставщика с неизвестной оценкой."""
    value = {} if value is None else value
    if not isinstance(value, dict) or type(value.get('version', 1)) is not int or value.get('version', 1) != 1:
        raise ValueError('representation description version must be 1')
    mode = value.get('mode', 'finite')
    if mode not in ('finite', 'stream'):
        raise ValueError('representation mode must be finite or stream')
    mime = value.get('content_type')
    if mime is not None and (not isinstance(mime, str) or len(mime) > 256):
        raise ValueError('representation content_type must be a short string or None')
    resources = value.get('resources', [])
    if not isinstance(resources, list) or len(resources) > 64:
        raise ValueError('representation resources must be a list of at most 64 items')
    made, names = [], set()
    for item in resources:
        if not isinstance(item, dict):
            raise ValueError('representation resource must be a dictionary')
        key = item.get('key')
        if not isinstance(key, str) or not 0 < len(key) <= 128 or key in names:
            raise ValueError('representation resource key must be short and unique')
        names.add(key)
        made.append({'key': key, 'bytes': _size(item.get('bytes'))})
    size = _size(value.get('bytes'))
    total = size
    for item in made:
        total = None if total is None or item['bytes'] is None else total + item['bytes']
    _size(total)
    result = {'version': 1, 'mode': mode, 'content_type': mime, 'bytes': size, 'transfer_bytes': total,
              'decoded_bytes': _size(value.get('decoded_bytes')), 'resources': made}
    if mode == 'stream':
        operation = value.get('operation')
        if not isinstance(operation, str) or not 0 < len(operation) <= 128 or (
                operation.startswith('gui.') and operation != 'gui.body'):
            raise ValueError('stream operation must be a provider operation or gui.body')
        for name, ceiling in (('part_bytes', min(limit, settings.stream_part_bytes)),
                              ('buffer_bytes', limit), ('bytes_per_s', settings.stream_bytes_per_s)):
            amount = _size(value.get(name))
            if not amount:
                raise ValueError(f'stream {name} must be positive')
            result[name] = min(amount, ceiling)
        result['part_bytes'] = min(result['part_bytes'], result['buffer_bytes'])
        result['operation'] = operation
    return result
