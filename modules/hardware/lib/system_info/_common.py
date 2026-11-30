# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общий формат результатов, единицы измерения и признаки среды."""


def result(status, data=None, issues=()):
    return {'status': status, 'data': data, 'issues': tuple(issues), 'scope': 'visible_os'}


def unavailable(reason='source_unavailable'):
    return result('unavailable', issues=({'field': None, 'reason': reason},))


def record(**fields):
    issues = tuple({'field': name, 'reason': 'source_unavailable'} for name, value in fields.items() if value is None)
    if len(issues) == len(fields):
        return unavailable()
    return result('partial' if issues else 'ok', fields, issues)


def inventory(items, limited=False):
    issues = tuple({'field': name, 'item': index, 'reason': 'source_unavailable'}
                   for index, item in enumerate(items) for name, value in item.items() if value is None)
    if limited:
        issues += ({'field': None, 'reason': 'enumeration_incomplete'},)
    if limited and not items:
        return result('unavailable', issues=issues)
    return result('partial' if issues else 'ok', items, issues)


def gpu(name=None, vendor_id=None, device_id=None, dedicated_bytes=None, unified_memory=None):
    return dict(name=name, vendor_id=vendor_id, device_id=device_id, dedicated_bytes=dedicated_bytes,
                unified_memory=unified_memory)


def disk(model=None, capacity_bytes=None, kind=None):
    return dict(model=model, capacity_bytes=capacity_bytes, kind=kind)


def arch(name):
    name = name.casefold()
    return {'amd64': 'x86_64', 'x64': 'x86_64', 'aarch64': 'arm64', 'i386': 'x86', 'i686': 'x86'}.get(name, name) or None


def layer(status='unknown', kind=None, *evidence):
    return dict(status=status, kind=kind, evidence=evidence)


def vm_model(manufacturer, model, source):
    maker = (manufacturer or '').strip().casefold()
    product = (model or '').strip().casefold()
    kind = None
    if product.startswith('virtualmac'):
        kind = 'apple_virtualization'
    elif maker == 'microsoft corporation' and product == 'virtual machine':
        kind = 'hyper_v'
    elif product == 'virtualbox' or maker == 'innotek gmbh':
        kind = 'virtualbox'
    elif maker.startswith('vmware') or product.startswith('vmware'):
        kind = 'vmware'
    elif maker in ('qemu', 'kvm') or product.startswith(('kvm', 'qemu', 'standard pc (q35', 'standard pc (i440fx')):
        kind = 'kvm_qemu'
    elif maker.startswith('parallels') or product.startswith('parallels'):
        kind = 'parallels'
    elif maker == 'xen' or product == 'hvm domu':
        kind = 'xen'
    if kind:
        return layer('detected', kind, source)
    if product and product not in ('none', 'unknown', 'default string', 'system product name',
                                   'to be filled by o.e.m.', 'not specified'):
        return layer('not_detected', None, source)
    return layer()


def environment(vm, container=None, wsl=None):
    layers = {'vm': vm, 'container': container or layer(), 'wsl': wsl or layer()}
    issues = tuple({'field': name, 'reason': 'insufficient_evidence'}
                   for name, item in layers.items() if item['status'] == 'unknown')
    return result('partial' if issues else 'ok', layers, issues)


def gpu_vendor(vendor_id):
    return {0x1002: 'AMD', 0x10DE: 'NVIDIA', 0x8086: 'Intel', 0x106B: 'Apple',
            0x13B5: 'Arm', 0x5143: 'Qualcomm'}.get(vendor_id)


# PCI vendor IDs, применяемые как идентификаторы производителя подсистемы.
_GPU_BOARD_VENDORS = {
    0x1002: 'AMD', 0x1025: 'Acer', 0x1028: 'Dell', 0x103C: 'HP', 0x1043: 'ASUS',
    0x10DE: 'NVIDIA', 0x1458: 'Gigabyte', 0x1462: 'MSI', 0x1569: 'Palit', 0x1682: 'XFX',
    0x17AA: 'Lenovo', 0x1849: 'ASRock', 0x196E: 'PNY', 0x19DA: 'Zotac', 0x1DA2: 'Sapphire',
    0x3842: 'EVGA', 0x8086: 'Intel',
}
GPU_BOARD_VENDOR_NAMES = frozenset(_GPU_BOARD_VENDORS.values())


def gpu_board_vendor(subsystem_vendor_id):
    return _GPU_BOARD_VENDORS.get(subsystem_vendor_id)
