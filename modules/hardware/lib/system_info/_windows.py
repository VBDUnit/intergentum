# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Windows: Win32, DXGI, SetupAPI и таблица SMBIOS."""
import ctypes as C
import functools
import platform
import sys
import uuid
from ctypes import wintypes as W

from . import _smbios
from ._common import arch, disk, environment, gpu, gpu_board_vendor, gpu_vendor, inventory, layer, record, unavailable, vm_model

_POINTER = C.c_void_p
_INVALID_HANDLE = _POINTER(-1).value
_NOT_FOUND = 0x887A0002
_DISK_INTERFACE = '53f56307-b6bf-11d0-94f2-00a0c91efb8b'
_FACTORY1 = '770aae78-f26f-4dba-a829-253c83d1b387'
_NATIVE_ARCH = {0x014C: 'x86', 0x8664: 'x86_64', 0xAA64: 'arm64', 0x01C4: 'arm'}
_LIMIT = 1024 * 1024


@functools.lru_cache(maxsize=3)
def _dll(name):
    return C.WinDLL(name, use_last_error=True, winmode=0x800)


def _function(library, name, returns, *arguments):
    fn = getattr(_dll(library), name)
    fn.restype, fn.argtypes = returns, arguments
    return fn


def _win(name, returns, *arguments):
    return _function('kernel32', name, returns, *arguments)


class _Guid(C.Structure):
    _fields_ = [('words', C.c_uint32 * 4)]

    @classmethod
    def parse(cls, text):
        return cls.from_buffer_copy(uuid.UUID(text).bytes_le)


class _MemoryStatus(C.Structure):
    _fields_ = [('length', W.DWORD), ('load', W.DWORD), ('total', C.c_uint64), ('available', C.c_uint64),
                ('pagefile', C.c_uint64), ('pagefile_available', C.c_uint64), ('virtual', C.c_uint64),
                ('virtual_available', C.c_uint64), ('extended', C.c_uint64)]


class _AdapterDesc(C.Structure):
    _fields_ = [('name', C.c_wchar * 128), ('vendor', W.UINT), ('device', W.UINT), ('subsystem', W.UINT),
                ('revision', W.UINT), ('dedicated', C.c_size_t), ('system', C.c_size_t), ('shared', C.c_size_t),
                ('luid_low', W.DWORD), ('luid_high', W.LONG), ('flags', W.UINT)]


class _DeviceInterface(C.Structure):
    _fields_ = [('size', W.DWORD), ('guid', _Guid), ('flags', W.DWORD), ('reserved', C.c_size_t)]


def _architecture():
    process = _win('GetCurrentProcess', _POINTER)()
    process_arch, native_arch = W.USHORT(), W.USHORT()
    try:
        query = _win('IsWow64Process2', W.BOOL, _POINTER, C.POINTER(W.USHORT), C.POINTER(W.USHORT))
    except AttributeError:
        return arch(platform.machine())
    if query(process, C.byref(process_arch), C.byref(native_arch)):
        return _NATIVE_ARCH.get(native_arch.value) or arch(platform.machine())
    return arch(platform.machine())


def os_info(fields=None):
    # hardware-data-source
    props = {'family', 'version', 'architecture'} if fields is None else fields
    version = None
    if 'version' in props:
        if fields is None:
            version = platform.win32_ver()[1] or platform.version() or None
        else:
            current = sys.getwindowsversion()
            version = _registry(_WINDOWS_VERSION, 'DisplayVersion') or f'{current.major}.{current.minor}'
    info = record(family='Windows', version=version, architecture=_architecture() if 'architecture' in props else None,
                  **({'build': str(sys.getwindowsversion().platform_version[2])} if 'build' in props else {}))
    info['data'].update(distribution=None, distribution_version=None)
    return info


def _registry(path, name):
    # hardware-data-source
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            value, _ = winreg.QueryValueEx(key, name)
    except OSError:
        return None
    return value.strip() or None if isinstance(value, str) else None


