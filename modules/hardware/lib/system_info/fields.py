# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Закрытый перечень выбираемых характеристик и форма ответа."""
from ._common import GPU_BOARD_VENDOR_NAMES
from ._memory_types import RAM_TYPES

# Ручка адаптера, свойство, вид значения. count использует результат перечисления.
FIELDS = {
    'display_count': ('display_info', 'count', 'int'),
    'display_resolution': ('display_info', 'resolution', 'resolution'),
    'display_refresh_hz': ('display_info', 'refresh_hz', 'hz'),
    'display_model': ('display_info', 'model', 'str'),
    'display_surround': ('display_info', 'surround', 'surround'),
    'display_hdr_active': ('display_info', 'hdr_active', 'bool'),
    'display_bits_per_channel': ('display_info', 'bits_per_channel', 'bpc'),
    'display_color_encoding': ('display_info', 'color_encoding', 'encoding'),
    'display_quantization_range': ('display_info', 'quantization_range', 'quantization_range'),
    'cpu_model': ('cpu_info', 'model', 'str'),
    'cpu_frequency': ('cpu_info', 'frequency', 'frequency'),
    'cpu_physical_cores': ('cpu_info', 'physical_count', 'int'),
    'gpu_count': ('gpu_info', 'count', 'int'),
    'gpu_model': ('gpu_info', 'name', 'str'),
    'gpu_dedicated_bytes': ('gpu_info', 'dedicated_bytes', 'bytes'),
    'board_model': ('board_info', 'model', 'str'),
    'storage_model': ('storage_devices', 'model', 'str'),
    'storage_capacity_bytes': ('storage_devices', 'capacity_bytes', 'bytes'),
    'system_volume_total_bytes': ('system_volume', 'total_bytes', 'bytes'),
    'system_volume_available_bytes': ('system_volume', 'available_bytes', 'bytes'),
    'ram_total_bytes': ('memory_info', 'total_bytes', 'bytes'),
    'ram_type': ('memory_types', 'kind', 'memory_type'),
    'os_name': ('os_info', 'family', 'str'),
    'os_version': ('os_info', 'version', 'str'),
    'os_build': ('os_info', 'build', 'str'),
    'cpu_vendor': ('cpu_info', 'vendor', 'str'),
    'cpu_logical_count': ('cpu_info', 'logical_count', 'int'),
    'gpu_vendor': ('gpu_info', 'vendor', 'str'),
    'gpu_board_vendor': ('gpu_info', 'board_vendor', 'gpu_board_vendor'),
    'gpu_vendor_id': ('gpu_info', 'vendor_id', 'int'),
    'gpu_device_id': ('gpu_info', 'device_id', 'int'),
    'gpu_unified_memory': ('gpu_info', 'unified_memory', 'bool'),
    'storage_kind': ('storage_devices', 'kind', 'storage_kind'),
    'ram_available_bytes': ('memory_info', 'available_bytes', 'bytes'),
    'os_architecture': ('os_info', 'architecture', 'architecture'),
    'os_distribution': ('os_info', 'distribution', 'str'),
    'os_distribution_version': ('os_info', 'distribution_version', 'str'),
    'environment_vm': ('execution_environment', 'vm', 'environment'),
    'environment_container': ('execution_environment', 'container', 'environment'),
    'environment_wsl': ('execution_environment', 'wsl', 'environment'),
}
INVENTORIES = frozenset(('display_info', 'gpu_info', 'storage_devices', 'memory_types'))
WINDOWS_DISPLAY_FIELDS = frozenset(('display_surround', 'display_hdr_active', 'display_bits_per_channel',
                                    'display_color_encoding', 'display_quantization_range'))
STATUSES = frozenset(('ok', 'partial', 'unavailable', 'unsupported'))
ENVIRONMENT_KINDS = frozenset(('apple_virtualization', 'hyper_v', 'virtualbox', 'vmware', 'kvm_qemu', 'parallels',
                               'xen', 'docker', 'podman', 'wsl1', 'wsl2'))
MAX_ITEMS = 256
MAX_LABEL = 240
MAX_SURROUND_PANELS = 64
_SURROUND_KEYS = frozenset(('state', 'source', 'panel_count', 'axis', 'layout_source', 'bezel_corrected'))


def valid_names(names):
    return (isinstance(names, tuple) and 0 < len(names) <= len(FIELDS)
            and all(isinstance(name, str) and name in FIELDS for name in names)
            and len(set(names)) == len(names))


def _integer(value):
    return type(value) is int and 0 <= value < 2 ** 64


