# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.14 §4 п.6 (§1 п.4; записка §5): `stdio.self` — приватный акт ядра с явными дескрипторами; синхронные двойники
актов потоков для потоков канала."""
from kernel.acts import PRIVATE, SYNC
from kernel.acts.errors import ActNotRegisteredError
from kernel.acts.results import StdioHandles
from tests.contract.kernel.process_rooms._support import ChannelsContractCase, as_module

SYNC_TWINS = ('stdio.read.begin_sync', 'stdio.read.next_sync', 'stdio.read.finish_sync', 'stdio.write_sync')


class StdioActsTest(ChannelsContractCase):
    def test_stdio_self_is_private_to_the_kernel(self):
        kernel, _ = self.make_channels_kernel()
        act = kernel.acts.kernel_get_act_atomic('stdio.self')
        self.assertEqual(act.visibility, PRIVATE)
        with as_module('curious'):
            self.assertEqual(kernel.acts.kernel_find_acts_atomic('stdio.self*', max_results=10), ())
            with self.assertRaises(ActNotRegisteredError):
                kernel.acts.kernel_get_act_atomic('stdio.self')
            with self.assertRaises(ActNotRegisteredError):
                kernel.acts.kernel_shadow_act_atomic('stdio.self', lambda *a, **k: None)

    def test_stdio_self_takes_explicit_descriptors(self):
        kernel, _ = self.make_channels_kernel()
        handles = kernel.acts.kernel_get_act_atomic('stdio.self').run(0, 1, 2).value
        self.assertIsInstance(handles, StdioHandles)
        for talon in handles:
            kernel.acts.kernel_get_act_atomic('stdio.close').run(talon)

    def test_sync_twins_of_stream_acts_exist_and_are_public(self):
        kernel, _ = self.make_channels_kernel()
        with as_module('reader'):
            for name in SYNC_TWINS:
                act = kernel.acts.kernel_get_act_atomic(name)
                self.assertEqual(act.sync, SYNC, name)
