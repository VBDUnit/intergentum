# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.12 §4 п.1: рендер из атомарной операции ядра и из синхронного обработчика — гейт З-10
(`KernelGateError`), а не «не получилось» (арх 040 §6.4; навык `kernel-lock` §4; ТЗ §2.2 п.1)."""
from kernel.atomic import KernelGateError, atomic_operation, sync_handler_scope
from tests.contract.kernel.text_render_and_fs._support import (RenderAsyncContractCase, RenderContractCase, render,
                                                                render_async)


class _Operation:
    def __init__(self, kernel):
        self._kernel = kernel

    @atomic_operation('test.render_under_lock')
    def run_atomic(self, fn):
        return fn()


class RenderGateTest(RenderContractCase):
    def test_atomic_operation(self):
        kernel = self.make_render_kernel()
        with self.assertRaises(KernelGateError) as caught:
            _Operation(kernel).run_atomic(lambda: render(kernel, 'x'))
        self.assertIn('test.render_under_lock', str(caught.exception))

    def test_sync_handler(self):
        kernel = self.make_render_kernel()
        with sync_handler_scope('watcher.on_message'):
            with self.assertRaises(KernelGateError) as caught:
                render(kernel, 'x')
        self.assertIn('watcher.on_message', str(caught.exception))

    def test_outside_is_fine(self):
        self.assertEqual(render(self.make_render_kernel(), 'x'), 'x')


class RenderGateAsyncTest(RenderAsyncContractCase):
    async def test_async_render_in_sync_handler(self):
        kernel = self.make_render_kernel()
        with sync_handler_scope('watcher.on_message'):
            with self.assertRaises(KernelGateError):
                await render_async(kernel, 'x')
        self.assertEqual(await render_async(kernel, '{{a}}-{b|b}', {'a': 1}), '1-b')
