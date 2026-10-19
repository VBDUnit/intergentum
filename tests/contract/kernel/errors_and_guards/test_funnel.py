# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.16 §3 п.2 и п.4: воронка ошибок 080 §1 — виновник из контекста, критичность из табеля, счётчики,
оповещение, событие ДО действия политики, остановка с кодом 92; две двери по замку (вердикт 4); строка
диагностируемой ошибки (`general-coding` §4.6)."""
import asyncio

from kernel.errors import EXIT_CODE_ERROR_POLICY, ErrorAction, ErrorKind
from kernel.events import FORM_SYNC, SCOPE_UNDER_LOCK, EventPayload
from kernel.notifications import SEVERITY_CRITICAL, SEVERITY_ERROR
from tests._support.waiting import wait_until_async
from tests.contract.kernel.errors_and_guards._support import (ERROR_FREE, ERROR_UNDER, ErrorsAsyncContractCase,
                                                              ErrorsContractCase, as_module)
from tests.contract.sync._support import DEADLINE


def _broken():
    """Исключение с настоящей трассой: доклад берёт текст и класс из живого исключения."""
    try:
        raise ValueError('сломалось 1992')
    except ValueError as error:
        return error


class FunnelTest(ErrorsContractCase):
    def test_culprit_from_context_and_report_fields(self):
        kernel = self.make_errors_kernel(strict=False)
        with as_module('gadget'):
            report = kernel.errors.kernel_report_error_non_atomic(_broken(), ErrorKind.TOOL_BODY_ERROR)
        self.assertEqual(report.kind, ErrorKind.TOOL_BODY_ERROR)
        self.assertEqual(report.culprit, 'gadget')
        self.assertFalse(report.critical, 'модуль не в табеле — некритический (060)')
        self.assertEqual(report.action, ErrorAction.LOG)
        self.assertEqual(report.error_type, 'ValueError')
        self.assertEqual(report.error_text, 'сломалось 1992')
        self.assertTrue(report.context, 'тощий снимок контекста — имена кадров')
        self.assertTrue(all(isinstance(frame, str) for frame in report.context))
        self.assertTrue(kernel.is_alive())

    def test_explicit_culprit_wins_over_context(self):
        kernel = self.make_errors_kernel(strict=False)
        with as_module('caller'):
            report = kernel.errors.kernel_report_error_non_atomic(_broken(), ErrorKind.EFFECTOR_ERROR, culprit='owner',
                                                                  where='эффектор «analyzer_x»')
        self.assertEqual(report.culprit, 'owner')
        self.assertEqual(report.where, 'эффектор «analyzer_x»')

    def test_no_module_in_context_means_kernel_and_kernel_is_always_critical(self):
        kernel = self.make_errors_kernel(strict=False, error_policies={'kinds': {
            'internal_kernel_error': {'critical': 'log'}}})
        kernel.errors.set_owner_criticality_resolver(lambda owner: False)
        report = kernel.errors.kernel_report_error_non_atomic(_broken(), ErrorKind.INTERNAL_KERNEL_ERROR)
        self.assertEqual(report.culprit, 'kernel')
        self.assertTrue(report.critical, 'ядро — критический виновник всегда (080 §3)')

    def test_criticality_comes_from_the_resolver(self):
        kernel = self.make_errors_kernel(strict=False, error_policies={'kinds': {
            'act_error': {'critical': 'log', 'noncritical': 'log'}}})
        kernel.errors.set_owner_criticality_resolver(lambda owner: owner == 'engine')
        with as_module('engine'):
            report = kernel.errors.kernel_report_error_non_atomic(_broken(), ErrorKind.ACT_ERROR)
        self.assertTrue(report.critical)

    def test_unknown_kind_is_the_callers_error(self):
        kernel = self.make_errors_kernel(strict=False)
        with self.assertRaises((TypeError, ValueError)):
            kernel.errors.kernel_report_error_non_atomic(_broken(), 'other')

    def test_counters_by_culprit_and_kind(self):
        kernel = self.make_errors_kernel(strict=False)
        with as_module('gadget'):
            kernel.errors.kernel_report_error_non_atomic(_broken(), ErrorKind.TOOL_BODY_ERROR)
            kernel.errors.kernel_report_error_non_atomic(_broken(), ErrorKind.TOOL_BODY_ERROR)
            kernel.errors.kernel_report_error_non_atomic(_broken(), ErrorKind.ACT_ERROR)
        counters = kernel.errors.kernel_get_error_counters_atomic()
        self.assertEqual(counters[('gadget', ErrorKind.TOOL_BODY_ERROR)], 2)
        self.assertEqual(counters[('gadget', ErrorKind.ACT_ERROR)], 1)
        counters[('gadget', ErrorKind.ACT_ERROR)] = 99
        self.assertEqual(kernel.errors.kernel_get_error_counters_atomic()[('gadget', ErrorKind.ACT_ERROR)], 1,
                         'наружу — копия')

    def test_notification_is_error_with_the_diagnostic_line(self):
        kernel = self.make_errors_kernel(strict=False)
        with as_module('gadget'):
            report = kernel.errors.kernel_report_error_non_atomic(_broken(), ErrorKind.TOOL_BODY_ERROR,
                                                                  where='тул «gizmo»')
        loud = self.notifications(kernel, 'errors.reported', SEVERITY_ERROR)
        self.assertEqual(len(loud), 1)
        self.assertEqual(loud[0].payload['text'], report.describe())
        self.assertEqual(loud[0].payload['kind'], 'tool_body_error', 'поля доклада — для машин и кадров снимков')
        self.assertEqual(loud[0].source, 'gadget', 'источник оповещения — виновник')

    def test_diagnostic_line_format(self):
        """Класс ошибки + виновник с критичностью + где + класс и текст исключения + контекст (§4.6)."""
        kernel = self.make_errors_kernel(strict=False)
        with as_module('gadget'):
            report = kernel.errors.kernel_report_error_non_atomic(_broken(), ErrorKind.TOOL_BODY_ERROR,
                                                                  where='тул «gizmo»')
        line = report.describe()
        self.assertTrue(line.startswith('[tool_body_error] виновник «gadget» (некритический), где: тул «gizmo»: '
                                        'ValueError: сломалось 1992; контекст: '), line)
        self.assertIn('module_function(gadget)', line)

    def test_under_lock_door_emits_the_under_lock_event(self):
        kernel = self.make_errors_kernel(strict=False)
        kinds = []
        with as_module('probe'):
            kernel.events.kernel_subscribe_atomic(ERROR_UNDER, lambda p: kinds.append('under'), FORM_SYNC, 0)
            kernel.events.kernel_subscribe_atomic(ERROR_FREE, lambda p: kinds.append('free'), FORM_SYNC, 0)
        with as_module('gadget'):
            kernel.errors.kernel_report_error_atomic(_broken(), ErrorKind.EVENT_HANDLER_ERROR)
            kernel.errors.kernel_report_error_non_atomic(_broken(), ErrorKind.EVENT_HANDLER_ERROR)
        self.assertEqual(kinds, ['under', 'free'])

    def test_free_door_refuses_under_lock(self):
        """Дверь «вне замка» из-под замка — ошибка вызывающего с именем нужной двери (каталог событий, строки 26–27)."""
        kernel = self.make_errors_kernel(strict=True)
        kernel.events.kernel_register_event_kind_atomic('test_poked_atomic', 'тестовый тип', SCOPE_UNDER_LOCK)
        seen = []

        def free_door_under_lock(payload):
            try:
                kernel.errors.kernel_report_error_non_atomic(_broken(), ErrorKind.ACT_ERROR)
            except Exception as error:                      # ловим ровно для ассерта ниже
                seen.append(error)
        with as_module('probe'):
            kernel.events.kernel_subscribe_atomic('test_poked_atomic', free_door_under_lock, FORM_SYNC, 0)
        kernel.events.kernel_emit_atomic('test_poked_atomic', EventPayload())
        self.assertEqual(len(seen), 1)
        self.assertIn('kernel_report_error_atomic', str(seen[0]))


class PolicyActionTest(ErrorsAsyncContractCase):
    async def test_shutdown_action_stops_with_code_92_and_subscribers_see_it_first(self):
        kernel = self.make_errors_kernel(strict=False)
        alive_when_seen = []
        with as_module('probe'):
            kernel.events.kernel_subscribe_atomic(
                ERROR_FREE, lambda p: alive_when_seen.append(kernel.is_alive() and not kernel.is_shutting_down()),
                FORM_SYNC, 0)
        kernel.errors.set_owner_criticality_resolver(lambda owner: owner == 'engine')
        with as_module('engine'):
            report = kernel.errors.kernel_report_error_non_atomic(_broken(), ErrorKind.MODULE_STATE_ERROR)
        self.assertEqual(report.action, ErrorAction.SHUTDOWN)
        self.assertEqual(alive_when_seen, [True], 'событие — до действия политики (080 §5)')
        self.assertTrue(await wait_until_async(lambda: kernel.shutdown_completed.is_set(), DEADLINE))
        self.assertEqual(kernel.exit_code, EXIT_CODE_ERROR_POLICY)
        self.assertEqual(EXIT_CODE_ERROR_POLICY, 92)
        critical = [n for n in self.notifications(kernel, 'errors.reported') if n.severity == SEVERITY_CRITICAL]
        self.assertEqual(len(critical), 1, 'доклад, ведущий к остановке, — CRITICAL')

    async def test_log_action_keeps_the_system_alive(self):
        kernel = self.make_errors_kernel(strict=False)
        with as_module('gadget'):
            kernel.errors.kernel_report_error_non_atomic(_broken(), ErrorKind.TOOL_BODY_ERROR)
        await asyncio.sleep(0)
        self.assertTrue(kernel.is_alive())
        self.assertFalse(kernel.is_shutting_down())

    async def test_error_in_the_error_handler_is_reported_once_not_a_loop(self):
        """Синхронный подписчик «ошибка доложена» сам падает: его падение — обычный доклад `event_handler_error`, а
        повторно своё же событие он не получает (анти-эхо 050) — цикла нет, второго механизма тоже (080 §5)."""
        kernel = self.make_errors_kernel(strict=False)

        def falls(payload):
            raise RuntimeError('обработчик ошибок упал')
        with as_module('noisy'):
            kernel.events.kernel_subscribe_atomic(ERROR_FREE, falls, FORM_SYNC, 0)
        with as_module('gadget'):
            kernel.errors.kernel_report_error_non_atomic(_broken(), ErrorKind.TOOL_BODY_ERROR)
        handler_reports = self.reports_of(ErrorKind.EVENT_HANDLER_ERROR)
        self.assertEqual([r.culprit for r in handler_reports], ['noisy'])
        self.assertEqual(len(self.reports_of(ErrorKind.TOOL_BODY_ERROR)), 1)
        self.assertTrue(kernel.is_alive())