def _surround(value):
    if not isinstance(value, dict) or value.keys() != _SURROUND_KEYS:
        return None
    state, source = value['state'], value['source']
    count, axis = value['panel_count'], value['axis']
    layout, bezel = value['layout_source'], value['bezel_corrected']
    if state == 'inactive':
        if source in ('nvapi', 'non_nvidia_output', 'default') and (count, axis, layout, bezel) == (None,) * 4:
            return value
    elif state == 'active':
        if source == 'nvapi' and layout == 'driver' and type(count) is int and 2 <= count <= MAX_SURROUND_PANELS:
            if axis in (None, 'horizontal', 'vertical') and (bezel is None or type(bezel) is bool):
                return value
        if source == 'windows_label' and bezel is None:
            if layout is None and axis is None and count is None:
                return value
            if layout == 'estimate' and type(count) is int and 2 <= count <= 5 and axis in ('horizontal', 'vertical'):
                return value
    return None


def _partial_surround(value):
    return value['state'] == 'active' and value['axis'] is None


def normalize(kind, value):
    if kind in ('str', 'architecture'):
        if isinstance(value, str):
            return ''.join(char for char in value if char.isprintable())[:MAX_LABEL].strip() or None
    elif kind == 'memory_type' and isinstance(value, str) and value in RAM_TYPES:
        return value
    elif kind == 'gpu_board_vendor' and isinstance(value, str) and value in GPU_BOARD_VENDOR_NAMES:
        return value
    elif kind in ('bytes', 'int') and _integer(value):
        return value
    elif kind == 'bool' and type(value) is bool:
        return value
    elif kind == 'bpc' and type(value) is int and 0 < value <= 32:
        return value
    elif kind == 'encoding' and value in ('rgb', 'ycbcr444', 'ycbcr422', 'ycbcr420'):
        return value
    elif kind == 'quantization_range' and value in ('full', 'limited'):
        return value
    elif kind == 'surround':
        return _surround(value)
    elif kind == 'hz' and type(value) in (int, float) and 0 < value <= 10000:
        return value
    elif kind == 'resolution' and isinstance(value, tuple) and len(value) == 2:
        if all(_integer(number) and number for number in value):
            return value
    elif kind == 'frequency' and isinstance(value, tuple) and len(value) == 2:
        if _integer(value[0]) and value[0] and value[1] in ('base', 'nominal', 'reported_max'):
            return value
    elif kind == 'storage_kind' and value in ('rotational', 'non_rotational'):
        return value
    elif kind == 'environment' and isinstance(value, dict):
        status, layer = value.get('status'), value.get('kind')
        if status in ('detected', 'not_detected', 'unknown'):
            return {'status': status, 'kind': layer if isinstance(layer, str) and layer in ENVIRONMENT_KINDS else None}
    return None


def project_field(name, report):
    group, prop, kind = FIELDS[name]
    data = report['data']
    incomplete = any(issue['reason'] == 'enumeration_incomplete' for issue in report['issues'])
    if group in INVENTORIES and isinstance(data, list):
        incomplete |= len(data) > MAX_ITEMS
        if prop == 'count':
            return {'status': 'partial' if incomplete else 'ok', 'value': len(data)}
        values = tuple(normalize(kind, item.get(prop)) for item in data[:MAX_ITEMS])
        if kind == 'surround':
            incomplete |= any(_partial_surround(item) for item in values if item is not None)
        return {'status': 'partial' if incomplete or None in values else 'ok', 'value': values}
    value = normalize(kind, data.get(prop)) if isinstance(data, dict) else None
    status = ('ok' if value is not None else 'unsupported' if report['status'] == 'unsupported' else 'unavailable')
    return {'status': status, 'value': value}


def valid_result(report, names):
    if not isinstance(report, dict) or set(report) != {'fields', 'scope'} or report['scope'] != 'visible_os':
        return False
    values = report['fields']
    return isinstance(values, dict) and set(values) == set(names) and all(
        _valid_field(name, item) for name, item in values.items()
    )


def _valid_field(name, item):
    if not isinstance(item, dict) or set(item) != {'status', 'value'}:
        return False
    status, value = item['status'], item['value']
    if not isinstance(status, str) or status not in STATUSES:
        return False
    if status in ('unavailable', 'unsupported'):
        return value is None
    group, prop, kind = FIELDS[name]
    if group in INVENTORIES and prop != 'count':
        return (isinstance(value, tuple) and len(value) <= MAX_ITEMS
                and all(_valid_entry(kind, v, status) for v in value))
    return _valid_value(kind, value)


def _valid_entry(kind, value, status):
    if value is None:
        return status == 'partial'
    return _valid_value(kind, value) and (kind != 'surround' or status == 'partial' or not _partial_surround(value))


def _valid_value(kind, value):
    clean = normalize(kind, value)
    return clean is not None and value == clean
