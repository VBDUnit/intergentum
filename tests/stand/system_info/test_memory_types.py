# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""RAM type sources and projection through the collector's field catalog."""
import ctypes as C
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from modules.hardware import selection
from modules.hardware.lib import system_info
from modules.hardware.lib.system_info import _linux, _macos_registry, _smbios, _windows
from modules.hardware.lib.system_info.fields import project_field, valid_result

_END = b'\x7f\x04\x00\x00\x00\x00'
_RAM_FIELD = ('ram_type',)


def _device(memory_kind, size=0x4000):
    data = bytearray(0x13)
    data[0:2] = bytes((17, len(data)))
    data[0x0c:0x0e] = size.to_bytes(2, 'little')
    data[0x12] = memory_kind
    return bytes(data) + b'firmware string\0\0'


class MemoryTypesTests(unittest.TestCase):
    def test_smbios_reports_only_unique_categories_of_populated_devices(self):
        table = _device(0x22) + _device(0x22) + _device(0x23) + _device(0x1a, size=0) + _END
        field = project_field('ram_type', _smbios.memory_devices(table))
        self.assertEqual(field, {'status': 'ok', 'value': ('DDR5', 'LPDDR5')})

    def test_smbios_keeps_known_categories_when_some_data_is_missing(self):
        for tail in (_device(0x02) + _END, _device(0x23)[:-1], b'\x11\x00'):
            with self.subTest(tail=tail):
                field = project_field('ram_type', _smbios.memory_devices(_device(0x22) + tail))
                self.assertEqual(field, {'status': 'partial', 'value': ('DDR5',)})
        only_empty = project_field('ram_type', _smbios.memory_devices(_device(0x22, size=0) + _END))
        self.assertEqual(only_empty, {'status': 'unavailable', 'value': None})

    def test_windows_uses_the_raw_smbios_provider(self):
        table = _device(0x22) + _END
        raw = b'\0\x03\x06\0' + len(table).to_bytes(4, 'little') + table

        def read(provider, identifier, buffer, size):
            self.assertEqual((provider, identifier), (0x52534d42, 0))
            if buffer is not None:
                self.assertEqual(size, len(raw))
                C.memmove(buffer, raw, len(raw))
            return len(raw)

        with patch.object(system_info.sys, 'platform', 'win32'), patch.object(_windows, '_win', return_value=read) as win:
            report = system_info.collect(_RAM_FIELD)
        self.assertEqual(win.call_args.args[0], 'GetSystemFirmwareTable')
        self.assertTrue(valid_result(report, _RAM_FIELD))
        self.assertEqual(report['fields']['ram_type'], {'status': 'ok', 'value': ('DDR5',)})

    def test_linux_uses_edac_when_dmi_is_unreadable(self):
        root = Path('/sys/devices/system/edac/mc')
        controller = root / 'mc0'
        entries = {root: [controller, root / 'unrelated'], controller: [controller / 'dimm0', controller / 'rank1']}
        labels = {controller / 'dimm0' / 'dimm_mem_type': 'Registered-DDR5',
                  controller / 'rank1' / 'dimm_mem_type': 'Unknown'}
        with patch.object(_linux, '_bytes', side_effect=PermissionError) as read:
            with patch.object(_linux, '_entries', side_effect=lambda path: (entries[Path(path)], False)):
                with patch.object(_linux, '_optional', side_effect=labels.get):
                    field = project_field('ram_type', _linux.memory_types({'kind'}))
        self.assertEqual(read.call_args.args[0], '/sys/firmware/dmi/tables/DMI')
        self.assertEqual(field, {'status': 'partial', 'value': ('DDR5',)})

    def test_linux_selects_dmi_only_for_ram_type(self):
        with patch.object(_linux, '_bytes', return_value=_device(0x1a) + _END), patch.object(_linux, '_edac_memory_types') as edac:
            self.assertEqual(project_field('ram_type', _linux.memory_types({'kind'}))['value'], ('DDR4',))
        edac.assert_not_called()
        with patch.object(system_info.sys, 'platform', 'linux'), patch.object(_linux, '_bytes') as read:
            with patch.object(_linux, '_text', return_value='MemTotal: 1024 kB'):
                report = system_info.collect(('ram_total_bytes',))
        self.assertEqual(report['fields']['ram_total_bytes']['value'], 1024 * 1024)
        read.assert_not_called()

    def test_macos_reads_only_dram_type_and_releases_registry_values(self):
        entry, key, value = 10, 20, 30
        from_path, read = Mock(return_value=entry), Mock(return_value=value)
        release_entry, release_value = Mock(), Mock()
        functions = {'IORegistryEntryFromPath': from_path, 'IOObjectRelease': release_entry,
                     'IORegistryEntryCreateCFProperty': read}
        with patch.object(_macos_registry, 'io', side_effect=lambda name, *_: functions[name]):
            with patch.object(_macos_registry, 'cf', return_value=release_value):
                with patch.object(_macos_registry, 'string_ref', return_value=key) as create_string:
                    with patch.object(_macos_registry, '_firmware_text', return_value='LPDDR5'):
                        with patch.object(system_info.sys, 'platform', 'darwin'):
                            report = system_info.collect(_RAM_FIELD)
        self.assertEqual(report['fields']['ram_type'], {'status': 'ok', 'value': ('LPDDR5',)})
        from_path.assert_called_once_with(0, b'IODeviceTree:/chosen')
        create_string.assert_called_once_with(b'dram-type')
        read.assert_called_once_with(entry, key, None, 0)
        self.assertEqual(release_value.call_args_list, [call(value), call(key)])
        release_entry.assert_called_once_with(entry)

    def test_wire_validation_rejects_free_form_strings(self):
        report = {'fields': {'ram_type': {'status': 'ok', 'value': ('DDR5 detail',)}}, 'scope': 'visible_os'}
        self.assertFalse(valid_result(report, _RAM_FIELD))

    def test_architecture_adds_bitness_for_known_names_only(self):
        with patch.object(selection.texts, 'label', return_value='bits'):
            self.assertEqual(selection._display('architecture', 'x86_64'), 'x86_64 (64 bits)')
            self.assertEqual(selection._display('architecture', 'armv7l'), 'armv7l (32 bits)')
            self.assertEqual(selection._display('architecture', 'other'), 'other')
