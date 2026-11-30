# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Linux: procfs, sysfs и локальный том из пространства монтирования процесса."""
import os
import platform
import re
from pathlib import Path

from . import _smbios
from ._common import arch, disk, environment, gpu, gpu_board_vendor, gpu_vendor, inventory, layer, record, unavailable, vm_model
from ._memory_types import memory_inventory, memory_type

#: Файловые системы с локальным интерфейсом, включая корни контейнеров.
_LOCAL_ROOT_TYPES = frozenset(('ext2', 'ext3', 'ext4', 'btrfs', 'xfs', 'f2fs', 'zfs', 'bcachefs', 'ntfs3', 'vfat',
                               'overlay', 'tmpfs', 'rootfs', 'ramfs', 'squashfs', 'erofs', 'aufs'))
_PCI_GPU = re.compile(r'^0x03[0-9a-f]{4}$')
_DRM_CARD = re.compile(r'^card[0-9]+$')
_DOCKER_SCOPE = re.compile(r'(?:^|/)(?:docker/[0-9a-f]{12,64}|docker-[0-9a-f]{12,64}\.scope)(?:/|$)')
_PODMAN_SCOPE = re.compile(r'(?:^|/)libpod-[0-9a-f]{12,64}\.scope(?:/|$)')
_LIMIT = 4 * 1024 * 1024
_EDAC_ROOT = '/sys/devices/system/edac/mc'
_EDAC_CONTROLLER = re.compile(r'mc[0-9]+')
_EDAC_DIMM = re.compile(r'(?:dimm|rank)[0-9]+')
# Обозначения из edac_mem_types, которые уточняют поколение или используют другой вариант имени.
_EDAC_ALIASES = {'SDR': 'SDRAM', 'RMBS': 'RDRAM', 'Low-Power-DDR3-RAM': 'LPDDR3', 'Low-Power-DDR4-RAM': 'LPDDR4',
                 'High-bandwidth-memory-Gen2': 'HBM2', 'High-bandwidth-memory-Gen3': 'HBM3'}


def _bytes(path, limit):
    # hardware-data-source
    with open(path, 'rb') as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise OSError('system source exceeds the read limit')
    return raw


def _text(path, limit=4096):
    return _bytes(path, limit).decode('utf-8', errors='replace').strip()


def _optional(path, limit=4096):
    try:
        return _text(path, limit) or None
    except OSError:
        return None


def _number(text, base=10):
    try:
        value = int(text, base)
    except (ValueError, TypeError):
        return None
    return value if value >= 0 else None


def _marker(path):
    try:
        os.stat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return None
    return True


def os_info(fields=None):
    # hardware-data-source
    info = os.uname()
    distro = {}
    if fields is None or fields & {'build', 'distribution', 'distribution_version'}:
        try:
            distro = platform.freedesktop_os_release()
        except OSError:
            pass
    fields = dict(family='Linux', version=info.release, architecture=arch(info.machine),
                  distribution=distro.get('NAME'), distribution_version=distro.get('VERSION_ID'),
                  **({'build': distro.get('BUILD_ID')} if fields is not None and 'build' in fields else {}))
    return record(**fields)


def cpu_info(fields=None):
    # hardware-data-source
    fields = {'model', 'logical_count', 'physical_count'} if fields is None else fields
    rows = (_optional('/proc/cpuinfo', _LIMIT) or '') if fields & {'model', 'vendor', 'physical_count'} else ''
    labels = {}
    for line in rows.splitlines():
        key, separator, value = line.partition(':')
        if separator and value.strip():
            labels.setdefault(key.strip(), value.strip())
    model = labels.get('model name') or labels.get('Hardware')
    if model is None and 'CPU implementer' in labels and 'CPU part' in labels:
        model = f'ARM {labels["CPU implementer"]}:{labels["CPU part"]}'
    physical = set()
    blocks = [block for block in rows.split('\n\n') if block.strip()]
    for block in blocks:
        topology = {key.strip(): value.strip() for line in block.splitlines()
                  for key, separator, value in (line.partition(':'),) if separator}
        if 'physical id' not in topology or 'core id' not in topology:
            physical = None
            break
        physical.add((topology['physical id'], topology['core id']))
    values = {
        'model': model,
        'vendor': labels.get('vendor_id') or labels.get('CPU implementer'),
        'logical_count': os.cpu_count() if 'logical_count' in fields else None,
        'physical_count': (len(physical) if physical else _sysfs_cores()) if 'physical_count' in fields else None,
        'frequency': _frequency() if 'frequency' in fields else None,
    }
    if values['vendor']:
        values['vendor'] = {'GenuineIntel': 'Intel', 'AuthenticAMD': 'AMD', '0x41': 'Arm'}.get(
            values['vendor'], values['vendor'])
    return record(**{name: values[name] for name in fields})


