# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Аватары MCP в эмерджентной механике вызова (концепт 110 §1–§2; ТЗ модуля mcp_tools §5, Р13): ядро + инференс
(дамми по сценарию) + распознаватель + пересылка + базовые тулы + роли + `mcp_tools` с эталонным сервером stdio.
Права на аватары даёт тестовая роль (модуль MCP прав не выдаёт); модель пишет вызов текстом, распознаватель ставит
слот и запускает аватар, аватар зовёт сервер, пересылка кладёт ответ в слот, генерация идёт дальше. Метки потоков
из меты регистрации аватара: вызов — `export = MCP.<тул>` (ставит распознаватель), ответ — `import = MCP.<тул>`
(ставит пересылка).

Файл не называется `test_*`: его запускает отдельным интерпретатором обёртка `test_avatars_e2e.py` — копии пакетов
модулей в процессе тестов одни, быстрые стенды их уже заняли.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import json
import os
import unittest

from tests._support import world
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.e2e.recognizer import scenario_role_traces, scenario_traces
from tests.e2e.recognizer.scenario_traces import TRACE_SECONDS, TracesCase
from tests.stand.inference._support import InferenceStandCase, as_module
from tests.stand.mcp_tools._support import server_entry

MCP = 'mcp_tools'
ROLES = 'roles'
TABLE = dict(scenario_role_traces.TABLE, **{MCP: {'critical': True}})
ROLE = """---
name: mcp_user
titles:
  ru: Пользователь MCP
  en: MCP user
description:
  ru: Зовёт тулы эталонного сервера MCP.
  en: Calls tools of the reference MCP server.
tools:
  - tool: echo
    arguments:
      text:
        constraint: |
          assert: const.true
  - tool: add
    arguments:
      a:
        constraint: |
          assert: const.true
      b:
        constraint: |
          assert: const.true
---
You call MCP tools.
"""
TRACE = {
    'task': 'посчитай через MCP',
    'script': [[{'content': 'tool: echo\ntext: привет'}], [{'content': 'tool: add\na: 2\nb: 40'}],
               [{'content': 'готово'}]],
    'feed_tail': ['task', 'call:echo', 'answer:echo:привет', 'call:add', 'answer:add:42', 'text:готово'],
}
_COPIED = []


def _module_set():
    """Набор трасс ролей и рядом — копия `mcp_tools` со своим `mcp.json` (один раз на процесс)."""
    folder = scenario_role_traces._module_set()
    if not _COPIED:
        target = os.path.join(folder, MCP)
        world.copy_tree(os.path.join(ROOT, 'modules', MCP), target, ignore=world.ignore_patterns('__pycache__', 'tests'))
        world.write_text(os.path.join(target, 'mcp.json'), json.dumps({'mcpServers': {'ref': server_entry()}}))
        _COPIED.append(folder)
    return folder


class McpAvatarTraceTest(TracesCase):
    async def asyncSetUp(self):
        self.trace = TRACE
        self.SCRIPT = tuple(tuple(step) for step in TRACE['script'])
        self.gate = []
        shelf = os.path.join(_module_set(), ROLES, '.roles')
        world.makedirs(shelf, exist_ok=True)
        for name in world.listdir(shelf):
            world.remove(os.path.join(shelf, name))
        world.write_text(os.path.join(shelf, 'mcp_user.md'), ROLE)
        await InferenceStandCase.asyncSetUp(self)          # тулы трасс не нужны: echo и add — аватары MCP
        # Штатная выгрузка в конце: модуль останавливает сервер (иначе процесс ждёт сборщика).
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async, 0)
        exists = self.kernel.tools.kernel_tool_exists_atomic
        self.assertTrue(await self.wait_for(lambda: exists('echo') and exists('add'), TRACE_SECONDS),
                        'аватары не появились')

    def load_modules(self):
        load_modules(self.kernel, _module_set(), TABLE)

    async def test_agent_calls_avatars_by_role_rights(self):
        with as_module('tester'):
            messages = list(await self.kernel.modules.kernel_call_module_function_async(
                ROLES, 'roles_build', 'mcp_user', {'task': TRACE['task']}))
        from kernel.entities.chunks import TextChunk
        from kernel.entities.message import Message
        messages.append(Message((TextChunk(TRACE['task']),), author=self.root))
        agent = self.agent(start_messages=tuple(messages))
        await self.settle(agent, answers=len(TRACE['script']), seconds=TRACE_SECONDS)
        tail = TRACE['feed_tail']
        ok = await self.wait_for(lambda: self.marks(agent)[-len(tail):] == tail, TRACE_SECONDS)
        self.assertTrue(ok, f'{self.marks(agent)} ≠ …{tail}')
        answers = {self.meta_of(m).get('recognizer.tool'): self.meta_of(m) for m in self.feed(agent)
                   if self.meta_of(m).get('answer') is True}
        self.assertEqual(answers['echo'].get('import'), ('MCP.echo',), 'метка ответа — по мете аватара, пересылкой')
        self.assertEqual(answers['add'].get('import'), ('MCP.add',))
        calls = {self.text_of(m).split('\n')[0][len('tool: '):]: self.meta_of(m) for m in self.feed(agent)
                 if m.author == agent and self.meta_of(m).get('type') != 'tool' and self.text_of(m).startswith('tool: ')}
        self.assertEqual(tuple(calls['echo'].get('export', ())), ('MCP.echo',), 'метка вызова — распознавателем')
        self.assertEqual(tuple(calls['add'].get('export', ())), ('MCP.add',))
        self.assert_no_warnings(self.kernel, ('roles.convention',))


if __name__ == '__main__':
    unittest.main()
