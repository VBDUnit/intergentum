# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 1.15б п.9: оповещения — событие, не состояние: каждое оповещение интервала ровно в одном кадре (и в I, и
в P); больше размера кольца между кадрами — ни одно не потеряно; контекст без оповещений их не возит."""
from kernel.notifications import SEVERITY_INFO
from tests.contract.kernel.snapshots._support import SnapshotsContractCase, as_module, frame_records


class NotificationsInFramesTest(SnapshotsContractCase):
    def _codes(self, frame):
        return [r.fields[3] for r in self.records(frame, frame_records.LABEL_NOTIFICATION)]

    def _say(self, kernel, code, text='x'):
        with as_module('talker'):
            kernel.notifications.kernel_notify_atomic(SEVERITY_INFO, code, text)

    def test_each_notification_lands_in_exactly_one_frame(self):
        kernel = self.make_snapshot_kernel()
        self.room(kernel)
        context = self.context(kernel)
        self._say(kernel, 'talker.before_first')
        first = context.capture_frame()
        self.assertIn('talker.before_first', self._codes(first), 'у первого кадра интервал — с создания контекста')
        self._say(kernel, 'talker.one')
        self._say(kernel, 'talker.two')
        delta = context.try_capture_p_frame()
        self.assertEqual([c for c in self._codes(delta) if c.startswith('talker.')], ['talker.one', 'talker.two'])
        self.assertEqual([c for c in self._codes(context.capture_frame()) if c.startswith('talker.')], [])
        self._say(kernel, 'talker.three')
        tail, full = context.capture_i_frame()
        self.assertEqual([c for c in self._codes(tail) if c.startswith('talker.')], ['talker.three'])
        self.assertEqual([c for c in self._codes(full) if c.startswith('talker.')], [], 'не дублируется в I')
        record = [r for r in self.records(tail, frame_records.LABEL_NOTIFICATION) if r.fields[3] == 'talker.three'][0]
        self.assertEqual((record.fields[2], record.fields[4], record.fields[5]), (SEVERITY_INFO, 'talker', 'x'))

    def test_more_notifications_than_the_ring_holds_are_not_lost(self):
        kernel = self.make_snapshot_kernel(notification_ring=8)
        self.room(kernel)
        context = self.context(kernel)
        context.capture_frame()
        for index in range(40):
            self._say(kernel, f'talker.n{index}')
        codes = [c for c in self._codes(context.try_capture_p_frame()) if c.startswith('talker.n')]
        self.assertEqual(codes, [f'talker.n{index}' for index in range(40)])
        self.assertEqual(len(kernel.notifications.ring_snapshot()), 8, 'кольцо осталось кольцом')

    def test_context_without_notifications_does_not_carry_them(self):
        kernel = self.make_snapshot_kernel()
        self.room(kernel)
        context = self.context(kernel, notifications=False)
        self._say(kernel, 'talker.silent')
        self.assertEqual(self._codes(context.capture_frame()), [])
        self._say(kernel, 'talker.silent2')
        self.assertTrue(context.try_capture_p_frame().is_degenerate)


class ErrorReportsInFramesTest(SnapshotsContractCase):
    def test_reported_error_lands_in_the_frame_with_its_fields(self):
        """Доклад воронки (080; заход 1.16) едет в кадр полями, а не строкой: класс, виновник, критичность, где, класс и
        текст исключения, контекст, действие, трасса и строка для людей — читатель кадра разбирать текст не обязан."""
        from kernel.errors import ErrorKind
        kernel = self.make_snapshot_kernel(strict_errors=False)
        self.room(kernel)
        context = self.context(kernel)
        context.capture_frame()
        try:
            raise ValueError('ошибка в кадр 0x7c8')
        except ValueError as error:
            with as_module('talker'):
                report = kernel.errors.kernel_report_error_non_atomic(error, ErrorKind.TOOL_BODY_ERROR,
                                                                      where='тул «gizmo»')
        frame = context.try_capture_p_frame()
        # Поля переживают сериализацию 078: запись читается из байтов кадра стороной без ядра.
        records = [r for r in self.unpacked(frame, frame_records.LABEL_NOTIFICATION) if r.fields[3] == 'errors.reported']
        self.assertEqual(len(records), 1)
        payload = records[0].fields[5]
        self.assertEqual({key: payload[key] for key in ('kind', 'culprit', 'critical', 'where', 'error_type',
                                                         'error_text', 'action')},
                         {'kind': 'tool_body_error', 'culprit': 'talker', 'critical': False, 'where': 'тул «gizmo»',
                          'error_type': 'ValueError', 'error_text': 'ошибка в кадр 0x7c8', 'action': 'log'})
        self.assertEqual(payload['text'], report.describe())
        self.assertEqual(list(payload['context']), list(report.context))
        self.assertIn('Traceback', payload['trace'])
