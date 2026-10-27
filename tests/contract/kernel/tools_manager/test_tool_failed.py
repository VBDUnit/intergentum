# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Штатный отказ тела тула со своим кодом — `ToolFailedError` (решение архитектора 26.10, письмо сессии
`mcp_tools`): исход «ошибка», в ленту — текст тела как есть, в событие «завершила исполнение» — `error_code`,
оператору — оповещение с кодом и уровнем от имени модуля-владельца; доклада воронки `tool_body_error` нет. Код не с
именем владельца, уровень не из разрешённых, пустой текст — поломка тела: доклад, как у любого исключения."""
from kernel.tools import ToolFailedError
from tests.contract.kernel.tools_manager._support import TOOL_FINISHED, ToolsAsyncContractCase, keep


class ToolFailedTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.room_id, self.root = self.room(self.kernel)

    async def run_failing(self, error, module='mcp', name='failing'):
        async def body(**kwargs):
            raise error

        self.register(self.kernel, name, body, module=module)
        feeds = {}
        self.subscribe(self.kernel, TOOL_FINISHED, lambda p: keep(feeds, 'feed', self.texts(self.kernel, p.activity_id)),
                       module=f'feeds-{name}')
        payload = await self.run_tool(self.kernel, self.root, name)
        return payload, feeds['feed']

    async def test_failure_with_a_code_is_an_error_without_a_body_report(self):
        payload, feed = await self.run_failing(ToolFailedError('mcp.server_down', 'MCP server ref is down: exit 3'))
        self.assertEqual((payload.outcome, payload.error_code), ('error', 'mcp.server_down'))
        self.assertEqual(payload.error_text, 'MCP server ref is down: exit 3')
        self.assertEqual(feed[-1], 'MCP server ref is down: exit 3', 'текст тела — как есть, без обёртки банка')
        self.assertEqual(tuple(self.notifications(self.kernel, code='errors.reported')), (), 'не поломка — доклада нет')
        (note,) = self.notifications(self.kernel, code='mcp.server_down')
        self.assertEqual((note.severity, note.source), ('WARNING', 'mcp'))
        self.assertIn('failing', str(note.payload))
        self.assertNotIn('exit 3', str(note.payload), 'оператору — не содержимое вызова')

    async def test_severity_and_notice_are_the_tool_choice(self):
        await self.run_failing(ToolFailedError('mcp.quota', 'quota exceeded', severity='ERROR', notice='квота сервера'))
        (note,) = self.notifications(self.kernel, code='mcp.quota')
        self.assertEqual((note.severity, note.payload), ('ERROR', 'квота сервера'))

    async def test_other_outcomes_have_no_code(self):
        async def broken(**kwargs):
            raise ValueError('bug')

        self.register(self.kernel, 'broken', broken, module='mcp')
        payload = await self.run_tool(self.kernel, self.root, 'broken')
        self.assertEqual((payload.outcome, payload.error_code), ('error', None))

    async def test_malformed_failure_is_a_body_bug(self):
        cases = (ToolFailedError('files.server_down', 'x'), ToolFailedError('mcp.down', 'x', severity='CRITICAL'),
                 ToolFailedError('mcp.down', '  '), ToolFailedError('mcp', 'x'))
        for index, error in enumerate(cases, 1):
            with self.subTest(code=error.code, severity=error.severity):
                payload, feed = await self.run_failing(error, name=f'failing{index}')
                self.assertEqual((payload.outcome, payload.error_code), ('error', None))
                self.assertIn('ToolFailedError не по форме', payload.error_text)
                notes = self.notifications(self.kernel, code='errors.reported')
                self.assertEqual(len(notes), index)
                self.assertEqual(notes[-1].payload['kind'], 'tool_body_error')
        self.assertEqual(self.notifications(self.kernel, code='mcp.down'), (), 'отказ не по форме — без своего кода')
