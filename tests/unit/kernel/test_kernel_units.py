# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Unit-тесты захода 1.3: настройки ядра, кадры контекста, boot-лог без потока, снимки, атомарная операция из корутины."""
import asyncio

from kernel.action_context import ActionFrame, current_frame, current_module, frame_scope
from kernel.bootlog import BootLogger
from kernel.settings import KernelSettings
from tests.contract.kernel.kernel_lock_and_context._support import KernelAsyncContractCase, KernelContractCase


class SettingsTest(KernelContractCase):
    def test_validation_and_immutability(self):
        for bad in (dict(lock_quantum=0), dict(long_hold_threshold=-1), dict(notification_ring=0)):
            with self.assertRaises(ValueError):
                KernelSettings(**bad)
        settings = KernelSettings()
        with self.assertRaises(AttributeError):
            settings.lock_quantum = 1
        self.assertIn('lock_quantum', repr(settings))


class FramesTest(KernelContractCase):
    def test_unknown_kind_and_helpers(self):
        with self.assertRaises(ValueError):
            ActionFrame(kind='wizard')
        self.assertIsNone(current_frame())
        self.assertIsNone(current_module())
        with frame_scope(ActionFrame(kind='act', module='files', entity='fs.file.read')):
            with frame_scope(ActionFrame(kind='atomic_operation', entity='x')):
                self.assertEqual(current_frame().kind, 'atomic_operation')
                self.assertEqual(current_module(), 'files')
        with self.assertRaises(TypeError):
            frame_scope('not a frame')


class BootLogTest(KernelContractCase):
    def test_no_path_is_silent(self):
        log = BootLogger(None)
        self.assertIsNone(log.path)
        log.write('kernel', 'INFO', 'kernel.boot', 'ничего')
        log.flush()
        log.close()
        with self.assertRaises(TypeError):
            BootLogger('')

    def test_kernel_snapshot(self):
        kernel = self.make_kernel()
        snapshot = kernel.debug_snapshot()
        self.assertTrue(snapshot['alive'])
        self.assertEqual(snapshot['phase'], 'running')
        self.assertIn('lock', snapshot['subsystems'])
        self.assertIsNone(kernel.lock.debug_snapshot()['operation'])


class CoroutineTest(KernelAsyncContractCase):
    async def test_atomic_operation_from_a_coroutine(self):
        kernel = self.make_kernel()
        entry = kernel.notifications.kernel_notify_atomic('INFO', 'kernel.test.coro', 'из корутины')
        self.assertEqual(entry.code, 'kernel.test.coro')
        self.assertEqual(kernel.kernel_get_action_context_atomic(), ())
        await asyncio.sleep(0)


class SubsystemPostfixGuardTest(KernelContractCase):
    def test_non_atomic_method_is_not_mistaken_for_atomic(self):
        """`_non_atomic` оканчивается на `_atomic`: сторож класса подсистемы не требует для неё декоратора."""
        from kernel.subsystem import KernelSubsystem

        class Fine(KernelSubsystem):
            def kernel_do_thing_non_atomic(self):
                return 'ok'

        self.assertEqual(Fine(None, 'fine').kernel_do_thing_non_atomic(), 'ok')
