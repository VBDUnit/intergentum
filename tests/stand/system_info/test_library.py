# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проверки автономных ручек на текущей ОС и признаки среды из синтетических данных."""
import ctypes as C
import platform
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import call, patch

from modules.hardware.lib import system_info
from modules.hardware.lib.system_info import _linux, _windows
from modules.hardware.lib.system_info._common import vm_model
from modules.hardware.lib.system_info.fields import valid_result


@unittest.skipUnless(platform.system() in ('Linux', 'Windows', 'Darwin'), 'supported operating systems only')
class LibraryTests(unittest.TestCase):
    def test_seven_operations(self):
        for name in system_info.__all__:
            with self.subTest(operation=name):
                reply = getattr(system_info, name)()
                self.assertEqual(set(reply), {'status', 'data', 'issues', 'scope'})
                self.assertIn(reply['status'], ('ok', 'partial', 'unavailable', 'unsupported'))
                self.assertEqual(reply['scope'], 'visible_os')

    def test_baseline(self):
        self.assertTrue(system_info.get_os_info()['data']['version'])
        self.assertGreater(system_info.get_cpu_info()['data']['logical_count'], 0)
        self.assertGreater(system_info.get_memory_info()['data']['total_bytes'], 0)
        volume = system_info.get_system_volume()['data']
        self.assertGreater(volume['total_bytes'], 0)
        self.assertLessEqual(0, volume['available_bytes'])
        self.assertLessEqual(volume['available_bytes'], volume['total_bytes'])


class EnvironmentTests(unittest.TestCase):
    def test_docker_inside_vm(self):
        sources = {'/sys/class/dmi/id/sys_vendor': 'QEMU', '/sys/class/dmi/id/product_name': 'Standard PC',
                   '/proc/self/cgroup': '0::/docker-' + 'a' * 64 + '.scope'}
        with patch.object(_linux, '_optional', side_effect=lambda path, *_: sources.get(path)):
            with patch.object(_linux, '_marker', return_value=False), patch.object(_linux, 'os') as operating_system:
                operating_system.uname.return_value.release = '6.8.0'
                layers = _linux.execution_environment()['data']
        self.assertEqual(layers['vm']['kind'], 'kvm_qemu')
        self.assertEqual(layers['container']['kind'], 'docker')
        self.assertEqual(layers['container']['evidence'], ('cgroup',))

    def test_absent_and_conflicting_signals(self):
        self.assertEqual(_linux._container(None, None, None, None)['status'], 'unknown')
        self.assertEqual(_linux._container('0::/', None, False, False)['status'], 'not_detected')
        self.assertEqual(_linux._container('0::/', None, True, True)['evidence'], ('conflicting_markers',))
        self.assertEqual(_linux._container('0::/', 'lxc', False, False)['status'], 'detected')

    def test_wsl2(self):
        with patch.object(_linux, '_optional', return_value=None), patch.object(_linux, '_marker', return_value=False):
            with patch.object(_linux, 'os') as operating_system:
                operating_system.uname.return_value.release = '6.6.87.2-microsoft-standard-WSL2'
                layers = _linux.execution_environment()['data']
        self.assertEqual(layers['wsl']['kind'], 'wsl2')
        self.assertEqual(layers['vm']['status'], 'detected')

    def test_windows_firmware_model_contains_no_hypervisor_host_assumption(self):
        formatted = bytes((1, 6, 0, 0, 1, 2))
        body = formatted + b'Microsoft Corporation\0Surface Laptop\0\0'
        raw = b'\0\x03\x04\0' + len(body).to_bytes(4, 'little') + body
        maker, model = _windows._smbios_model(raw)
        self.assertEqual(vm_model(maker, model, 'smbios_model')['status'], 'not_detected')
        self.assertEqual(vm_model(maker, 'Virtual Machine', 'smbios_model')['kind'], 'hyper_v')
        self.assertEqual(_windows._smbios_model(raw[:-1]), (None, None))

    def test_remote_root_is_not_queried(self):
        mountinfo = '19 1 0:5 / / rw - nfs server:/share rw'
        with patch.object(_linux, '_text', return_value=mountinfo), patch.object(_linux, 'os') as operating_system:
            self.assertEqual(_linux.system_volume()['status'], 'unavailable')
            operating_system.statvfs.assert_not_called()


