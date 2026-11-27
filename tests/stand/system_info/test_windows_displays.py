# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Windows display selection and native read contracts without a Windows desktop."""
import ctypes as C
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import UUID

from modules.hardware.lib import system_info
from modules.hardware.lib.system_info import _surround, _windows_display as display, _windows_nvapi as nvapi
from modules.hardware.lib.system_info._common import inventory
from modules.hardware.lib.system_info.fields import WINDOWS_DISPLAY_FIELDS, valid_result

_GDI = r'\\.\DISPLAY1'


def _paths(resolutions, clone=False):
    paths, modes = [], []
    for index, resolution in enumerate(resolutions):
        path, mode = display._Path(), display._Mode()
        path.source.id = 0 if clone else index
        path.source.adapter[:], path.target.adapter[:] = (42, 0), (42, 0)
        path.target.id, path.target.index, path.target.available = index + 10, index, 1
        path.target.refresh.numerator, path.target.refresh.denominator = 120, 1
        mode.kind, mode.id, mode.adapter[:] = 2, path.target.id, path.target.adapter[:]
        mode.signal.active[:] = resolution
        paths.append(path)
        modes.append(mode)
    return paths, modes


class DisplayConfig:
    def __init__(self, *, names=(), modern=(), legacy=()):
        self.names, self.modern, self.legacy = names, modern, legacy
        self.calls = []

    def __call__(self, address):
        header = address.contents
        kind, index = header.kind, header.id
        self.calls.append(kind)
        if kind == 1:
            self.assert_address(header, display._SourceName)
            packet = C.cast(address, C.POINTER(display._SourceName)).contents
            packet.name = _GDI if index == 0 else rf'\\.\DISPLAY{index + 1}'
        elif kind == 2:
            self.assert_address(header, display._TargetName)
            packet = C.cast(address, C.POINTER(display._TargetName)).contents
            packet.name = self.names[index - 10]
            packet.flags = 1
        else:
            layout = display._ColorInfo2 if kind == 15 else display._ColorInfo
            self.assert_address(header, layout)
            reply = (self.modern if kind == 15 else self.legacy)[index - 10]
            if isinstance(reply, int):
                return reply
            packet = C.cast(address, C.POINTER(layout)).contents
            packet.bits_per_channel, packet.encoding = reply[:2]
            if kind == 15:
                packet.mode = reply[2]
        return 0

    @staticmethod
    def assert_address(header, layout):
        if header.size != C.sizeof(layout) or tuple(header.adapter) != (42, 0):
            raise AssertionError('incorrect device-info packet')


