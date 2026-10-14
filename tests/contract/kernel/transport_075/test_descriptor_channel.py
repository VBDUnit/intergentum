# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11б §4.8: канал на сырых дескрипторах существует только для процесса без ядра — в процессе с менеджером
актов отказывает, ядра не импортирует; работу в процессе без ядра проверяет стенд."""
import ast
import os

from kernel.transport import ActsRequiredError, DescriptorChannel
from tests._support import world
from tests.contract.kernel.transport_075._support import TransportContractCase

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(world.abspath(__file__))))))
CHANNEL_MODULE = os.path.join(ROOT, 'kernel', 'transport', 'channel.py')
FORBIDDEN_IMPORTS = ('kernel.kernel', 'kernel.acts', 'kernel.system_acts')


class DescriptorChannelTest(TransportContractCase):
    def test_refused_where_acts_manager_is_alive(self):
        kernel = self.make_transport_kernel()
        self.assertTrue(kernel.is_started('acts'))
        read_end, write_end = world.pipe()
        self.addCleanup(lambda: (world.close_fd(read_end), world.close_fd(write_end)))
        with self.assertRaises(ActsRequiredError) as caught:
            DescriptorChannel(read_fd=read_end, write_fd=write_end)
        self.assertIn('акт', str(caught.exception))

    def test_channel_module_does_not_import_the_kernel(self):
        tree = ast.parse(world.read_bytes(CHANNEL_MODULE))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or '']
            else:
                continue
            for name in names:
                for forbidden in FORBIDDEN_IMPORTS:
                    self.assertFalse(name == forbidden or name.startswith(forbidden + '.'),
                                     f'channel.py импортирует {name}: канал на дескрипторах живёт и без ядра')
