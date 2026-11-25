# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Закрытый перечень выбираемых характеристик и форма ответа."""

# Ручка адаптера, свойство, вид значения. count использует результат перечисления.
FIELDS = {
    'display_count': ('display_info', 'count', 'int'),
    'display_resolution': ('display_info', 'resolution', 'resolution'),
    'display_refresh_hz': ('display_info', 'refresh_hz', 'hz'),
    'display_model': ('display_info', 'model', 'str'),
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
    'os_name': ('os_info', 'family', 'str'),
    'os_version': ('os_info', 'version', 'str'),
    'os_build': ('os_info', 'build', 'str'),
    'cpu_vendor': ('cpu_info', 'vendor', 'str'),
    'cpu_logical_count': ('cpu_info', 'logical_count', 'int'),
    'gpu_vendor': ('gpu_info', 'vendor', 'str'),
    'gpu_vendor_id': ('gpu_info', 'vendor_id', 'int'),
    'gpu_device_id': ('gpu_info', 'device_id', 'int'),
    'gpu_unified_memory': ('gpu_info', 'unified_memory', 'bool'),
    'storage_kind': ('storage_devices', 'kind', 'storage_kind'),
    'ram_available_bytes': ('memory_info', 'available_bytes', 'bytes'),
    'os_architecture': ('os_info', 'architecture', 'str'),
    'os_distribution': ('os_info', 'distribution', 'str'),
    'os_distribution_version': ('os_info', 'distribution_version', 'str'),
    'environment_vm': ('execution_environment', 'vm', 'environment'),
    'environment_container': ('execution_environment', 'container', 'environment'),
    'environment_wsl': ('execution_environment', 'wsl', 'environment'),
}
INVENTORIES = frozenset(('display_info', 'gpu_info', 'storage_devices'))
STATUSES = frozenset(('ok', 'partial', 'unavailable', 'unsupported'))
ENVIRONMENT_KINDS = frozenset(('apple_virtualization', 'hyper_v', 'virtualbox', 'vmware', 'kvm_qemu', 'parallels',
                               'xen', 'docker', 'podman', 'wsl1', 'wsl2'))
MAX_ITEMS = 256
MAX_LABEL = 240


def valid_names(names):
    return (isinstance(names, tuple) and 0 < len(names) <= len(FIELDS)
            and all(isinstance(name, str) and name in FIELDS for name in names)
            and len(set(names)) == len(names))


def _integer(value):
    return type(value) is int and 0 <= value < 2 ** 64


def normalize(kind, value):
    if kind == 'str':
        if isinstance(value, str):
            return ''.join(char for char in value if char.isprintable())[:MAX_LABEL].strip() or None
    elif kind in ('bytes', 'int') and _integer(value):
        return value
    elif kind == 'bool' and type(value) is bool:
        return value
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
                and all(v is None and status == 'partial' or _valid_value(kind, v) for v in value))
    return _valid_value(kind, value)


def _valid_value(kind, value):
    clean = normalize(kind, value)
    return clean is not None and value == clean
