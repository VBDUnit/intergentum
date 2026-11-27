# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""GUI, замок и трасса работают одновременно с остановленной записью ошибки."""
import asyncio
import threading
from unittest.mock import patch

from kernel.events import FORM_SYNC
from kernel.errors import ERROR_REPORTED_NON_ATOMIC, ErrorKind
from tests._support.frames import as_module
from tests.contract.kernel.snapshots._support import frame_records
from tests.stand.gui.test_routes_stand import RoutesCase


class _BlockedSink:
    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()

    def write(self, text):
        self.entered.set()
        if not self.release.wait(5):
            raise TimeoutError('главный поток не освободил тестовый stderr')
        return len(text)

    def flush(self):
        pass


class BlockedStderrTest(RoutesCase):
    def make_snapshot_kernel(self, **overrides):
        self.sink = _BlockedSink()
        self.addCleanup(self.sink.release.set)
        with patch('sys.stderr', self.sink):
            return super().make_snapshot_kernel(**overrides)

    async def test_notification_reaches_frame_while_gui_answers(self):
        context = self.context(self.kernel)
        context.capture_frame()
        try:
            events = []
            with as_module('audit'):
                self.kernel.events.kernel_subscribe_atomic(ERROR_REPORTED_NON_ATOMIC,
                                                          lambda event: events.append(event.report), FORM_SYNC)
                report = self.kernel.errors.kernel_report_error_non_atomic(ValueError('ошибка'), ErrorKind.EFFECTOR_ERROR)
            self.assertEqual(events, [report])
            self.assertTrue(await self.wait_for(self.sink.entered.is_set))
            self.assertFalse(await asyncio.to_thread(self.kernel.globals.kernel_is_world_paused_atomic))
            response = await self.request('GET', '/')
            self.assertEqual(response.status, 200)
            matching = [n.payload for n in self.kernel.notifications.ring_snapshot() if n.code == 'errors.reported']
            self.assertIn(report.as_payload(), matching)
            records = self.unpacked(context.try_capture_p_frame(), frame_records.LABEL_NOTIFICATION)
            self.assertEqual([r.fields[5]['error_text'] for r in records if r.fields[3] == 'errors.reported'], ['ошибка'])
            self.assertEqual(self.kernel.stderr_writer.debug_snapshot()['lost'], 0)
        finally:
            self.sink.release.set()