def _sysfs_cores():
    # hardware-data-source
    entries, _ = _entries('/sys/devices/system/cpu')
    groups = {_optional(entry / 'topology' / 'thread_siblings_list')
              for entry in entries if re.fullmatch(r'cpu[0-9]+', entry.name)}
    return len(groups) if groups and None not in groups else None


def _frequency():
    # hardware-data-source
    entries, _ = _entries('/sys/devices/system/cpu/cpufreq')
    policies = [entry for entry in entries if re.fullmatch(r'policy[0-9]+', entry.name)]
    for key, kind in (('base_frequency', 'base'), ('cpuinfo_max_freq', 'reported_max')):
        speeds = [_number(_optional(policy / key)) for policy in policies]
        if speeds and all(speeds):
            return max(speeds) * 1000, kind
    return None


def board_info(fields=None):
    # hardware-data-source
    model = _optional('/sys/class/dmi/id/board_name') or _optional('/sys/firmware/devicetree/base/model')
    return record(model=model.rstrip('\0') or None if model else None)


def display_info(fields):
    from ._linux_display import read_displays
    return read_displays(fields)


def memory_info(fields=None):
    # hardware-data-source
    fields = {}
    for line in _text('/proc/meminfo', _LIMIT).splitlines():
        name, _, value = line.partition(':')
        parts = value.split()
        if name in ('MemTotal', 'MemAvailable') and len(parts) == 2 and parts[1] == 'kB':
            number = _number(parts[0])
            if number is not None:
                fields[name] = number * 1024
    return record(total_bytes=fields.get('MemTotal'), available_bytes=fields.get('MemAvailable'))


def memory_types(fields):
    # hardware-data-source
    try:
        table = _bytes('/sys/firmware/dmi/tables/DMI', _LIMIT)
    except OSError:
        table = b''
    firmware = _smbios.memory_devices(table)
    return firmware if firmware['status'] != 'unavailable' else _edac_memory_types()


def _edac_type(label):
    for prefix in ('Unbuffered-', 'Registered-', 'FullyBuffered-', 'Load-Reduced-'):
        if label.startswith(prefix):
            label = label[len(prefix):].removesuffix('-RAM')
            break
    return memory_type(_EDAC_ALIASES.get(label, label))


def _edac_memory_types():
    # hardware-data-source
    controllers, incomplete = _entries(_EDAC_ROOT)
    types = set()
    for controller in controllers:
        if not _EDAC_CONTROLLER.fullmatch(controller.name):
            continue
        entries, limited = _entries(controller)
        incomplete |= limited
        for entry in entries:
            if _EDAC_DIMM.fullmatch(entry.name):
                label = _optional(entry / 'dimm_mem_type')
                if label != 'Empty':
                    types.add(_edac_type(label) if label else None)
    return memory_inventory(types, incomplete)


def _entries(path):
    try:
        return sorted(Path(path).iterdir()), False
    except OSError:
        return (), True


def gpu_info(fields=None):
    # hardware-data-source
    fields = {'name', 'vendor_id', 'device_id', 'dedicated_bytes'} if fields is None else fields
    pci, pci_limited = _entries('/sys/bus/pci/devices')
    drm, drm_limited = _entries('/sys/class/drm')
    devices = {}
    for entry in pci:
        kind = _optional(entry / 'class')
        if kind and _PCI_GPU.fullmatch(kind):
            try:
                devices[entry.resolve(strict=True)] = None
            except OSError:
                pci_limited = True
    for card in drm:
        if _DRM_CARD.fullmatch(card.name):
            try:
                device = (card / 'device').resolve(strict=True)
            except OSError:
                drm_limited = True
                continue
            devices[device] = card
    items = []
    for device, card in devices.items():
        name = (_optional(device / 'product_name') or _optional(device / 'model')) if 'name' in fields else None
        vendor_id = _number(_optional(device / 'vendor'), 16) if fields & {'vendor', 'vendor_id'} else None
        device_id = _number(_optional(device / 'device'), 16) if 'device_id' in fields else None
        dedicated = _number(_optional(device / 'mem_info_vram_total')) if 'dedicated_bytes' in fields else None
        if card is not None and name is None and 'name' in fields:
            name = _optional(card / 'device' / 'product_name')
        item = gpu(name, vendor_id, device_id, dedicated)
        if 'vendor' in fields:
            item['vendor'] = gpu_vendor(vendor_id)
        if 'board_vendor' in fields:
            item['board_vendor'] = gpu_board_vendor(_number(_optional(device / 'subsystem_vendor'), 16))
        items.append(item)
    return inventory(items, pci_limited or drm_limited)