def _physical_cores():
    # hardware-data-source
    query = _win('GetLogicalProcessorInformationEx', W.BOOL, W.DWORD, _POINTER, C.POINTER(W.DWORD))
    length = W.DWORD()
    query(0, None, C.byref(length))               # RelationProcessorCore
    if not 0 < length.value <= _LIMIT:
        return None
    buffer = C.create_string_buffer(length.value)
    if not query(0, buffer, C.byref(length)) or length.value > len(buffer):
        return None
    count, offset = 0, 0
    while offset + 8 <= length.value:
        relation = int.from_bytes(buffer[offset:offset + 4], 'little')
        size = int.from_bytes(buffer[offset + 4:offset + 8], 'little')
        if size < 8 or offset + size > length.value:
            return None
        count += relation == 0
        offset += size
    return count if count and offset == length.value else None


_WINDOWS_VERSION = r'SOFTWARE\Microsoft\Windows NT\CurrentVersion'
_BIOS = r'HARDWARE\DESCRIPTION\System\BIOS'
_CPU = r'HARDWARE\DESCRIPTION\System\CentralProcessor\0'


def _logical_count():
    # hardware-data-source
    return _win('GetActiveProcessorCount', W.DWORD, W.USHORT)(0xffff) or None


def _frequency(count):
    # hardware-data-source
    if count is None or not 0 < count <= 4096:
        return None
    data = ((W.ULONG * 6) * count)()
    query = _function('powrprof', 'CallNtPowerInformation', W.LONG, C.c_int, _POINTER, W.ULONG, _POINTER, W.ULONG)
    if query(11, None, 0, data, C.sizeof(data)) != 0:
        return None
    speed = max(entry[1] for entry in data)
    return (speed * 1000000, 'reported_max') if speed else None


def cpu_info(fields=None):
    # hardware-data-source
    fields = {'model', 'logical_count', 'physical_count'} if fields is None else fields
    count = _logical_count() if fields & {'logical_count', 'frequency'} else None
    vendor = _registry(_CPU, 'VendorIdentifier') if 'vendor' in fields else None
    values = {
        'model': _registry(_CPU, 'ProcessorNameString') if 'model' in fields else None,
        'vendor': {'GenuineIntel': 'Intel', 'AuthenticAMD': 'AMD'}.get(vendor, vendor),
        'logical_count': count,
        'physical_count': _physical_cores() if 'physical_count' in fields else None,
        'frequency': _frequency(count) if 'frequency' in fields else None,
    }
    return record(**{name: values[name] for name in fields})


def board_info(fields=None):
    # hardware-data-source
    return record(model=_registry(_BIOS, 'BaseBoardProduct'))


def display_info(fields):
    from ._windows_display import read_displays
    return read_displays(fields)


def memory_info(fields=None):
    # hardware-data-source
    status = _MemoryStatus(length=C.sizeof(_MemoryStatus))
    read = _win('GlobalMemoryStatusEx', W.BOOL, C.POINTER(_MemoryStatus))
    if not read(C.byref(status)):
        raise C.WinError(C.get_last_error())
    return record(total_bytes=status.total, available_bytes=status.available)


def memory_types(fields):
    return _smbios.memory_devices(_smbios_table(_firmware_table()))


def _method(obj, index, returns, *args):
    table = C.cast(obj, C.POINTER(C.POINTER(_POINTER))).contents
    return C.WINFUNCTYPE(returns, _POINTER, *args)(table[index])


def _release(obj):
    _method(obj, 2, W.ULONG)(obj)


def gpu_info(fields=None):
    # hardware-data-source
    fields = fields or ()
    create = _function('dxgi', 'CreateDXGIFactory1', W.LONG, C.POINTER(_Guid), C.POINTER(_POINTER))
    factory = _POINTER()
    if create(C.byref(_Guid.parse(_FACTORY1)), C.byref(factory)) < 0 or not factory:
        return unavailable()
    adapters = []
    limited = False
    try:
        enum = _method(factory, 12, W.LONG, W.UINT, C.POINTER(_POINTER))
        for index in range(256):
            adapter = _POINTER()
            code = enum(factory, index, C.byref(adapter))
            if code & 0xffffffff == _NOT_FOUND:
                break
            if code < 0 or not adapter:
                limited = True
                break
            try:
                description = _AdapterDesc()
                read = _method(adapter, 10, W.LONG, C.POINTER(_AdapterDesc))
                if read(adapter, C.byref(description)) < 0:
                    limited = True
                elif not description.flags & 2:           # DXGI_ADAPTER_FLAG_SOFTWARE
                    item = gpu(description.name.strip() or None, description.vendor or None,
                               description.device or None, description.dedicated)
                    if 'vendor' in fields:
                        item['vendor'] = gpu_vendor(description.vendor)
                    if 'board_vendor' in fields:
                        # DXGI SubSysId: идентификатор производителя подсистемы в младших 16 битах.
                        item['board_vendor'] = gpu_board_vendor(description.subsystem & 0xffff)
                    adapters.append(item)
            finally:
                _release(adapter)
        else:
            limited = True
    finally:
        _release(factory)
    return inventory(adapters, limited)


