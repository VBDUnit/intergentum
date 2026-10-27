# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Запрос сервера к модели — `sampling/createMessage` (концепт «Обратная связь»; ТЗ модуля М3) с настоящим модулем
инференса на дамми-провайдере: комната нулевого уровня с одним агентом без прав, лимит ответа — регулировкой
инференса, ответ — серверу, комната снесена; на паузе — честный отказ.

Файл не называется `test_*`: его запускает отдельным интерпретатором обёртка `test_sampling_stand.py` — копии пакетов
модулей в процессе тестов одни, стенд инференса уже занял свою.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import json
import os
import unittest

from tests._support import world
from tests.base import ROOT
from tests.stand.inference import _support as inference_stand
from tests.stand.inference._support import InferenceStandCase, as_module
from tests.stand.mcp_tools._support import server_entry

MCP = 'mcp_tools'
TABLE = {'inference': {'critical': True}, MCP: {'critical': True}}
SECONDS = 20.0
_COPIED = []


def _module_set():
    folder = inference_stand.module_set()
    if not _COPIED:
        target = os.path.join(folder, MCP)
        world.copy_tree(os.path.join(ROOT, 'modules', MCP), target, ignore=world.ignore_patterns('__pycache__', 'tests'))
        world.write_text(os.path.join(target, 'mcp.json'), json.dumps({'mcpServers': {'ref': server_entry()}}))
        _COPIED.append(folder)
    return folder


class SamplingTest(InferenceStandCase):
    SCRIPT = ([{'content': 'four'}],)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async, 0)
        exists = self.kernel.tools.kernel_tool_exists_atomic
        self.assertTrue(await self.wait_for(lambda: exists('sample'), SECONDS), 'аватары не появились')

    def load_modules(self):
        self.kernel.modules.kernel_load_modules_non_atomic(_module_set(), TABLE)

    async def run_sample(self, question):
        from kernel.entities.activity import ToolLaunchParams
        with as_module('tester'):
            tool_id = self.acts.kernel_create_tool_activity_atomic(
                self.root, ToolLaunchParams('sample', (('question', question),)))
        feeds = {}

        def grab(payload):
            if payload.activity_id == tool_id:
                feeds['feed'] = self.acts.kernel_get_feed_snapshot_non_atomic(tool_id).messages
        self.subscribe(self.kernel, 'before_kernel_delete_activity_atomic', grab, module=f'grab-{question}')
        done = await self.wait_for(lambda: not self.acts.kernel_activity_exists_atomic(tool_id), SECONDS)
        self.assertTrue(done)
        last = feeds['feed'][-1]
        return json.loads(''.join(chunk.text for chunk in last.chunks if hasattr(chunk, 'text')))

    async def test_sampling_room_answers_and_disappears(self):
        rooms = []
        self.subscribe(self.kernel, 'after_kernel_create_agent_room_atomic', lambda p: rooms.append(p),
                       module='rooms')
        answer = await self.run_sample('2+2?')
        self.assertEqual((answer['role'], answer['content'], answer['stopReason']),
                         ('assistant', {'type': 'text', 'text': 'four'}, 'endTurn'))
        self.assertEqual(answer['model'], 'dummy-model')
        self.assertEqual(len(rooms), 1, 'одна комната запроса')
        request = self.request()
        text = json.dumps(request, ensure_ascii=False)
        self.assertIn('2+2?', text)
        self.assertIn('Answer briefly.', text, 'системная подсказка сервера — в запросе')
        self.assertEqual(request.get('tools') or [], [], 'агенту запроса — ни одного тула')
        room_alive = self.acts.kernel_activity_exists_atomic
        self.assertTrue(await self.wait_for(lambda: not any(room_alive(r.activity_id) for r in rooms if
                                                            hasattr(r, 'activity_id')), SECONDS), 'комната снесена')


    async def test_paused_world_refuses_at_once(self):
        import importlib
        sampling = importlib.import_module('modules.mcp_tools.feedback.sampling')
        connection_module = importlib.import_module('modules.mcp_tools.servers.connection')
        jsonrpc = importlib.import_module('modules.mcp_tools.lib.mcpwire.jsonrpc')
        connection = importlib.import_module('modules.mcp_tools.state').MANAGER.record('ref').connection
        request = jsonrpc.Request('s1', 'sampling/createMessage', {
            'messages': [{'role': 'user', 'content': {'type': 'text', 'text': 'hi'}}]})
        self.kernel.globals.kernel_pause_world_atomic()
        try:
            with self.assertRaises(connection_module.RequestRefused) as caught:
                await sampling.on_create_message(connection, request)
        finally:
            self.kernel.globals.kernel_resume_world_atomic()
        self.assertEqual(caught.exception.code, -1)
        self.assertIn('паузе', caught.exception.message)
        self.assertEqual(len(self.requests), 0, 'модель не звали')


if __name__ == '__main__':
    unittest.main()