class WindowsDisplays(unittest.TestCase):
    def collect(self, names, *, api=None, resolutions=None, clone=False):
        topology = None if resolutions is None else _paths(resolutions, clone)
        with patch.object(system_info.sys, 'platform', 'win32'), patch.object(display, '_topology', return_value=topology):
            with patch.object(display, '_function', return_value=api):
                report = system_info.collect(names)
        self.assertTrue(valid_result(report, names))
        return report['fields']

    def test_current_color_info_uses_active_mode_and_keeps_output_positions(self):
        api = DisplayConfig(modern=((8, 0, 0), (10, 1, 1), (12, 2, 2), (0, 3, 99)))
        names = ('display_hdr_active', 'display_bits_per_channel', 'display_color_encoding')
        with patch.object(display._windows_nvapi, 'display_id') as nvidia:
            with patch.object(display._windows_dxgi, 'active_color', return_value=(None, None)) as dxgi:
                fields = self.collect(names, api=api, resolutions=((1920, 1080),) * 4)
        self.assertEqual(fields[names[0]], {'status': 'partial', 'value': (False, False, True, None)})
        self.assertEqual(fields[names[1]], {'status': 'partial', 'value': (8, 10, 12, None)})
        self.assertEqual(fields[names[2]], {'status': 'ok', 'value': ('rgb', 'ycbcr444', 'ycbcr422', 'ycbcr420')})
        self.assertEqual(api.calls, [15, 15, 15, 15, 1])
        nvidia.assert_not_called()
        dxgi.assert_called_once_with((42, 0), r'\\.\DISPLAY4')

    def test_legacy_color_and_hdr_fallback(self):
        api = DisplayConfig(modern=(87,), legacy=((8, 0),))
        names = ('display_hdr_active', 'display_bits_per_channel', 'display_color_encoding')
        with patch.object(display._windows_dxgi, 'active_color', return_value=(True, 10)) as dxgi:
            fields = self.collect(names, api=api, resolutions=((1920, 1080),))
        self.assertEqual([field['value'] for field in fields.values()], [(True,), (8,), ('rgb',)])
        self.assertEqual(api.calls, [15, 9, 1])
        dxgi.assert_called_once_with((42, 0), _GDI)

    def test_clones_keep_separate_targets_without_source_only_fallback(self):
        api = DisplayConfig(names=('LCD A', 'LCD B'), modern=(5, 87), legacy=(0, (10, 1)))
        names = ('display_model', 'display_hdr_active', 'display_bits_per_channel', 'display_quantization_range')
        with patch.object(display._windows_dxgi, 'active_color') as dxgi, patch.object(nvapi, 'display_id') as nvidia:
            fields = self.collect(names, api=api, resolutions=((1920, 1080),) * 2, clone=True)
        self.assertEqual(fields['display_model']['value'], ('LCD A', 'LCD B'))
        self.assertEqual(fields['display_bits_per_channel']['value'], (None, 10))
        self.assertEqual(fields['display_hdr_active']['value'], (None, None))
        self.assertEqual(fields['display_quantization_range']['value'], (None, None))
        self.assertEqual(api.calls, [2, 15, 2, 15, 9])
        nvidia.assert_not_called()
        dxgi.assert_not_called()

    def test_known_outputs_without_driver_confirmation(self):
        names = ('display_surround', 'display_resolution', 'display_count')
        api = DisplayConfig(names=('Ultrawide', '  NV  SURROUND  ', 'NV Surround'))
        resolutions = ((3840, 1080), (11664, 2160), (7680, 1080))
        for driver in (Mock(side_effect=OSError), Mock(return_value=SimpleNamespace(display_id=Mock(return_value=-1)))):
            with self.subTest(driver=driver), patch.object(nvapi, '_driver', driver):
                fields = self.collect(names, api=api, resolutions=resolutions)
            surround = fields['display_surround']
            self.assertEqual(surround['status'], 'partial')
            off, estimated, unknown = surround['value']
            self.assertEqual((off['state'], off['source']), ('inactive', 'default'))
            self.assertEqual((estimated['panel_count'], estimated['axis']), (3, 'horizontal'))
            self.assertEqual((estimated['layout_source'], estimated['bezel_corrected']), ('estimate', None))
            self.assertEqual((unknown['state'], unknown['layout_source']), ('active', None))
            self.assertEqual(fields['display_resolution']['value'], resolutions)
            self.assertEqual(fields['display_count']['value'], 3)

    def test_driver_layout_takes_priority_and_range_requires_all_members(self):
        regions = [(0, 0, 5800, 2160), (5864, 0, 11664, 2160)]
        api = DisplayConfig(names=('NV Surround',))
        names = ('display_surround', 'display_quantization_range')
        with patch.object(nvapi, 'display_id', return_value=17) as match:
            with patch.object(nvapi, 'viewports', return_value=(regions, True)):
                with patch.object(nvapi, 'quantization_range', return_value=None) as quantization:
                    fields = self.collect(names, api=api, resolutions=((11664, 2160),))
        result, = fields['display_surround']['value']
        self.assertEqual((result['source'], result['panel_count'], result['axis']), ('nvapi', 2, 'horizontal'))
        self.assertIs(result['bezel_corrected'], True)
        self.assertEqual(fields['display_quantization_range']['value'], (None,))
        match.assert_called_once_with(_GDI)
        quantization.assert_called_once_with(17, True, 2)

    def test_empty_inventory_and_topology_failure_are_distinct(self):
        names = ('display_surround', 'display_count')
        self.assertEqual(self.collect(names, resolutions=())['display_surround'], {'status': 'ok', 'value': ()})
        self.assertEqual(self.collect(names)['display_surround'], {'status': 'unavailable', 'value': None})

    def test_unsupported_fields_do_not_probe_or_change_existing_fields(self):
        names = tuple(WINDOWS_DISPLAY_FIELDS)
        for platform in ('linux', 'darwin'):
            with self.subTest(platform=platform), patch.object(system_info.sys, 'platform', platform):
                with patch.object(system_info, '_read', return_value=inventory([{'resolution': (1920, 1080)}])) as read:
                    report = system_info.collect(names)
                    self.assertEqual(set(report['fields']), set(names))
                    self.assertTrue(all(item == {'status': 'unsupported', 'value': None}
                                        for item in report['fields'].values()))
                    read.assert_not_called()
                    mixed = system_info.collect(names + ('display_resolution',))['fields']
                    self.assertEqual(mixed['display_resolution']['value'], ((1920, 1080),))
                    self.assertEqual({name: mixed[name] for name in names}, report['fields'])
                    read.assert_called_once_with('display_info', {'resolution'})

    def test_cpu_vendor_does_not_enter_display_collector(self):
        with patch.object(system_info.sys, 'platform', 'win32'), patch.object(display, '_topology') as display_query:
            with patch.object(nvapi, '_driver') as driver, patch.object(system_info._windows, 'cpu_info') as cpu:
                cpu.return_value = {'status': 'ok', 'data': {'vendor': 'AMD'}, 'issues': ()}
                fields = system_info.collect(('cpu_vendor',))['fields']
        self.assertEqual(fields, {'cpu_vendor': {'status': 'ok', 'value': 'AMD'}})
        cpu.assert_called_once_with({'vendor'})
        driver.assert_not_called()
        display_query.assert_not_called()