def system_volume(fields=None):
    # hardware-data-source
    directory = C.create_unicode_buffer(32768)
    get_directory = _win('GetSystemWindowsDirectoryW', W.UINT, W.LPWSTR, W.UINT)
    if not 0 < get_directory(directory, len(directory)) < len(directory):
        raise C.WinError(C.get_last_error())
    volume = C.create_unicode_buffer(len(directory))
    get_volume = _win('GetVolumePathNameW', W.BOOL, W.LPCWSTR, W.LPWSTR, W.DWORD)
    if not get_volume(directory.value, volume, len(volume)):
        raise C.WinError(C.get_last_error())
    if _win('GetDriveTypeW', W.UINT, W.LPCWSTR)(volume.value) not in (2, 3, 6):
        return unavailable('volume_locality_unknown')
    available, total = C.c_uint64(), C.c_uint64()
    read = _win('GetDiskFreeSpaceExW', W.BOOL, W.LPCWSTR, C.POINTER(C.c_uint64), C.POINTER(C.c_uint64), _POINTER)
    if not read(volume.value, C.byref(available), C.byref(total), None):
        raise C.WinError(C.get_last_error())
    return record(total_bytes=total.value, available_bytes=available.value)


def _drive_info(path, fields):
    # hardware-data-source
    open_device = _win('CreateFileW', _POINTER, W.LPCWSTR, W.DWORD, W.DWORD, _POINTER, W.DWORD, W.DWORD, _POINTER)
    close = _win('CloseHandle', W.BOOL, _POINTER)
    ioctl = _win('DeviceIoControl', W.BOOL, _POINTER, W.DWORD, _POINTER, W.DWORD, _POINTER, W.DWORD,
                 C.POINTER(W.DWORD), _POINTER)
    handle = (open_device(path, 0x80000000, 3, None, 3, 0, None)  # GENERIC_READ
              if 'capacity_bytes' in fields else None)
    can_read = handle not in (None, _INVALID_HANDLE)
    if not can_read:
        handle = open_device(path, 0, 3, None, 3, 0, None)     # метаданные без доступа к содержимому
    if handle in (None, _INVALID_HANDLE):
        return disk()
    length, returned = C.c_int64(), W.DWORD()
    model = kind = capacity = None
    try:
        if can_read and ioctl(handle, 0x7405c, None, 0, C.byref(length), C.sizeof(length), C.byref(returned), None):
            if returned.value == C.sizeof(length) and length.value >= 0:
                capacity = length.value
        if capacity is None and 'capacity_bytes' in fields:
            geometry = C.create_string_buffer(1024)
            if ioctl(handle, 0x700a0, None, 0, geometry, len(geometry), C.byref(returned), None):
                if 32 <= returned.value <= len(geometry):
                    reported = int.from_bytes(geometry.raw[24:32], 'little', signed=True)
                    capacity = reported if reported >= 0 else None
        query = (W.DWORD * 3)()                               # StorageDeviceProperty, PropertyStandardQuery
        data = C.create_string_buffer(8192)
        if 'model' in fields and ioctl(handle, 0x2d1400, C.byref(query), C.sizeof(query),
                                       data, len(data), C.byref(returned), None):
            raw = data.raw[:returned.value]
            if 36 <= returned.value <= len(data):
                offset = int.from_bytes(raw[16:20], 'little')  # ProductIdOffset; серийный номер не читается
                if 36 <= offset < len(raw):
                    name, separator, _ = raw[offset:].partition(b'\0')
                    if separator:
                        model = name.decode('ascii', 'replace').strip() or None
        query[0] = 7                                         # StorageDeviceSeekPenaltyProperty
        penalty = C.create_string_buffer(12)
        if 'kind' in fields and ioctl(handle, 0x2d1400, C.byref(query), C.sizeof(query),
                                      penalty, len(penalty), C.byref(returned), None):
            if 9 <= returned.value <= len(penalty):
                kind = 'rotational' if penalty.raw[8] else 'non_rotational'
    finally:
        close(handle)
    return disk(model, capacity, kind)


