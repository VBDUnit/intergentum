# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11б §4.8: канал на сырых дескрипторах существует только для процесса без ядра — в процессе с менеджером
актов отказывает, ядра не импортирует (правило линтера `kernelless_side_no_kernel`); работу в процессе без ядра проверяет стенд."""
from kernel.transport import ActsRequiredError, DescriptorChannel
from tests._support import world
from tests.contract.kernel.transport_075._support import TransportContractCase


class DescriptorChannelTest(TransportContractCase):
    def test_refused_where_acts_manager_is_alive(self):
        kernel = self.make_transport_kernel()
        self.assertTrue(kernel.is_started('acts'))
        read_end, write_end = world.pipe()
        self.addCleanup(lambda: (world.close_fd(read_end), world.close_fd(write_end)))
        with self.assertRaises(ActsRequiredError) as caught:
            DescriptorChannel(read_fd=read_end, write_fd=write_end)
        self.assertIn('акт', str(caught.exception))
