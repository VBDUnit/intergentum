# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""macOS: sysctl, Metal, Disk Arbitration и локальный том."""
import ctypes as C
import functools
import os
import platform

from ._common import arch, disk, environment, gpu, inventory, layer, record, unavailable, vm_model
from ._memory_types import memory_inventory, memory_type

_POINTER = C.c_void_p
_INDEX = C.c_long
_SYSTEM = None
_OBJC = '/usr/lib/libobjc.A.dylib'
_METAL = '/System/Library/Frameworks/Metal.framework/Metal'
_IOKIT = '/System/Library/Frameworks/IOKit.framework/IOKit'
_CF = '/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation'
_DISKS = '/System/Library/Frameworks/DiskArbitration.framework/DiskArbitration'
_UTF8 = 0x08000100


@functools.lru_cache(maxsize=6)
def _library(path):
    return C.CDLL(path, use_errno=True)


def _function(library, name, returns, *arguments):
    fn = getattr(_library(library), name)
    fn.restype, fn.argtypes = returns, arguments
    return fn


def _sysctl(name):
    # hardware-data-source
    get = _function(_SYSTEM, 'sysctlbyname', C.c_int, C.c_char_p, _POINTER, C.POINTER(C.c_size_t), _POINTER, C.c_size_t)
    length = C.c_size_t()
    if get(name, None, C.byref(length), None, 0) != 0 or not 0 < length.value <= 16384:
        return None
    buffer = C.create_string_buffer(length.value)
    if get(name, buffer, C.byref(length), None, 0) != 0 or length.value > len(buffer):
        return None
    return buffer.raw[:length.value]


def _integer(name):
    raw = _sysctl(name)
    return int.from_bytes(raw, 'little') if raw and len(raw) in (4, 8) else None


def _string(name):
    raw = _sysctl(name)
    return raw.rstrip(b'\0').decode('utf-8', 'replace').strip() or None if raw else None


def os_info(fields=None):
    # hardware-data-source
    props = {'family', 'version', 'architecture'} if fields is None else fields
    machine = None
    if 'architecture' in props:
        machine = 'arm64' if _integer(b'hw.optional.arm64') else platform.machine()
    version = _string(b'kern.osproductversion') or platform.mac_ver()[0] or None if 'version' in props else None
    info = record(family='macOS', version=version, architecture=arch(machine) if machine else None,
                  **({'build': _string(b'kern.osversion')} if 'build' in props else {}))
    info['data'].update(distribution=None, distribution_version=None)
    return info


def cpu_info(fields=None):
    # hardware-data-source
    fields = {'model', 'logical_count', 'physical_count'} if fields is None else fields
    model = _string(b'machdep.cpu.brand_string') if fields & {'model', 'vendor'} else None
    speed = _integer(b'hw.cpufrequency') if 'frequency' in fields else None
    values = {
        'model': model,
        'vendor': model.split()[0] if model and model.split()[0] in ('Apple', 'Intel', 'AMD') else None,
        'frequency': (speed, 'nominal') if speed else None,
        'logical_count': (_integer(b'hw.logicalcpu') or os.cpu_count()) if 'logical_count' in fields else None,
        'physical_count': _integer(b'hw.physicalcpu') if 'physical_count' in fields else None,
    }
    return record(**{name: values[name] for name in fields})


def memory_info(fields=None):
    # hardware-data-source
    # Свободные страницы Mach имеют другой смысл, чем MemAvailable и ullAvailPhys.
    return record(total_bytes=_integer(b'hw.memsize') if fields is None or 'total_bytes' in fields else None,
                  available_bytes=None)


def memory_types(fields):
    from ._macos_registry import dram_type
    return memory_inventory((memory_type(dram_type()),))


def display_info(fields):
    from ._macos_display import read_displays
    return read_displays(fields)


def board_info(fields=None):
    from ._macos_registry import board_model
    return record(model=board_model())


def _objc_send(obj, name, returns, *args, argument_types=()):
    selector = _function(_OBJC, 'sel_registerName', _POINTER, C.c_char_p)(name)
    address = C.cast(_library(_OBJC).objc_msgSend, _POINTER).value
    return C.CFUNCTYPE(returns, _POINTER, _POINTER, *argument_types)(address)(obj, selector, *args)


