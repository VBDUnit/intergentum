# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обратная связь серверов (концепт «Обратная связь»; ТЗ модуля М3): прогресс — сообщения в ленте вызова между
первым и последним, чужой токен отброшен; лимиты — сверх потолка уведомление отброшено с предупреждением, на
N-м превышении сервер остановлен; без модуля инференса возможность `sampling` не объявляется, и сервер получает
отказ. Запросы к модели с настоящим инференсом — `scenario_sampling.py`."""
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