class GpuBoardVendorTests(unittest.TestCase):
    def test_windows_uses_low_word_of_subsystem_id_for_each_adapter(self):
        names = ('gpu_vendor', 'gpu_board_vendor')
        subsystems = (0xABCD1569, 0x1569FFFF)

        def create(_guid, address):
            C.cast(address, C.POINTER(C.c_void_p))[0] = 1
            return 0

        def enumerate_adapter(_factory, index, address):
            if index == len(subsystems):
                return 0x887A0002  # DXGI_ERROR_NOT_FOUND
            C.cast(address, C.POINTER(C.c_void_p))[0] = index + 2
            return 0

        def describe(adapter, address):
            value = C.cast(address, C.POINTER(_windows._AdapterDesc)).contents
            value.vendor = 0x10DE
            value.subsystem = subsystems[adapter.value - 2]
            return 0

        methods = {12: enumerate_adapter, 10: describe}
        with (patch.object(system_info.sys, 'platform', 'win32'),
              patch.object(_windows, '_function', return_value=create),
              patch.object(_windows, '_method', side_effect=lambda _, index, *_types: methods[index]),
              patch.object(_windows, '_release')):
            report = system_info.collect(names)
        self.assertTrue(valid_result(report, names))
        self.assertEqual(report['fields']['gpu_vendor'], {'status': 'ok', 'value': ('NVIDIA', 'NVIDIA')})
        self.assertEqual(report['fields']['gpu_board_vendor'], {'status': 'partial', 'value': ('Palit', None)})

    def test_linux_reads_subsystem_vendor_only_for_board_vendor(self):
        with TemporaryDirectory() as directory:
            device = Path(directory).resolve()
            for name, value in (('class', '0x030000'), ('vendor', '0x10de'), ('subsystem_vendor', '0x1569')):
                (device / name).write_text(value, encoding='ascii')
            directories = {'/sys/bus/pci/devices': ([device], False), '/sys/class/drm': ([], False)}
            with (patch.object(system_info.sys, 'platform', 'linux'),
                  patch.object(_linux, '_entries', side_effect=directories.__getitem__),
                  patch.object(_linux, '_optional', wraps=_linux._optional) as read):
                chipset = system_info.collect(('gpu_vendor',))
                self.assertNotIn(call(device / 'subsystem_vendor'), read.call_args_list)
                read.reset_mock()
                board = system_info.collect(('gpu_board_vendor',))
                self.assertIn(call(device / 'subsystem_vendor'), read.call_args_list)
                self.assertNotIn(call(device / 'vendor'), read.call_args_list)
        self.assertEqual(chipset['fields'], {'gpu_vendor': {'status': 'ok', 'value': ('NVIDIA',)}})
        self.assertEqual(board['fields'], {'gpu_board_vendor': {'status': 'ok', 'value': ('Palit',)}})

    def test_macos_board_vendor_is_unsupported_without_probing_gpu(self):
        with patch.object(system_info.sys, 'platform', 'darwin'), patch.object(system_info, '_read') as read:
            report = system_info.collect(('gpu_board_vendor',))
        read.assert_not_called()
        self.assertEqual(report['fields'], {'gpu_board_vendor': {'status': 'unsupported', 'value': None}})

    def test_board_vendor_wire_value_must_be_a_known_name(self):
        report = {'scope': 'visible_os', 'fields': {'gpu_board_vendor': {'status': 'ok', 'value': ('0x1569',)}}}
        self.assertFalse(valid_result(report, ('gpu_board_vendor',)))
