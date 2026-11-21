# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Метрики и публичные события инференса на стенде (арх инференса §8а, §9; конвенция публичных событий 060):
`Averager` — канон агрегата; пять событий `_sync` в своих точках конвейера, порядок регистрации, изоляция упавшего
обработчика; банк метрик агента — последняя отправка, разрез (провайдер, модель), новизна префикса; паспорт
`inference.usage` с точностью каждой позиции; банк умирает с агентом."""
import math

from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.modules.model import FUNCTION_ATOMIC
from kernel.notifications import SEVERITY_WARNING
from tests.stand.inference._support import InferenceStandCase, MODULE, TESTER, as_module

EVENTS = ('before_send', 'after_send', 'before_receive', 'after_receive_completed', 'after_receive_interrupted')
ACCURACIES = ('exact', 'derived', 'estimated', 'absent')


class MetricsStandCase(InferenceStandCase):
    def call(self, function, *args):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_atomic(MODULE, function, *args)

    def record(self, *, events=EVENTS, into=None):
        """Подписать регистратор на события; запись — пары (событие, нагрузка)."""
        seen = [] if into is None else into
        for event in events:
            self.call(f'subscribe_{event}_event_sync', lambda payload, name=event: seen.append((name, payload)))
        return seen


class AveragerTest(MetricsStandCase):
    def averager(self, count):
        from modules.inference.metrics.averager import Averager
        return Averager(count)

    async def test_the_first_value_fills_the_whole_ring(self):
        ring = self.averager(4)
        ring.put_value(10)
        self.assertEqual((ring.get_median(), ring.get_avg(), ring.get_avg_avg_last()), (10, 10, 10))
        ring.put_value(20)
        self.assertEqual(ring.get_avg(), 12.5)
        self.assertEqual(ring.get_median(), 10)
        self.assertEqual(ring.get_avg_avg_last(), (12.5 + 20) / 2, 'гибрид истории и свежести')

    async def test_the_ring_wraps(self):
        ring = self.averager(2)
        for value in (1, 2, 3):
            ring.put_value(value)
        self.assertEqual(ring.get_avg(), 2.5)

    async def test_garbage_is_a_bug_and_fails_loudly(self):
        ring = self.averager(3)
        for garbage in (math.nan, math.inf, -math.inf):
            with self.assertRaises(ValueError):
                ring.put_value(garbage)

    async def test_a_copy_is_independent(self):
        ring = self.averager(2)
        ring.put_value(1)
        copy = ring.copy()
        copy.put_value(9)
        self.assertEqual(ring.get_avg(), 1)
        self.assertEqual(copy.get_avg(), 5)

    async def test_an_empty_ring_has_no_values(self):
        ring = self.averager(2)
        self.assertIsNone(ring.get_median())
        self.assertIsNone(ring.get_avg())


class SpeedHistoryTest(MetricsStandCase):
    async def test_visible_window_excludes_old_points_but_full_statistics_keep_them(self):
        from modules.inference.metrics.speed import _append, _chronological, _summarize
        ring = _append(((), 0), 1024, [(1.0, 1.0, 100)], 0.0, 'first', True)
        ring = _append(ring, 1024, [(float(n), 1.0, 4) for n in range(1, 129)], 1.0, 'second', True)
        samples = _chronological(ring)
        data = _summarize(samples, 64)
        self.assertEqual(data['points'], [(float(at), 4.0) for at in range(66, 130)])
        self.assertEqual(data['stats'], {'current': 4.0, 'average': 612 / 129, 'minimum': 4.0,
                                         'maximum': 100.0, 'median': 4.0})
        self.assertEqual(data['boundaries'], [], 'стык за пределами окна не отмечается')

    async def test_wrap_resize_and_retry_boundaries(self):
        from modules.inference.metrics.speed import _append, _chronological, _summarize
        ring = _append(((), 0), 3, [(1.0, 1.0, 99), (3.0, 2.0, 6)], 0.0, 'first', True)
        ring = _append(ring, 3, [(4.0, 4.0, 4)], 3.0, 'first', True)
        ring = _append(ring, 3, [(1.0, 1.0, 4)], 7.0, 'second', True)
        data = _summarize(_chronological(ring), 3)
        self.assertEqual(data['points'], [(3.0, 3.0), (7.0, 1.0), (8.0, 4.0)])
        self.assertEqual(data['breaks'], [1, 2])
        self.assertEqual(data['boundaries'], [2], 'продолжение того же сообщения не даёт новой отметки')
        self.assertEqual(data['stats']['average'], 14 / 7)
        ring = _append(ring, 4, [(2.0, 1.0, 2), (3.0, 1.0, 2)], 7.0, 'second', False)
        self.assertEqual([s[0] for s in _chronological(ring)], [7.0, 8.0, 9.0, 10.0])
        ring = _append(ring, 2, [(4.0, 1.0, 2)], 7.0, 'second', False)
        self.assertEqual([s[0] for s in _chronological(ring)], [10.0, 11.0])


class PublicEventsTest(MetricsStandCase):
    SCRIPT = ([{'content': 'ok'}, {'usage': {'input': 19, 'output': 5}}],)

    async def test_ten_functions_are_declared_atomic(self):
        with as_module(TESTER):
            declared = {info.name: info.function_class
                        for info in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        for event in EVENTS:
            for verb in ('subscribe', 'unsubscribe'):
                self.assertEqual(declared.get(f'{verb}_{event}_event_sync'), FUNCTION_ATOMIC, f'{verb} {event}')

    async def test_a_completed_generation_passes_four_points_in_order(self):
        seen = self.record()
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        await self.wait_for(lambda: len(seen) >= 4)
        self.assertEqual([name for name, _ in seen],
                         ['before_send', 'after_send', 'before_receive', 'after_receive_completed'])
        payloads = dict(seen)
        answer = self.answers(agent)[0]
        for name, payload in seen:
            self.assertEqual(payload['activity_id'], agent, name)
            self.assertEqual((payload['provider'], payload['model']), ('dummy', 'dummy-model'), name)
        tokens = payloads['before_send']['tokens']
        self.assertEqual(set(tokens), {'tools', 'system', 'messages', 'tool_results_share', 'accuracy'})
        self.assertEqual(tokens['accuracy'], 'estimated')
        self.assertGreater(tokens['messages'], 0)
        self.assertIn('novelty', payloads['before_send'])
        self.assertIn('sent_at', payloads['after_send'])
        self.assertEqual(payloads['before_receive']['message_id'], answer.id)
        self.assertGreaterEqual(payloads['before_receive']['ttft_ms'], 0)
        usage = payloads['after_receive_completed']['usage']
        self.assertEqual(usage['output'], {'value': 5, 'accuracy': 'exact'}, 'провайдер сказал — точно')
        self.assertEqual(usage['input'], {'value': 19, 'accuracy': 'exact'})
        self.assertEqual(usage['finish'], 'stop')
        self.assertEqual(payloads['after_receive_completed']['message_id'], answer.id)
        self.assert_no_warnings(self.kernel)

    async def test_a_failing_handler_is_isolated(self):
        def broken(payload):
            raise RuntimeError('subscriber bug')
        self.call('subscribe_before_send_event_sync', broken)
        seen = self.record(events=('before_send', 'after_receive_completed'))
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        await self.wait_for(lambda: len(seen) >= 2)
        self.assertEqual([name for name, _ in seen], ['before_send', 'after_receive_completed'],
                         'остальные подписчики событие получили, издатель не упал')
        failed = self.notifications(self.kernel, 'inference.public_event_handler_failed')
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0].severity, SEVERITY_WARNING)

    async def test_unsubscribe_answers_honestly(self):
        seen = []
        subscription = self.call('subscribe_before_send_event_sync', seen.append)
        self.assertIs(self.call('unsubscribe_before_send_event_sync', subscription), True)
        self.assertIs(self.call('unsubscribe_before_send_event_sync', subscription), False)
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        await self.quiet()
        self.assertEqual(seen, [])

    async def test_handlers_are_called_in_registration_order(self):
        order = []
        self.call('subscribe_before_send_event_sync', lambda payload: order.append('first'))
        self.call('subscribe_before_send_event_sync', lambda payload: order.append('second'))
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        self.assertEqual(order, ['first', 'second'])


class InterruptedStreamTest(MetricsStandCase):
    SCRIPT = ([{'content': 'half of it'}, {'fail': 'reset'}],)
    OVERRIDES = {('generation', 'retry_policy'): 'leave'}          # обрыв остаётся обрывом: без повтора

    async def test_an_interrupted_stream_reports_what_was_paid_for(self):
        seen = self.record()
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        await self.wait_for(lambda: any(name == 'after_receive_interrupted' for name, _ in seen))
        self.assertEqual([name for name, _ in seen],
                         ['before_send', 'after_send', 'before_receive', 'after_receive_interrupted'])
        payload = dict(seen)['after_receive_interrupted']
        self.assertEqual(payload['reason'], 'network')
        self.assertEqual(payload['usage']['output']['accuracy'], 'estimated', 'фолбэк — порционные инкременты')
        self.assertGreater(payload['usage']['output']['value'], 0)
        self.assertEqual(payload['usage']['input']['accuracy'], 'estimated', 'вход — по сборке')
        self.assertEqual(self.notifications(self.kernel, code='inference.usage_not_reported'), (),
                         'оборванный поток финала не дождался: о «не прислал учёт» говорить нельзя')
        meta = self.meta_of(self.answers(agent)[0])
        self.assertIs(meta.get('inference.interrupted'), True)


class UnreportedUsageTest(MetricsStandCase):
    """ТЗ «Порядок 04.11» §4: провайдер не прислал учёт входа — вход = сумма сборки при отправке, точность «оценка»,
    и WARNING `inference.usage_not_reported` раз на пару «провайдер, модель»."""
    SCRIPT = ([{'content': 'one'}, {'no_usage': True}], [{'content': 'two'}, {'no_usage': True}])

    async def test_the_input_is_estimated_from_the_build_with_one_warning(self):
        seen = self.record(events=('before_send', 'after_receive_completed'))
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        self.add(agent, 'again')
        await self.settle(agent)
        await self.wait_for(lambda: sum(name == 'after_receive_completed' for name, _ in seen) == 2)
        sends = [payload for name, payload in seen if name == 'before_send']
        usages = [payload['usage'] for name, payload in seen if name == 'after_receive_completed']
        for send, usage in zip(sends, usages):
            built = sum(send['tokens'][part] for part in ('tools', 'system', 'messages'))
            self.assertEqual(usage['input'], {'value': built, 'accuracy': 'estimated'})
        warnings = self.notifications(self.kernel, code='inference.usage_not_reported')
        self.assertEqual(len(warnings), 1, 'раз на пару «провайдер, модель»')


class ReportedUsageTest(MetricsStandCase):
    SCRIPT = ([{'content': 'one'}, {'usage': {'input': 1992, 'output': 9}}],)

    async def test_a_reported_input_is_exact_and_silent(self):
        seen = self.record(events=('after_receive_completed',))
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        await self.wait_for(lambda: seen)
        self.assertEqual(seen[0][1]['usage']['input'], {'value': 1992, 'accuracy': 'exact'})
        self.assertEqual(self.notifications(self.kernel, code='inference.usage_not_reported'), ())


class MetricsBankTest(MetricsStandCase):
    SCRIPT = ([{'content': 'ok'}],)

    async def test_no_bank_before_the_first_generation(self):
        agent = self.agent()
        self.assertEqual(self.call('inference_get_metrics', agent), {})

    async def test_the_bank_after_a_generation(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        await self.wait_for(lambda: self.call('inference_get_metrics', agent).get('slices'))
        metrics = self.call('inference_get_metrics', agent)
        self.assertEqual(metrics['last_send']['stamp'], 'dummy/dummy-model')
        self.assertTrue(metrics['last_send']['chunks'], 'ссылки на чанки последней отправки')
        self.assertEqual(set(metrics['last_build']), {'tools', 'system', 'messages', 'tool_results_share', 'accuracy'})
        stats = metrics['slices']['dummy/dummy-model']
        self.assertEqual(stats['generations'], 1)
        self.assertEqual(stats['interrupted'], 0)
        self.assertIsNotNone(stats['ttft_ms']['median'])
        self.assertEqual(metrics['active'], 'dummy/dummy-model')

    async def test_the_second_send_sees_the_old_prefix(self):
        seen = self.record(events=('before_send',))
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        self.add(agent, 'again')
        await self.settle(agent, 2)
        first, second = (payload['novelty'] for _, payload in seen)
        self.assertEqual(first['old'], 0, 'первая отправка — всё новое')
        self.assertIsNone(first['age_sec'])
        self.assertGreater(second['old'], 0)
        self.assertGreater(second['new'], 0)
        self.assertFalse(second['prefix_broken'])
        self.assertGreaterEqual(second['age_sec'], 0)

    async def test_an_edit_in_the_middle_breaks_the_prefix_visibly(self):
        seen = self.record(events=('before_send',))
        agent = self.agent()
        first = self.add(agent, 'secret')
        await self.settle(agent)
        with as_module(TESTER):
            self.acts.kernel_get_message_atomic(agent, first).meta.set(AREA_GLOBAL, 'inference.hidden', True)
        self.add(agent, 'again')
        await self.settle(agent, 2)
        novelty = seen[-1][1]['novelty']
        self.assertTrue(novelty['prefix_broken'], 'правка позиции K ломает хвост кеша')
        self.assertIsNotNone(novelty['broken_at'])
        self.assertGreater(novelty['lost_tokens'], 0, 'потеряно N кешированных токенов')

    async def test_the_usage_passport_marks_every_position(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        usage = self.meta_of(self.answers(agent)[0])['inference.usage']
        self.assertEqual((usage['provider'], usage['model'], usage['finish']), ('dummy', 'dummy-model', 'stop'))
        for position in ('input', 'cached_read', 'cache_write_5m', 'cache_write_1h', 'output', 'reasoning',
                         'ttft_ms', 'wall_ms', 'prompt_eval_ms', 'eval_ms', 'load_ms', 'speed_tps'):
            self.assertIn(usage[position]['accuracy'], ACCURACIES, position)
        self.assertEqual(usage['cached_read']['accuracy'], 'absent', 'absent ≠ 0')
        self.assertIsNone(usage['cached_read']['value'])
        self.assertEqual(usage['ttft_ms']['accuracy'], 'exact', 'замер свой — точный')

    async def test_the_bank_dies_with_the_agent(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        await self.wait_for(lambda: self.call('inference_get_metrics', agent))
        with as_module(TESTER):
            await self.acts.kernel_delete_activity_async(agent)
        self.assertEqual(self.call('inference_get_metrics', agent), {})

    async def test_provider_metrics(self):
        provider = self.call('inference_get_provider_metrics', 'DUMMY')
        self.assertEqual(provider['name'], 'dummy', 'имена провайдеров — без учёта регистра')
        self.assertIs(provider['cooling'], False)
        self.assertEqual(provider['rate_limits'], {})
        with self.assertRaises(ValueError):
            self.call('inference_get_provider_metrics', 'nobody')