def system_volume(fields=None):
    # hardware-data-source
    roots = set()
    for line in _text('/proc/self/mountinfo', _LIMIT).splitlines():
        left, separator, right = line.partition(' - ')
        fields = left.split()
        mount = right.split()
        if separator and len(fields) >= 6 and fields[4] == '/' and mount:
            roots.add(mount[0])
    if not roots:
        return unavailable()
    if not roots.issubset(_LOCAL_ROOT_TYPES):
        return unavailable('volume_locality_unknown')
    info = os.statvfs('/')
    return record(total_bytes=info.f_blocks * info.f_frsize, available_bytes=info.f_bavail * info.f_frsize)


def storage_devices(fields=None):
    # hardware-data-source
    fields = {'model', 'capacity_bytes', 'kind'} if fields is None else fields
    entries, limited = _entries('/sys/block')
    items = []
    for entry in entries:
        if entry.name.startswith(('loop', 'ram', 'zram', 'dm-', 'md', 'sr', 'fd')):
            continue
        sectors = _number(_optional(entry / 'size')) if 'capacity_bytes' in fields else None
        model = (_optional(entry / 'device' / 'model') or _optional(entry / 'device' / 'name')) if 'model' in fields else None
        rotation = _optional(entry / 'queue' / 'rotational') if 'kind' in fields else None
        kind = {'0': 'non_rotational', '1': 'rotational'}.get(rotation)
        if sectors is None and model is None and kind is None:
            limited = True
            continue
        items.append(disk(model, sectors * 512 if sectors is not None else None, kind))
    return inventory(items, limited)


def _container(cgroups, manager, docker_marker, podman_marker):
    evidence = {}
    if docker_marker:
        evidence['docker'] = ['docker_marker']
    if podman_marker:
        evidence['podman'] = ['podman_marker']
    if manager in ('docker', 'podman'):
        evidence.setdefault(manager, []).append('container_manager')
    if cgroups is not None:
        for kind, pattern in (('docker', _DOCKER_SCOPE), ('podman', _PODMAN_SCOPE)):
            if any(pattern.search(line.split(':', 2)[2]) for line in cgroups.splitlines()
                   if ':/' in line):
                evidence.setdefault(kind, []).append('cgroup')
    if len(evidence) == 1:
        kind, signals = next(iter(evidence.items()))
        return layer('detected', kind, *signals)
    if len(evidence) > 1:
        return layer('unknown', None, 'conflicting_markers')
    if manager:
        return layer('detected', None, 'container_manager')
    if cgroups is not None and docker_marker is False and podman_marker is False:
        return layer('not_detected', None, 'container_probes')
    return layer()


def _wsl(kernel_release):
    if not kernel_release:
        return layer()
    release = kernel_release.casefold()
    if 'microsoft-standard' in release or 'wsl2' in release:
        return layer('detected', 'wsl2', 'kernel_release')
    if 'microsoft' in release:
        return layer('detected', None, 'kernel_release')
    return layer('not_detected', None, 'kernel_release')


def execution_environment(fields=None):
    # hardware-data-source
    fields = {'vm', 'container', 'wsl'} if fields is None else fields
    wsl = _wsl(os.uname().release) if fields & {'vm', 'wsl'} else layer()
    vm, container = layer(), layer()
    if 'vm' in fields:
        vm = vm_model(_optional('/sys/class/dmi/id/sys_vendor'), _optional('/sys/class/dmi/id/product_name'), 'dmi_model')
        if wsl['kind'] == 'wsl2' and vm['status'] != 'detected':
            vm = layer('detected', 'hyper_v', 'wsl2_kernel')
    if 'container' in fields:
        container = _container(_optional('/proc/self/cgroup', _LIMIT), _optional('/run/host/container-manager'),
                               _marker('/.dockerenv'), _marker('/run/.containerenv'))
    return environment(vm, container, wsl)
