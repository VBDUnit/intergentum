# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.14 §4 п.6 (записка §5): синхронные двойники актов потоков для потоков канала. Акта на собственные дескрипторы
процесса (`stdio.self`) нет: собственные байты процесса — параметр запуска ядра и домен `environment` (записка
`design_bootstrap_and_run.md` §2.1–§2.2)."""
from kernel.acts import SYNC
from kernel.acts.errors import ActNotRegisteredError
from tests.contract.kernel.process_rooms._support import ChannelsContractCase, as_module

SYNC_TWINS = ('stdio.read.begin_sync', 'stdio.read.next_sync', 'stdio.read.finish_sync', 'stdio.write_sync')


class StdioActsTest(ChannelsContractCase):
    def test_there_is_no_act_for_the_process_own_descriptors(self):
        kernel, _ = self.make_channels_kernel()
        with self.assertRaises(ActNotRegisteredError):
            kernel.acts.kernel_get_act_atomic('stdio.self')

    def test_sync_twins_of_stream_acts_exist_and_are_public(self):
        kernel, _ = self.make_channels_kernel()
        with as_module('reader'):
            for name in SYNC_TWINS:
                act = kernel.acts.kernel_get_act_atomic(name)
                self.assertEqual(act.sync, SYNC, name)
