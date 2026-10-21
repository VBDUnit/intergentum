# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сборка: порядок старта (`lock → acts → clock → notifications → events → blocks`), приватность `block.*`,
акт `sys.memory.info` (арх 040 §1.1; 041_builtin «block», «sys»; вердикт 1.6 п.11, п.3)."""
from kernel.acts import ActNotRegisteredError, KIND_ATOMIC, PRIVATE, PUBLIC
from tests.contract.kernel.block_manager._support import BlocksContractCase, as_module

#: Состав приватных актов домена `block` по каталогу 041_builtin и проекту (`design_block_manager.md` §3.10).
BLOCK_ACTS = ('block.stat', 'block.read.begin', 'block.read.next', 'block.read.finish', 'block.write.begin',
              'block.write.next', 'block.write.finish', 'block.warm', 'block.link', 'block.unlink', 'block.delete')
#: Домен наблюдения за файлами (бывший `block.watch.*`; решение архитектора 21.10) — тоже приватный, менеджер блоков им пользуется.
WATCH_ACTS = ('watch.begin', 'watch.add', 'watch.remove', 'watch.next', 'watch.finish')


class AssemblyTest(BlocksContractCase):
    def test_start_order_and_subsystem(self):
        from kernel.blocks import KernelBlockManager
        from kernel.kernel import Kernel
        self.assertEqual(tuple(name for name, _ in Kernel.SUBSYSTEMS)[:8],
                         ('lock', 'acts', 'clock', 'notifications', 'events', 'config', 'errors', 'blocks'))
        kernel = self.make_blocks_kernel()
        self.assertEqual(kernel.start_order(), ('lock', 'acts', 'notifications', 'events', 'blocks'))
        self.assertIsInstance(kernel.blocks, KernelBlockManager)
        self.assertIs(kernel.subsystem('blocks'), kernel.blocks)
        self.assert_no_warnings(kernel)

    def test_block_acts_are_private_and_invisible_to_modules(self):
        kernel = self.make_blocks_kernel()
        registered = {act.name: act for act in kernel.acts.kernel_get_acts_atomic()}
        for name in BLOCK_ACTS + WATCH_ACTS:
            self.assertIn(name, registered, name)
            self.assertEqual(registered[name].visibility, PRIVATE, name)
            self.assertTrue(registered[name].is_kernel_act, name)
        self.assertEqual(registered['block.stat'].kind, KIND_ATOMIC)
        with as_module('files'):
            self.assertFalse(kernel.acts.kernel_act_exists_atomic('block.stat'))
            self.assertEqual(kernel.acts.kernel_find_acts_atomic('block.*', max_results=100), ())
            self.assertEqual(kernel.acts.kernel_find_acts_atomic('watch.*', max_results=100), ())
            with self.assertRaises(ActNotRegisteredError):
                kernel.acts.kernel_get_act_atomic('block.read.begin')
        self.assert_no_warnings(kernel)

    def test_sys_memory_info_is_public_atomic_act(self):
        kernel = self.make_blocks_kernel()
        with as_module('files'):
            act = kernel.acts.kernel_get_act_atomic('sys.memory.info')
            total, available = act.run().value
        self.assertEqual((act.kind, act.visibility), (KIND_ATOMIC, PUBLIC))
        for value in (total, available):
            self.assertTrue(value is None or (isinstance(value, int) and value > 0), value)
        self.assertIsNotNone(total, 'объём ОЗУ машины неизвестен: на этой ОС акт обязан его знать')
        self.assert_no_warnings(kernel)

    def test_swap_disabled_is_a_warning_at_start(self):
        kernel = self.make_blocks_kernel(block_swap_dir=None)
        self.assertEqual(len(self.notifications(kernel, code='blocks.swap_disabled')), 1)
        self.assertFalse(kernel.blocks.kernel_get_swap_state_atomic().swap_enabled)
        self.assert_no_warnings(kernel, allowed=('blocks.swap_disabled',))