def _responds(obj, name):
    selector = _function(_OBJC, 'sel_registerName', _POINTER, C.c_char_p)(name)
    return _objc_send(obj, b'respondsToSelector:', C.c_bool, selector, argument_types=(_POINTER,))


def gpu_info(fields=None):
    # hardware-data-source
    fields = {'name', 'unified_memory'} if fields is None else fields
    try:
        objc_class = _function(_OBJC, 'objc_getClass', _POINTER, C.c_char_p)
        copy = _function(_METAL, 'MTLCopyAllDevices', _POINTER)
    except AttributeError:
        return unavailable()
    pool = _objc_send(objc_class(b'NSAutoreleasePool'), b'new', _POINTER)
    devices = None
    try:
        devices = copy()
        if not devices:
            return unavailable()
        count = _objc_send(devices, b'count', C.c_size_t)
        items = []
        for index in range(min(count, 256)):
            device = _objc_send(devices, b'objectAtIndex:', _POINTER, index, argument_types=(C.c_size_t,))
            name = _objc_send(device, b'name', _POINTER) if fields & {'name', 'vendor', 'vendor_id'} else None
            raw = _objc_send(name, b'UTF8String', C.c_char_p) if name else None
            model = raw.decode('utf-8', 'replace') if raw else None
            vendor = next((name for name in ('Apple', 'AMD', 'Intel', 'NVIDIA') if model and name in model), None)
            unified = (_objc_send(device, b'hasUnifiedMemory', C.c_bool)
                       if 'unified_memory' in fields and _responds(device, b'hasUnifiedMemory') else None)
            item = gpu(name=model, vendor_id={'Apple': 0x106b, 'AMD': 0x1002, 'Intel': 0x8086,
                                            'NVIDIA': 0x10de}.get(vendor),
                       unified_memory=unified)
            if 'vendor' in fields:
                item['vendor'] = vendor
            items.append(item)
        return inventory(items, count > 256)
    finally:
        if devices:
            _objc_send(devices, b'release', None)
        if pool:
            _objc_send(pool, b'drain', None)


class _StatFs(C.Structure):
    """64-битный statfs из Darwin sys/mount.h."""
    _fields_ = [
        ('block_size', C.c_uint32), ('io_size', C.c_int32), ('blocks', C.c_uint64), ('free', C.c_uint64),
        ('available', C.c_uint64), ('files', C.c_uint64), ('free_files', C.c_uint64), ('fsid', C.c_int32 * 2),
        ('owner', C.c_uint32), ('type', C.c_uint32), ('flags', C.c_uint32), ('subtype', C.c_uint32),
        ('fstype', C.c_char * 16), ('mount', C.c_char * 1024), ('source', C.c_char * 1024),
        ('flags_ext', C.c_uint32), ('reserved', C.c_uint32 * 7),
    ]


def system_volume(fields=None):
    # hardware-data-source
    # Darwin на x86_64 экспортирует отдельный символ для структуры с INODE64.
    name = 'getfsstat$INODE64' if platform.machine() == 'x86_64' else 'getfsstat'
    query = _function(_SYSTEM, name, C.c_int, _POINTER, C.c_int, C.c_int)
    count = query(None, 0, 2)                                 # MNT_NOWAIT
    if not 0 < count < 16384:
        return unavailable()
    mounts = (_StatFs * (count + 32))()
    count = query(mounts, C.sizeof(mounts), 2)
    if not 0 < count < len(mounts):
        return unavailable()
    root = next((item for item in mounts[:count] if item.mount == b'/'), None)
    if root is None or not root.flags & 0x1000:                # MNT_LOCAL
        return unavailable('volume_locality_unknown')
    info = os.statvfs('/')
    return record(total_bytes=info.f_blocks * info.f_frsize, available_bytes=info.f_bavail * info.f_frsize)


