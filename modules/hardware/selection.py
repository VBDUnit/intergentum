# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Правила выбора и формат выдачи полей."""
from modules.hardware import state, texts
from modules.hardware.lib.system_info.fields import FIELDS, INVENTORIES, valid_names

_MAX_ANSWER = 16384
_ARCH_BITS = {'x86': 32, 'arm': 32, 'armv6l': 32, 'armv7l': 32, 'armv8l': 32,
              'x86_64': 64, 'arm64': 64, 'riscv64': 64, 'ppc64': 64, 'ppc64le': 64, 's390x': 64}


def parse(value):
    if not isinstance(value, str) or not 0 < len(value) <= 4096:
        raise ValueError('invalid hardware fields')
    names = tuple(part.strip(' \t') for part in value.split(','))
    if not valid_names(names):
        raise ValueError('invalid hardware fields')
    return names


def enabled(names):
    collect = state.SETTINGS.collect
    return tuple(name for name in names if getattr(collect, name))


def _display(kind, value):
    if value is None:
        return texts.label('unavailable')
    if kind == 'bytes':
        return f'{value} B ({value / (1024 ** 3):.2f} GiB)'
    if kind == 'hz':
        return f'{value:.6g} Hz'
    if kind == 'resolution':
        return f'{value[0]} × {value[1]} px'
    if kind == 'frequency':
        return f'{value[0] / 1_000_000:g} MHz ({texts.label(value[1])})'
    if kind == 'architecture' and value in _ARCH_BITS:
        return f'{value} ({_ARCH_BITS[value]} {texts.label("bits")})'
    if kind == 'environment':
        status = texts.label(value['status'])
        return f'{status} ({value["kind"]})' if value['kind'] else status
    if kind == 'surround':
        return _display_surround(value)
    if kind == 'encoding':
        return {'rgb': 'RGB', 'ycbcr444': 'YCbCr 4:4:4', 'ycbcr422': 'YCbCr 4:2:2', 'ycbcr420': 'YCbCr 4:2:0'}[value]
    if kind == 'quantization_range':
        return texts.label(value)
    if kind == 'bpc':
        return f'{value} bpc'
    if kind == 'bool':
        return texts.label('true' if value else 'false')
    return str(value)


def _display_surround(value):
    source = texts.label(value['source'])
    state = texts.label(value['state'])
    if value['state'] == 'inactive':
        return f'{state} ({source})'
    count = value['panel_count']
    arrangement = texts.label(value['axis'] or 'unknown')
    panels = f'{texts.label("panels")} {count if count is not None else texts.label("unknown")}'
    layout = texts.label(value['layout_source'] or 'unknown')
    bezel = value['bezel_corrected']
    correction = texts.label('unknown' if bezel is None else 'true' if bezel else 'false')
    return f'{state} ({source}), {panels}, {arrangement} ({layout}), {texts.label("bezel_correction")} {correction}'


def _lines(names, values):
    yield 'scope: visible_os'
    for name in names:
        item = values.get(name, {'status': 'disabled', 'value': None})
        status, value = item['status'], item['value']
        group, prop, kind = FIELDS[name]
        if value is None:
            yield f'{name}: {texts.label(status)}'
        elif group in INVENTORIES and prop != 'count':
            suffix = f' ({texts.label(status)})' if status != 'ok' else ''
            yield f'{name}{suffix}:'
            if not value:
                yield '  []'
            for index, entry in enumerate(value, 1):
                yield f'  {index}. {_display(kind, entry)}'
        else:
            suffix = f' ({texts.label(status)})' if status != 'ok' else ''
            yield f'{name}: {_display(kind, value)}{suffix}'


def render(names, values):
    output, size = [], 0
    for line in _lines(names, values):
        size += len(line) + 1
        if size > _MAX_ANSWER - 256:
            output.append(texts.variant('truncated'))
            break
        output.append(line)
    return '\n'.join(output)
