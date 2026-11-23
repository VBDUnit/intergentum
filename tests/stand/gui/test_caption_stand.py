# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui: свой заголовок ноды (решение владельца 29.10). Глобальный ключ `gui.caption_override` пишет кто
угодно; бекенд gui рендерит шаблон шаблонизатором ядра и кладёт готовый текст полулокальной метой `gui.caption` (метка
исходного названия вместо `{{original}}`); смена — перерисовка, снятие — текст снят, кривой шаблон — оповещение и
текста нет; две правки подряд — в мете последний шаблон."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from tests._support.settings import write_settings_async
from tests.stand.gui._support import MODULE, as_module
from tests.stand.gui.test_stream_stand import StreamCase

OVERRIDE = 'gui.caption_override'


class CaptionTest(StreamCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.agent_id = self.agent()
        self.activity = self.kernel.activities.kernel_find_activity_atomic(self.agent_id)
        from modules.gui.handlers import caption
        self.original = caption.ORIGINAL

    def put(self, value):
        with as_module('tester'):
            if value is None:
                self.activity.meta.try_delete(AREA_GLOBAL, OVERRIDE)
            else:
                self.activity.meta.set(AREA_GLOBAL, OVERRIDE, value)

    def caption(self):
        with as_module(MODULE):
            found, value = self.activity.meta.try_get(AREA_SEMILOCAL, 'gui.caption')
        return value if found else None

    async def test_template_is_rendered_once_with_the_original_mark(self):
        self.put('{{original}} 37k/192k')
        self.assertTrue(await self.wait_for(lambda: self.caption() is not None, 5), 'текст лёг в мету')
        self.assertEqual(self.caption(), f'{self.original} 37k/192k')
        self.put('фываф')
        self.assertTrue(await self.wait_for(lambda: self.caption() == 'фываф', 5), 'смена шаблона — перерисовка')
        self.put(None)
        self.assertTrue(await self.wait_for(lambda: self.caption() is None, 5), 'шаблон снят — текст снят')

    async def test_bad_template_is_reported_and_leaves_no_text(self):
        self.put('{{#if}}')
        self.assertTrue(await self.wait_for(
            lambda: self.notifications(self.kernel, code='gui.caption_template_invalid'), 5), 'оповещение')
        self.assertIsNone(self.caption())

    async def test_two_quick_edits_end_with_the_last_template(self):
        self.put('первый {{original}}')
        self.put('второй')
        self.assertTrue(await self.wait_for(lambda: self.caption() == 'второй', 5), 'последний шаблон побеждает')
        await self.wait_for(lambda: False, 0.3)
        self.assertEqual(self.caption(), 'второй', 'поздний рендер устаревшего шаблона ничего не пишет')

    async def test_other_meta_changes_do_not_touch_the_caption(self):
        with as_module('tester'):
            self.activity.meta.set(AREA_GLOBAL, 'tester.counter', 1)
        await self.wait_for(lambda: False, 0.2)
        self.assertIsNone(self.caption())

    def function_title(self, activity_id):
        activity = self.kernel.activities.kernel_find_activity_atomic(activity_id)
        with as_module(MODULE):
            return activity.meta.try_get(AREA_SEMILOCAL, 'gui.function')[1]

    async def set_function_title(self, caller_id, title):
        await self.run_tool(self.kernel, caller_id, 'set_my_name', (('text', title),))

    async def test_function_title_updates_the_calling_agent_or_tool(self):
        activity_id = self.agent_id
        for caller_id, title in [(activity_id, 'Ж' * 30), (self.activity_id, 'Проверка расчётов')]:
            await self.set_function_title(caller_id, title)
            self.assertEqual(self.function_title(caller_id), title)
        self.assertIsNone(self.function_title(self.root), 'должность пишется эмиттеру, а не предку')
        await self.set_function_title(activity_id, 'Ж' * 29)
        self.assertEqual(self.function_title(activity_id), 'Ж' * 29)
        await self.set_function_title(activity_id, 'Ж' * 31)
        await self.set_function_title(activity_id, ' ')
        self.assertEqual(self.function_title(activity_id), 'Ж' * 29)

    async def test_pending_function_title_call_resumes_after_loading(self):
        title = 'Редактор после загрузки'
        self.launch(self.kernel, self.agent_id, 'set_my_name', (('text', title),))
        frame = self.snapshot_i(self.kernel)
        self.assertIsNone(self.function_title(self.agent_id), 'снимок снят до старта тела')
        outcome = await self.load_world(self.kernel, frame)
        self.assertEqual(outcome.bodies, 2, 'восстановлены интерфейс и незавершённый вызов тула')
        self.assertTrue(await self.wait_for(lambda: self.function_title(self.agent_id) == title, 5))

    async def test_worker_tool_description_and_validation_use_the_live_limit(self):
        async def worker_messages():
            with as_module(MODULE):
                messages = await self.state.CTX.kernel_call_module_function_async('roles', 'roles_build', 'worker')
            return '\n'.join(chunk.text for message in messages for chunk in message.chunks_non_atomic())

        source = await worker_messages()
        self.assertIn('your first tool call is `set_my_name`', source)
        self.assertIn('The name must not exceed 30 characters', source)
        self.assertIn('in one or two words', source)
        self.assertIsNone(self.state.CTX.kernel_find_tool_atomic('set_my_function', True))
        with as_module(MODULE):
            await self.state.CTX.kernel_call_module_function_async('roles', 'roles_set', self.agent_id, 'worker')
        title = 'Редактор сказок'
        call = self.kernel.kernel_generate_tool_call_text_atomic('set_my_name', (('text', title),))
        with as_module('tester'):
            self.kernel.activities.kernel_add_message_atomic(self.agent_id, Message((TextChunk(call),), author=self.agent_id))
        self.assertTrue(await self.wait_for(lambda: self.function_title(self.agent_id) == title, 5),
                        self.texts(self.kernel, self.agent_id)[-3:])

        await write_settings_async(self.kernel, MODULE, {('nodes', 'name_max_chars'): 4})
        self.assertTrue(await self.wait_for(lambda: self.state.SETTINGS.nodes.name_max_chars == 4, 5))
        self.assertIn('The name must not exceed 4 characters', await worker_messages())
        await self.set_function_title(self.agent_id, '🛠' * 4)
        await self.set_function_title(self.agent_id, '🛠' * 5)
        self.assertEqual(self.function_title(self.agent_id), '🛠' * 4)