class SurroundLayouts(unittest.TestCase):
    def test_resolution_estimation(self):
        cases = {(11520, 2160): (3, 'horizontal'), (11664, 2160): (3, 'horizontal'), (11519, 2160): None,
                 (2160, 1920): (2, 'horizontal'), (1920, 3240): (3, 'vertical'), (7680, 1080): None,
                 (13000, 2160): None}
        for mode, expected in cases.items():
            with self.subTest(mode=mode):
                self.assertEqual(_surround.estimate_layout(mode), expected)

    def test_driver_rectangles_keep_known_count_without_guessing_axis(self):
        self.assertEqual(_surround.driver_layout([(0, 0, 1080, 1920), (0, 1950, 1080, 3870)]), (2, 'vertical'))
        self.assertEqual(_surround.driver_layout([(0, 0, 10, 10), (10, 10, 20, 20)]), (2, None))
        self.assertIsNone(_surround.driver_layout([(0, 0, 10, 10), (0, 0, 10, 10)]))

    def test_wire_contract_rejects_unfiltered_or_inconsistent_values(self):
        name = 'display_surround'
        surround = _surround.describe('NV Surround', (7680, 1080), None, None, False)
        report = {'scope': 'visible_os', 'fields': {name: {'status': 'partial', 'value': (surround,)}}}
        self.assertTrue(valid_result(report, (name,)))
        report['fields'][name]['status'] = 'ok'
        self.assertFalse(valid_result(report, (name,)))
        report['fields'][name]['status'] = 'partial'
        surround['display_id'] = 27
        self.assertFalse(valid_result(report, (name,)))
        for name, value in (('display_bits_per_channel', 0), ('display_hdr_active', 1),
                            ('display_color_encoding', 'unknown'), ('display_quantization_range', 'auto')):
            report['fields'] = {name: {'status': 'ok', 'value': (value,)}}
            self.assertFalse(valid_result(report, (name,)))


