# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обратная связь серверов (концепт «Обратная связь»; ТЗ модуля М3): прогресс — сообщения в ленте вызова между
первым и последним, чужой токен отброшен; лимиты — сверх потолка уведомление отброшено с предупреждением, на
N-м превышении сервер остановлен; без модуля инференса возможность `sampling` не объявляется, и сервер получает
отказ. Запросы к модели с настоящим инференсом — `scenario_sampling.py`."""
import importlib
import json

from tests.stand.mcp_tools._support import McpStandCase, server_entry


class ProgressTest(McpStandCase):
    def servers(self):
        return {'ref': server_entry('--log', self.log_path())}

    async def test_progress_lands_in_the_call_feed(self):
        finished, texts, _ = await self.call('progress', steps='3')
        self.assertEqual(finished.outcome, 'result')
        self.assertEqual(texts[1:-1], ['Progress: 1 / 3: step 1', 'Progress: 2 / 3: step 2', 'Progress: 3 / 3: step 3'],
                         'между первым и последним; чужой токен отброшен')
        self.assertEqual(texts[-1], 'progressed')
        self.assert_no_warnings(self.kernel)

    async def test_no_sampling_without_inference(self):
        handshake = [m for m in self.received() if m.get('method') == 'initialize'][0]
        self.assertNotIn('sampling', handshake['params']['capabilities'])
        _, texts, _ = await self.call('sample', question='2+2?')
        self.assertEqual(json.loads(texts[-1])['error']['code'], -32601)


class LimitsTest(McpStandCase):
    OVERRIDES = {('limits', 'max_notifications_per_min'): 2, ('stdio', 'kill_grace_sec'): 1,
                 ('limits.overflow', 'kill_after'): 3}

    async def test_overflow_drops_and_finally_stops_the_server(self):
        finished, texts, _ = await self.call('progress', steps='2')
        self.assertEqual(len(texts), 4, 'два уведомления в потолке')
        finished, texts, _ = await self.call('progress', steps='3')
        warnings = [n for n in self.notifications(self.kernel) if n.code == 'mcp_tools.limits_exceeded']
        self.assertEqual(len(warnings), 1, 'предупреждение — раз в минуту на вид')
        self.assertEqual(len(texts), 2, 'сверх потолка уведомления отброшены')
        stopped = await self.wait_for(lambda: self.tool('echo') is not None and self._down())
        self.assertTrue(stopped, 'третье превышение — сервер остановлен')

    def _down(self):
        import importlib
        record = importlib.import_module('modules.mcp_tools.state').MANAGER.record('ref')
        return record.connection is None or not record.connection.alive()


class ServerLogTest(McpStandCase):
    """Журнал сервера (вопрос В4): после рукопожатия — `logging/setLevel` с уровнем настроек; строки журнала —
    оповещения ядра `mcp_tools.server_log` с уровнем строки; выключено — уровень не шлётся, оповещений нет."""

    def servers(self):
        return {'ref': server_entry('--log', self.log_path())}

    async def test_log_lines_become_notifications(self):
        from kernel.notifications import SEVERITY_ERROR
        levels = [m['params']['level'] for m in self.received() if m.get('method') == 'logging/setLevel']
        self.assertEqual(levels, ['warning'])
        finished, _, _ = await self.call('log', count='2', level='error')
        self.assertEqual(finished.outcome, 'result')
        ok = await self.wait_for(lambda: len(self.logs()) == 2)
        self.assertTrue(ok, self.logs())
        self.assertEqual({n.severity for n in self.logs()}, {SEVERITY_ERROR})
        self.assertIn("'ref' [ref]: log line 1", str(self.logs()[-1].payload))

    def logs(self):
        return [n for n in self.kernel.notifications.ring_snapshot() if n.code == 'mcp_tools.server_log']


class ServerLogOffTest(ServerLogTest):
    OVERRIDES = {('logging', 'forward'): False}

    async def test_log_lines_become_notifications(self):
        self.assertFalse([m for m in self.received() if m.get('method') == 'logging/setLevel'])
        await self.call('log', count='2', level='error')
        self.assertEqual(self.logs(), [])


class InhibitorTest(McpStandCase):
    """Логарифмический ингибитор (вопрос В3): сверх бесплатного числа уведомлений в минуту чтение канала ждёт паузу —
    вызов, за которым сервер шлёт поток журнала, заметно медленнее; выключен — пауз нет. Уведомления не теряются."""
    OVERRIDES = {('inhibitor', 'free_notifications_per_min'): 3, ('inhibitor', 'step_sec'): 0.5}
    COUNT = 7

    async def timed_log_call(self):
        import time
        started = time.monotonic()
        finished, texts, _ = await self.call('log', count=str(self.COUNT), level='warning')
        self.assertEqual(texts[-1], 'logged')
        return time.monotonic() - started

    def logs(self):
        return [n for n in self.kernel.notifications.ring_snapshot() if n.code == 'mcp_tools.server_log']

    async def test_pauses_grow_over_the_free_number(self):
        self.assertGreater(await self.timed_log_call(), 2.0)
        self.assertEqual(len(self.logs()), self.COUNT, 'уведомления дошли все, только позже')


class InhibitorOffTest(InhibitorTest):
    OVERRIDES = {**InhibitorTest.OVERRIDES, ('inhibitor', 'enabled'): False}

    async def test_pauses_grow_over_the_free_number(self):
        self.assertLess(await self.timed_log_call(), 1.5)
        self.assertEqual(len(self.logs()), self.COUNT)


class SamplingContentTest(McpStandCase):
    """Запрос сервера к модели с картинкой: текст — текстовым чанком, картинка — бинарным с подсказкой типа на своём
    месте; сверх лимита — заглушка и WARNING."""
    SERVERS = {}
    WAIT_FOR = ()
    PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='

    def parts(self):
        sampling = importlib.import_module('modules.mcp_tools.feedback.sampling')
        return sampling, sampling.prompt_parts({'systemPrompt': 'Be brief.', 'messages': [
            {'role': 'user', 'content': [{'type': 'text', 'text': 'What is on it?'},
                                         {'type': 'image', 'data': self.PNG, 'mimeType': 'image/png'}]},
            {'role': 'assistant', 'content': {'type': 'text', 'text': 'A dot.'}}]})

    async def test_image_becomes_a_binary_chunk(self):
        sampling, parts = self.parts()
        ctx = importlib.import_module('modules.mcp_tools.state').CTX
        chunks = sampling.prompt_chunks(ctx, 'ref', parts, 1 << 20)
        self.assertEqual(len(chunks), 3)
        self.assertEqual(chunks[0].text, 'System: Be brief.\nUser:\nWhat is on it?')
        self.assertFalse(hasattr(chunks[1], 'text'), 'картинка — бинарным чанком')
        self.assertIn('png', str(chunks[1].type_hint).lower())
        self.assertEqual(chunks[2].text, 'Assistant:\nA dot.')
        self.assertNotIn('png', sampling.prompt_text(parts).lower(), 'лимит длины — по тексту, без base64')
        self.assert_no_warnings(self.kernel)

    async def test_oversized_image_is_dropped(self):
        sampling, parts = self.parts()
        ctx = importlib.import_module('modules.mcp_tools.state').CTX
        chunks = sampling.prompt_chunks(ctx, 'ref', parts, 10)
        self.assertEqual(len(chunks), 1)
        self.assertIn('отброшено', chunks[0].text)
        self.assertIn('mcp_tools.binary_dropped', [n.code for n in self.kernel.notifications.ring_snapshot()])
