# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.16 §3 п.1, граница «обработчик события» (080 §2 п.1–2; общее правило перехвата и строгий режим):
обычный режим — упавший синхронный обработчик «не ответил», событие идёт остальным, операция продолжается;
строгий — после доклада исключение летит эмитенту; асинхронный — доклад; каскад — `event_recursion`."""
from kernel.errors import ErrorKind
from kernel.events import FORM_ASYNC_TASK, FORM_SYNC, SCOPE_UNDER_LOCK, EventCascadeError, EventPayload, HandlerResult
from tests._support.waiting import wait_until_async
from tests.contract.kernel.errors_and_guards._support import ErrorsAsyncContractCase, ErrorsContractCase, as_module
from tests.contract.sync._support import DEADLINE

KIND = 'test_errors_poked_atomic'


def _falls(payload):
    raise KeyError('обработчик сломан')


class _EventsBase:
    def kernel_with_kind(self, strict):
        kernel = self.make_errors_kernel(strict=strict)
        for name in (KIND,):
            kernel.events.kernel_register_event_kind_atomic(name, f'тестовый тип {name}', SCOPE_UNDER_LOCK)
        return kernel

    def subscribe_as(self, kernel, module, handler, form=FORM_SYNC, priority=0, event=KIND):
        with as_module(module):
            return kernel.events.kernel_subscribe_atomic(event, handler, form, priority)


class SyncHandlerTest(_EventsBase, ErrorsContractCase):
    def test_normal_mode_handler_did_not_answer_and_others_still_get_the_event(self):
        kernel = self.kernel_with_kind(strict=False)
        later = []
        self.subscribe_as(kernel, 'broken', _falls, priority=10)
        self.subscribe_as(kernel, 'healthy', lambda payload: later.append(payload), priority=0)
        with as_module('emitter'):
            result = kernel.events.kernel_emit_atomic(KIND, EventPayload())
        self.assertEqual(len(later), 1, 'событие дошло до следующего подписчика')
        self.assertNotIn('broken', result.delivered, 'упавший обработчик «не ответил»')
        report = self.one_report(ErrorKind.EVENT_HANDLER_ERROR)
        self.assertEqual(report.culprit, 'broken')
        self.assertEqual(report.error_type, 'KeyError')
        self.assertIn(KIND, report.where)

    def test_strict_mode_rethrows_to_the_emitter_after_the_report(self):
        kernel = self.kernel_with_kind(strict=True)
        self.subscribe_as(kernel, 'broken', _falls)
        with as_module('emitter'), self.assertRaises(KeyError) as caught:
            kernel.events.kernel_emit_atomic(KIND, EventPayload())
        self.assertEqual(self.one_report(ErrorKind.EVENT_HANDLER_ERROR).culprit, 'broken')
        self.assertTrue(any('event_handler_error' in note for note in getattr(caught.exception, '__notes__', ())),
                        'исключение несёт строку доклада')

    def test_protocol_violation_is_the_handlers_error(self):
        """Неверный ответ обработчика (не `None` и не `HandlerResult`) — его поломка, не эмитента."""
        kernel = self.kernel_with_kind(strict=False)
        self.subscribe_as(kernel, 'liar', lambda payload: 'да')
        with as_module('emitter'):
            kernel.events.kernel_emit_atomic(KIND, EventPayload())
        report = self.one_report(ErrorKind.EVENT_HANDLER_ERROR)
        self.assertEqual(report.culprit, 'liar')

    def test_veto_of_a_broken_handler_does_not_count(self):
        """«Не ответил» — значит и вето нет: операция не может быть остановлена обработчиком, который упал."""
        kernel = self.kernel_with_kind(strict=False)

        def veto_then_fall(payload):
            HandlerResult(veto_reason='нет')
            raise RuntimeError('упал вместо ответа')
        self.subscribe_as(kernel, 'broken', veto_then_fall)
        with as_module('emitter'):
            result = kernel.events.kernel_emit_atomic(KIND, EventPayload())
        self.assertEqual(result.vetoes, ())

    def test_cascade_is_event_recursion_and_still_cut(self):
        """Двадцать модулей, каждый на событие отвечает тем же событием: анти-эхо не пускает модуль к себе же, но
        цепочка растёт через соседей — детектор рвёт её (эмитенту — `EventCascadeError` всегда), разрыв доложен
        классом `event_recursion` (080 §3, §5)."""
        kernel = self.kernel_with_kind(strict=False)

        def again_factory():
            def again(payload):
                kernel.events.kernel_emit_atomic(KIND, EventPayload())
            return again
        for index in range(20):
            self.subscribe_as(kernel, f'echo_{index}', again_factory())
        with as_module('emitter'), self.assertRaises(EventCascadeError):
            kernel.events.kernel_emit_atomic(KIND, EventPayload())
        self.assertTrue(self.reports_of(ErrorKind.EVENT_RECURSION))
        self.assertEqual(self.reports_of(ErrorKind.EVENT_HANDLER_ERROR), [], 'обрыв — не поломка обработчика')
        self.assertTrue(kernel.is_alive())


class AsyncHandlerTest(_EventsBase, ErrorsAsyncContractCase):
    async def test_async_handler_failure_is_reported_with_its_owner(self):
        kernel = self.kernel_with_kind(strict=True)

        async def falls(payload):
            raise LookupError('асинхронный обработчик сломан')
        self.subscribe_as(kernel, 'broken_async', falls, form=FORM_ASYNC_TASK)
        with as_module('emitter'):
            kernel.events.kernel_emit_atomic(KIND, EventPayload())
        self.assertTrue(await wait_until_async(lambda: self.reports_of(ErrorKind.EVENT_HANDLER_ERROR), DEADLINE))
        report = self.one_report(ErrorKind.EVENT_HANDLER_ERROR)
        self.assertEqual(report.culprit, 'broken_async')
        self.assertEqual(report.error_type, 'LookupError')
        self.assertEqual(self.notifications(kernel, 'events.handler_failed'), (), 'заглушка захода 4 снята')
