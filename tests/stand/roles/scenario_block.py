# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «Заблокировать все права» (решение владельца 30.10, письмо сессии gui 30.10): тул ролей
кладёт в ленту агента запрет-маску всех тулов (`tool: "*"`, `deny: true`, метка `tools_blocked`) и снимает её; признак
«заблокировано» — по ленте агента; пункт меню агента меняется от состояния: «Заблокировать» ↔ «Снять блокировку»;
действие — вызовом тула от имени человека (`action.run_tool_async`), право GUI-активности — `.gui/rights/roles.yaml`."""
import tomllib

from tests.stand.roles.scenario_gui import GuiCase

BLOCK = 'block_tools_interroom'
UNBLOCK = 'unblock_tools_interroom'


def meta(message):
    return {key.name: value for key, value in message.meta.pairs()}


class FakeAction:
    """Пульт человека: записывает вызовы тулов."""

    def __init__(self):
        self.calls = []

    async def run_tool_async(self, tool, args):
        self.calls.append((tool, dict(args)))
        return {'status': 'done', 'text': '', 'activity': None}


class BlockToolsTest(GuiCase):
    def blocks(self):
        return [message for _id, message in self.kernel.activities.kernel_find_messages_atomic(
            self.worker, 'tools_blocked', None, False)]

    async def test_block_puts_a_deny_of_all_tools_and_unblock_takes_it(self):
        first = await self.tool(self.root, BLOCK, (('target_activity_id', self.worker.value),))
        self.assertEqual(first.outcome, 'result', first.error_text)
        [message] = self.blocks()
        text = ''.join(chunk.text for chunk in message.chunks_non_atomic())
        self.assertEqual(self.kernel.kernel_parse_strict_yaml_non_atomic(text)[0], {'tool': '*', 'deny': True})
        self.assertEqual(meta(message).get('type'), 'tool')
        again = await self.tool(self.root, BLOCK, (('target_activity_id', self.worker.value),))
        self.assertEqual(len(self.blocks()), 1, 'повтор — ничего нового')
        self.assertIn('tool_noop', str(meta(again.message)))
        await self.tool(self.root, UNBLOCK, (('target_activity_id', self.worker.value),))
        self.assertEqual(self.blocks(), [])
        none = await self.tool(self.root, UNBLOCK, (('target_activity_id', self.worker.value),))
        self.assertIn('tool_noop', str(meta(none.message)))

    async def test_menu_changes_with_the_state(self):
        state = await self.call_async('gui_activity_menu_state', self.worker, ['block'], self.context)
        self.assertEqual(state, {'items': {'block': {'visible': True, 'enabled': True, 'note': None}}})
        await self.tool(self.root, BLOCK, (('target_activity_id', self.worker.value),))
        state = await self.call_async('gui_activity_menu_state', self.worker, ['block'], self.context)
        [item] = state['tree']
        self.assertEqual((item['id'], item['title']['ru']), ('unblock', 'Снять блокировку прав'))
        hidden = await self.call_async('gui_activity_menu_state', self.gui_id, ['block'], self.context)
        self.assertEqual(hidden['items']['block']['visible'], False, 'только агентам')

    async def test_click_calls_the_tool_on_behalf_of_the_person(self):
        from tests.stand.roles._support import TESTER, as_module
        action = FakeAction()
        for item in ('block', 'unblock'):
            with as_module(TESTER):
                answer = await self.kernel.modules.kernel_call_module_function_async(
                    'roles', 'gui_activity_menu_click', self.worker, item, self.context, action=action)
            self.assertIsNone(answer)
        self.assertEqual(action.calls, [(BLOCK, {'target_activity_id': self.worker.value}),
                                        (UNBLOCK, {'target_activity_id': self.worker.value})])

    async def test_menu_file_and_gui_rights(self):
        text = open(self.gui_file('activity_menu', 'rights.toml'), encoding='utf-8').read()
        [item] = tomllib.loads(text)['item']
        self.assertEqual((item['id'], item['for']), ('block', ['agent']))
        path = self.gui_file('rights', 'roles.yaml')
        rights = self.kernel.kernel_parse_strict_yaml_non_atomic(open(path, encoding='utf-8').read())[0]
        self.assertTrue({BLOCK, UNBLOCK} <= {right['tool'] for right in rights})
