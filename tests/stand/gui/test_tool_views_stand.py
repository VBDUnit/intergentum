# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui: виды нод тулов (`.gui/tool_views/`, решение владельца 28.10) и тул `ask_user`.

Скан видов (маска только своих тулов; чужой тул под маской — вид негоден), реестр в `hello` с признаком «доверенный —
в странице» по `[views].trusted`, исходник `view.js` под токеном; `ask_user` — вопрос в своей ленте с метой `gui/ask`,
ответ человека — сообщением окна в ленту тула, ответ — в мету вопроса и агенту; не дождался — честный ответ."""
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.entities.activity import ToolLaunchParams
from tests.stand.gui._support import MODULE, PROBE, as_module
from tests.stand.gui.test_actions_stand import ActionsCase


class ToolViewsCase(ActionsCase):
    def launch(self, emitter_id, name, arguments):
        with as_module('tester'):
            return self.kernel.activities.kernel_create_tool_activity_atomic(emitter_id, ToolLaunchParams(name, arguments))

    def ask_meta(self, activity_id):
        for message in self.kernel.activities.kernel_get_feed_snapshot_non_atomic(activity_id).messages:
            for key, value in message.meta:
                if key.area == AREA_SEMILOCAL and key.owner == MODULE and key.name == 'gui.ask':
                    return value
        return None


class RegistryTest(ToolViewsCase):
    async def test_own_view_is_registered_native_and_foreign_mask_is_refused(self):
        views = {view.id: view for view in self.state.CONTRIBUTIONS.tool_views}
        self.assertIn(f'{MODULE}.ask_user', views)
        self.assertNotIn(f'{PROBE}.grabby', views, 'маска задела чужой тул — вида нет')
        self.assertTrue(self.notifications(self.kernel, code='gui.gui_file_invalid'))
        from modules.gui.server import tool_views
        entry = next(item for item in tool_views.registry_value() if item['id'] == f'{MODULE}.ask_user')
        self.assertEqual((entry['tools'], entry['native']), (['ask_user'], True), 'gui — в [views].trusted')
        self.state.SETTINGS.views.trusted = []
        try:
            entry = next(item for item in tool_views.registry_value() if item['id'] == f'{MODULE}.ask_user')
            self.assertFalse(entry['native'], 'не доверен — в песочнице')
        finally:
            self.state.SETTINGS.views.trusted = ['gui']

    async def test_source_is_served_under_the_token(self):
        response = await self.request('GET', f'/api/tool_view/{MODULE}.ask_user/source', {'X-Token': self.token})
        self.assertEqual(response.status, 200)
        self.assertIn(b'export function mount', response.body)
        missing = await self.request('GET', '/api/tool_view/nope.view/source', {'X-Token': self.token})
        self.assertEqual(missing.status, 404)
        anonymous = await self.request('GET', f'/api/tool_view/{MODULE}.ask_user/source', {})
        self.assertEqual(anonymous.status, 401)


class AskUserTest(ToolViewsCase):
    async def test_question_in_own_feed_and_the_answer_comes_from_the_window(self):
        tool = self.launch(self.agent_id, 'ask_user', (('question', 'Красить в синий?'), ('variants', 'да\nнет')))
        self.assertTrue(await self.wait_for(lambda: self.ask_meta(tool) is not None, 5), 'вопрос лёг в ленту тула')
        self.assertEqual(self.ask_meta(tool), {'question': 'Красить в синий?', 'variants': ['да', 'нет']})
        result = await self.result_of('send_message', activity=tool.value, chunks=[{'kind': 'text', 'text': 'да'}])
        self.assertEqual(result['status'], 'done', result)
        await self.wait_gone(self.kernel, tool)
        self.assertTrue(any(text.endswith('да') for text in self.texts_of(self.agent_id)), self.texts_of(self.agent_id))

    async def test_choice_encodings_reach_the_window_as_separate_buttons(self):
        for variants in ('["Да, так", "Нет"]', '("Да, так", "Нет")', '- Да, так\n- Нет',
                         'variants = ["Да, так", "Нет"]', 'options: ["Да, так", Нет]',
                         '<options><option>Да, так</option><option>Нет</option></options>'):
            with self.subTest(variants=variants):
                tool = self.launch(self.agent_id, 'ask_user', (('question', '?'), ('variants', variants)))
                self.assertTrue(await self.wait_for(lambda: self.ask_meta(tool) is not None, 5))
                self.assertEqual(self.ask_meta(tool)['variants'], ['Да, так', 'Нет'])
                result = await self.result_of('send_message', activity=tool.value,
                                              chunks=[{'kind': 'text', 'text': 'Свой ответ'}])
                self.assertEqual(result['status'], 'done')
                await self.wait_gone(self.kernel, tool)

    async def test_no_answer_is_an_honest_answer(self):
        self.state.SETTINGS.ask_user.timeout_s = 1
        try:
            tool = self.launch(self.agent_id, 'ask_user', (('question', 'Есть кто?'),))
            await self.wait_gone(self.kernel, tool)
        finally:
            self.state.SETTINGS.ask_user.timeout_s = 1800
        self.assertTrue(any('1' in text and ('не ответил' in text or 'did not answer' in text)
                            for text in self.texts_of(self.agent_id)), self.texts_of(self.agent_id))

    async def test_empty_question_is_refused(self):
        tool = self.launch(self.agent_id, 'ask_user', (('question', '  '),))
        await self.wait_gone(self.kernel, tool)
        self.assertIsNone(self.ask_meta(tool) if self.kernel.activities.kernel_activity_exists_atomic(tool) else None)


class AttentionTest(ToolViewsCase):
    def attention(self, activity_id):
        info = self.kernel.activities.kernel_find_activity_atomic(activity_id)
        found, value = info.meta.try_get(AREA_SEMILOCAL, 'gui.attention') if info is not None else (False, None)
        return value if found else None

    async def test_attention_is_meta_of_the_caller_and_off_removes_it(self):
        tool = self.launch(self.agent_id, 'set_attention', ())
        await self.wait_gone(self.kernel, tool)
        self.assertEqual(self.attention(self.agent_id), {'blink': True, 'icon': 'arrow'}, 'умолчания: мигать, стрелка')
        tool = self.launch(self.agent_id, 'set_attention', (('blink', 'false'), ('icon', 'question')))
        await self.wait_gone(self.kernel, tool)
        self.assertEqual(self.attention(self.agent_id), {'blink': False, 'icon': 'question'})
        tool = self.launch(self.agent_id, 'set_attention', (('blink', 'false'), ('icon', 'none')))
        await self.wait_gone(self.kernel, tool)
        self.assertIsNone(self.attention(self.agent_id), 'оба выключены — меты нет')

    def test_restore_from_snapshot_has_a_body_for_every_own_tool(self):
        """Ревизия головной 02.11: у каждого тула модуля есть тело воскрешения (set_attention — повтор, он идемпотентен)."""
        import collections
        import importlib
        restore = importlib.import_module('modules.gui.snapshot').tool_restore_body
        fake = collections.namedtuple('Fake', 'id tool_name arguments')
        for name in ('set_attention', 'ask_user', 'launch_gui'):
            self.assertTrue(callable(restore(None, fake(None, name, (('port', '1'),)), None, (), None)), name)
        with self.assertRaises(LookupError):
            restore(None, fake(None, 'nope', ()), None, (), None)

    async def test_bad_icon_is_refused(self):
        tool = self.launch(self.agent_id, 'set_attention', (('icon', 'star'),))
        await self.wait_gone(self.kernel, tool)
        self.assertIsNone(self.attention(self.agent_id))
        self.assertTrue(any('star' in text for text in self.texts_of(self.agent_id)))

    async def test_ask_user_asks_attention_to_its_own_node(self):
        tool = self.launch(self.agent_id, 'ask_user', (('question', 'Можно?'),))
        self.assertTrue(await self.wait_for(lambda: self.attention(tool) is not None, 5),
                        'право — через модуль ролей, вызов set_attention — лентой ask_user')
        self.assertEqual(self.attention(tool), {'blink': True, 'icon': 'question'})
        self.assertIsNotNone(self.ask_meta(tool))
        result = await self.result_of('send_message', activity=tool.value, chunks=[{'kind': 'text', 'text': 'можно'}])
        self.assertEqual(result['status'], 'done', result)
        await self.wait_gone(self.kernel, tool)
        self.assertTrue(any(text.endswith('можно') for text in self.texts_of(self.agent_id)), self.texts_of(self.agent_id))