def storage_devices(fields=None):
    # hardware-data-source
    fields = {'model', 'capacity_bytes', 'kind'} if fields is None else fields
    interface = _Guid.parse(_DISK_INTERFACE)
    get = _function('setupapi', 'SetupDiGetClassDevsW', _POINTER, C.POINTER(_Guid), W.LPCWSTR, _POINTER, W.DWORD)
    enum = _function('setupapi', 'SetupDiEnumDeviceInterfaces', W.BOOL, _POINTER, _POINTER, C.POINTER(_Guid),
                     W.DWORD, C.POINTER(_DeviceInterface))
    detail = _function('setupapi', 'SetupDiGetDeviceInterfaceDetailW', W.BOOL, _POINTER,
                       C.POINTER(_DeviceInterface), _POINTER, W.DWORD, C.POINTER(W.DWORD), _POINTER)
    destroy = _function('setupapi', 'SetupDiDestroyDeviceInfoList', W.BOOL, _POINTER)
    devices = get(C.byref(interface), None, None, 0x12)        # DIGCF_PRESENT | DIGCF_DEVICEINTERFACE
    if devices in (None, _INVALID_HANDLE):
        raise C.WinError(C.get_last_error())
    items = []
    limited = False
    try:
        for index in range(1024):
            item = _DeviceInterface(size=C.sizeof(_DeviceInterface))
            if not enum(devices, None, C.byref(interface), index, C.byref(item)):
                limited = C.get_last_error() != 259            # ERROR_NO_MORE_ITEMS
                break
            needed = W.DWORD()
            detail(devices, C.byref(item), None, 0, C.byref(needed), None)
            if not 8 <= needed.value <= 65536:
                limited = True
                continue
            buffer = C.create_string_buffer(needed.value)
            C.cast(buffer, C.POINTER(W.DWORD))[0] = 8 if C.sizeof(_POINTER) == 8 else 6
            if not detail(devices, C.byref(item), buffer, len(buffer), None, None):
                limited = True
                continue
            path = buffer.raw[4:].decode('utf-16-le', 'replace').partition('\0')[0]
            if path:
                items.append(_drive_info(path, fields))
            else:
                limited = True
        else:
            limited = True
    finally:
        destroy(devices)
    return inventory(items, limited)


def _smbios_table(raw):
    if len(raw) < 8:
        return b''
    total = 8 + int.from_bytes(raw[4:8], 'little')
    return raw[8:total] if total <= len(raw) else b''


def _smbios_model(raw):
    try:
        for kind, data, string_area in _smbios.structures(_smbios_table(raw)):
            if kind == 1 and len(data) >= 6:
                strings = string_area.split(b'\0')
                return tuple(strings[index - 1].decode('utf-8', 'replace') if 0 < index <= len(strings) else None
                             for index in data[4:6])
    except ValueError:
        return None, None
    return None, None


def _firmware_table():
    # hardware-data-source
    read = _win('GetSystemFirmwareTable', W.UINT, W.DWORD, W.DWORD, _POINTER, W.DWORD)
    provider = int.from_bytes(b'RSMB', 'big')
    count = read(provider, 0, None, 0)
    if not 8 <= count <= _LIMIT:
        return b''
    buffer = C.create_string_buffer(count)
    written = read(provider, 0, buffer, count)
    return buffer.raw[:written] if 8 <= written <= count else b''


def execution_environment(fields=None):
    # hardware-data-source
    if fields is not None:
        vm = (vm_model(_registry(_BIOS, 'SystemManufacturer'), _registry(_BIOS, 'SystemProductName'), 'bios_model')
              if 'vm' in fields else layer())
        return environment(vm)
    maker, model = _smbios_model(_firmware_table())
    return environment(vm_model(maker, model, 'smbios_model'))
