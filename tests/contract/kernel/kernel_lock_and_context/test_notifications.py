# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейты канона `KernelNotifications` и boot-лога (арх 040 §1.1; навык `kernel` §11; ТЗ §3 п.8)."""
from kernel.notifications import SEVERITIES
from tests.contract.kernel.kernel_lock_and_context._support import FlushCountingLog, KernelContractCase, settings


class NotificationsTest(KernelContractCase):
    def test_notify_writes_ring_and_bootlog_line_by_line_with_flush(self):
        log = FlushCountingLog()
        kernel = self.make_kernel(settings=settings(bootlog_whole_run=True), bootlog=log)
        flushes_before = log.flushes
        kernel.notifications.kernel_notify_atomic('INFO', 'kernel.test.hello', 'привет, мир')
        entry = kernel.notifications.ring_snapshot()[-1]
        self.assertEqual((entry.severity, entry.code, entry.payload), ('INFO', 'kernel.test.hello', 'привет, мир'))
        last = log.lines()[-1]
        for piece in ('INFO', 'kernel.test.hello', 'привет, мир'):
            self.assertIn(piece, last)
        self.assertEqual(log.flushes, flushes_before + 1, 'одна строка — один flush')

    def test_boot_milestones_and_boot_complete_close_the_stream_by_default(self):
        log = FlushCountingLog()
        kernel = self.make_kernel(bootlog=log)
        text = log.getvalue()
        for piece in ('создан lock', 'создан notifications', '_start lock', '_start notifications', 'boot complete'):
            self.assertIn(piece, text)
        self.assertTrue(log.closed, 'после «boot complete» поток закрыт по умолчанию')
        self.assertIsNone(kernel.bootlog)
        kernel.notifications.kernel_notify_atomic('INFO', 'kernel.test.after', 'после закрытия')   # не падает

    def test_whole_run_flag_keeps_the_stream_open(self):
        log = FlushCountingLog()
        kernel = self.make_kernel(settings=settings(bootlog_whole_run=True), bootlog=log)
        self.assertFalse(log.closed)
        self.assertIs(kernel.bootlog, log)
        kernel.shutdown()
        self.assertIn('shutdown', log.getvalue())

    def test_ring_is_bounded_and_severity_validated(self):
        kernel = self.make_kernel(settings=settings(notification_ring=3))
        for index in range(5):
            kernel.notifications.kernel_notify_atomic('DEBUG', 'kernel.test.n', index)
        self.assertEqual([e.payload for e in kernel.notifications.ring_snapshot()], [2, 3, 4])
        with self.assertRaises(ValueError):
            kernel.notifications.kernel_notify_atomic('LOUD', 'kernel.test.n', 1)
        with self.assertRaises(ValueError):
            kernel.notifications.kernel_notify_atomic('INFO', 'no_dot', 1)
        self.assertEqual(SEVERITIES, ('TRACE', 'DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'))

    def test_entry_carries_source_from_action_context(self):
        from kernel.action_context import ActionFrame, frame_scope
        kernel = self.make_kernel()
        with frame_scope(ActionFrame(kind='tool_body', module='files', activity=None, room=None, entity='read_file')):
            kernel.notifications.kernel_notify_atomic('WARNING', 'files.disk_quota_exceeded', 'квота')
        self.assertEqual(kernel.notifications.ring_snapshot()[-1].source, 'files')