def _disk_description(disk_ref, fields):
    # hardware-data-source
    copy = _function(_DISKS, 'DADiskCopyDescription', _POINTER, _POINTER)
    release = _function(_CF, 'CFRelease', None, _POINTER)
    get = _function(_CF, 'CFDictionaryGetValue', _POINTER, _POINTER, _POINTER)
    boolean = _function(_CF, 'CFBooleanGetValue', C.c_bool, _POINTER)
    number = _function(_CF, 'CFNumberGetValue', C.c_bool, _POINTER, _INDEX, _POINTER)
    string = _function(_CF, 'CFStringGetCString', C.c_bool, _POINTER, _POINTER, _INDEX, C.c_uint32)
    whole_key = _POINTER.in_dll(_library(_DISKS), 'kDADiskDescriptionMediaWholeKey')
    size_key = _POINTER.in_dll(_library(_DISKS), 'kDADiskDescriptionMediaSizeKey')
    model_key = _POINTER.in_dll(_library(_DISKS), 'kDADiskDescriptionDeviceModelKey')
    description = copy(disk_ref)
    if not description:
        return None, True
    try:
        whole = get(description, whole_key)
        if not whole:
            return None, True
        if not boolean(whole):
            return None, False
        protocol_key = _POINTER.in_dll(_library(_DISKS), 'kDADiskDescriptionDeviceProtocolKey')
        protocol = get(description, protocol_key)
        protocol_name = C.create_string_buffer(128)
        if protocol and string(protocol, protocol_name, len(protocol_name), _UTF8):
            if protocol_name.value.lower() in (b'virtual interface', b'disk image'):
                return None, False
        size_ref = get(description, size_key) if 'capacity_bytes' in fields else None
        model_ref = get(description, model_key) if 'model' in fields else None
        size = C.c_int64()
        capacity = size.value if size_ref and number(size_ref, 4, C.byref(size)) and size.value >= 0 else None
        text = C.create_string_buffer(1024)
        model = text.value.decode('utf-8', 'replace').strip() if model_ref and string(
            model_ref, text, len(text), _UTF8) else None
        return disk(model or None, capacity), False
    finally:
        release(description)


def storage_devices(fields=None):
    # hardware-data-source
    fields = {'model', 'capacity_bytes', 'kind'} if fields is None else fields
    matching = _function(_IOKIT, 'IOServiceMatching', _POINTER, C.c_char_p)
    search = _function(_IOKIT, 'IOServiceGetMatchingServices', C.c_int, C.c_uint32, _POINTER, C.POINTER(C.c_uint32))
    next_service = _function(_IOKIT, 'IOIteratorNext', C.c_uint32, C.c_uint32)
    release_service = _function(_IOKIT, 'IOObjectRelease', C.c_int, C.c_uint32)
    parent_of = _function(_IOKIT, 'IORegistryEntryGetParentEntry', C.c_int, C.c_uint32, C.c_char_p, C.POINTER(C.c_uint32))
    conforms = _function(_IOKIT, 'IOObjectConformsTo', C.c_uint32, C.c_uint32, C.c_char_p)
    session_create = _function(_DISKS, 'DASessionCreate', _POINTER, _POINTER)
    create = _function(_DISKS, 'DADiskCreateFromIOMedia', _POINTER, _POINTER, _POINTER, C.c_uint32)
    release = _function(_CF, 'CFRelease', None, _POINTER)
    session = session_create(None)
    if not session:
        return unavailable()
    items = []
    limited = False
    try:
        criteria = matching(b'IOMedia')
        iterator = C.c_uint32()
        if not criteria or search(0, criteria, C.byref(iterator)) != 0:
            return unavailable()
        try:
            for _ in range(4096):
                media = next_service(iterator)
                if not media:
                    break
                try:
                    parent = C.c_uint32()
                    if parent_of(media, b'IOService', C.byref(parent)) != 0:
                        limited = True
                        continue
                    try:
                        native = (conforms(parent.value, b'IOBlockStorageDriver')
                                  or conforms(parent.value, b'IOBlockStorageDevice'))
                        if not native:
                            continue
                    finally:
                        release_service(parent.value)
                    disk_ref = create(None, session, media)
                    if not disk_ref:
                        limited = True
                        continue
                    try:
                        item, failed = _disk_description(disk_ref, fields)
                        limited |= failed
                        if item is not None:
                            items.append(item)
                    finally:
                        release(disk_ref)
                finally:
                    release_service(media)
            else:
                limited = True
        finally:
            release_service(iterator)
    finally:
        release(session)
    return inventory(items, limited)


def execution_environment(fields=None):
    # hardware-data-source
    vm = layer()
    if fields is None or 'vm' in fields:
        vm = vm_model(None, _string(b'hw.model'), 'hardware_model')
        if vm['status'] != 'detected' and _integer(b'kern.hv_vmm_present') == 1:
            vm = layer('detected', None, 'kernel_guest_flag')
    return environment(vm, wsl=layer('not_detected', None, 'os_family'))