class DxgiReads(unittest.TestCase):
    def test_adapter_lookup_requests_the_windows_sdk_interface(self):
        module = display._windows_dxgi
        adapter_iid = UUID('2411e7e1-12ac-4ccf-bd14-9798e8534dc0').bytes_le

        def create(iid, output):
            C.cast(output, C.POINTER(C.c_void_p))[0] = 1
            return 0

        def find(factory, luid, iid, output):
            self.assertEqual((factory.value, luid.low, luid.high), (1, 42, -1))
            if C.string_at(iid, 16) != adapter_iid:
                return -2147467262  # E_NOINTERFACE
            C.cast(output, C.POINTER(C.c_void_p))[0] = 2
            return 0

        desc = module._OutputDesc1(color_space=12, bits_per_color=10)
        with patch.object(module, '_function', return_value=create), patch.object(module, '_method', return_value=find):
            with patch.object(module, '_outputs', return_value=desc), patch.object(module, '_release'):
                self.assertEqual(module.active_color((42, 0xffffffff), _GDI), (True, 10))


class NvapiReads(unittest.TestCase):
    def test_current_viewports_and_bezel_flag(self):
        def read(identifier, width, height, regions, bezel):
            self.assertEqual((identifier, width, height, len(regions)), (17, 0, 0, 64))
            regions[0], regions[1] = nvapi._Rect(0, 0, 1920, 1080), nvapi._Rect(2000, 0, 3920, 1080)
            C.cast(bezel, C.POINTER(C.c_uint8))[0] = 1
            return 0

        with patch.object(nvapi, '_driver', return_value=SimpleNamespace(viewports=read)):
            self.assertEqual(nvapi.viewports(17), ([(0, 0, 1920, 1080), (2000, 0, 3920, 1080)], True))

    def test_color_get_versions_and_range(self):
        for native, expected in ((0, 'full'), (1, 'limited'), (255, None), (3, None)):
            calls = []

            def read(identifier, data):
                self.assertEqual(identifier, 17)
                version = C.cast(data, C.POINTER(C.c_uint32))[0]
                calls.append(version)
                if version == (5 << 16) + 24:
                    return -9
                self.assertEqual(version, (2 << 16) + 12)
                packet = C.cast(data, C.POINTER(nvapi._Color2)).contents
                self.assertEqual((packet.size, packet.command), (12, 1))
                packet.data.dynamic_range = native
                return 0

            with self.subTest(native=native):
                self.assertEqual(nvapi._output_range(read, 17), expected)
                self.assertEqual(len(calls), 2)
        self.assertIsNone(nvapi._output_range(Mock(return_value=-1), 17))

    def test_group_consensus_requires_complete_unique_grid(self):
        def grids(output, count_ptr):
            count = C.cast(count_ptr, C.POINTER(C.c_uint32))
            if output is None:
                count[0] = 1
            else:
                grid = output[0]
                self.assertEqual(grid.version, (2 << 16) + 1832)
                grid.rows, grid.columns, grid.count = 1, 3, 3
                for panel, identifier in zip(grid.displays, (17, 18, 19)):
                    panel.id = identifier
            return 0

        driver = SimpleNamespace(grids=grids, color=Mock())
        with patch.object(nvapi, '_driver', return_value=driver), patch.object(nvapi, '_output_range') as output_range:
            for tail, expected in (('limited', 'limited'), ('full', None), (None, None)):
                output_range.side_effect = lambda _, panel: {17: 'limited', 18: 'limited', 19: tail}[panel]
                self.assertEqual(nvapi.quantization_range(17, True, 3), expected)
            output_range.reset_mock()
            self.assertIsNone(nvapi.quantization_range(17, True, None))
            self.assertIsNone(nvapi.quantization_range(30, True, 3))
            output_range.assert_not_called()
