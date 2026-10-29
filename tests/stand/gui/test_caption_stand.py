# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui: свой заголовок ноды (решение владельца 29.10). Глобальный ключ `gui.caption_override` пишет кто
угодно; бекенд gui рендерит шаблон шаблонизатором ядра и кладёт готовый текст полулокальной метой `gui.caption` (метка
исходного названия вместо `{{original}}`); смена — перерисовка, снятие — текст снят, кривой шаблон — оповещение и
текста нет; две правки подряд — в мете последний шаблон."""
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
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
