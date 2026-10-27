# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дверь записи настроек не теряет чужую правку (решение архитектора 27.10, вариант (а)): дверь читает файл, вписывает
значения и переименовывает временный файл поверх. Правка человека, сохранённая между чтением и переименованием, раньше
молча затиралась. Теперь перед переименованием дверь сверяет файл с прочитанным (содержимое и отпечаток); изменился —
перечитать и повторить; файл меняется снаружи непрерывно — честный отказ, файл не тронут дверью.

Окно воспроизводится детерминированно: подписка «перед асинхронным актом» правит настоящий файл ровно тогда, когда
дверь пишет временный.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.acts.model import ASYNC_ACT_RUN_BEFORE
from kernel.events import FORM_SYNC
from kernel.modules import ModuleSettingsError
from kernel.toml_file import TEMPORARY_SUFFIX
from tests._support import world
from tests._support.frames import as_module
from tests.contract.kernel.modules_manager.test_settings_live import LiveSettingsCase


class LostUpdateTest(LiveSettingsCase):
    def hand_edit_during_door_write(self, times):
        """На каждой из первых `times` записей временного файла дверью — правка человека в настоящем файле."""
        edits = []

        def handler(payload):
            if payload.arguments and str(payload.arguments[0]).endswith(TEMPORARY_SUFFIX) and len(edits) < times:
                text = world.read_text(self.path)
                number = len(edits) + 1
                world.write_text(self.path, text.replace('label = "demo"', f'label = "hand{number}"')
                                 .replace(f'label = "hand{number - 1}"', f'label = "hand{number}"'))
                edits.append(number)
            return None
        with as_module('tester'):
            self.kernel.events.kernel_subscribe_atomic(ASYNC_ACT_RUN_BEFORE, handler, FORM_SYNC)
        return edits

    async def test_hand_edit_in_the_window_survives(self):
        edits = self.hand_edit_during_door_write(1)
        await self.ctx.kernel_update_module_settings_async({('limits', 'max_items'): 19})
        self.assertEqual(edits, [1], 'правка человека попала ровно в окно двери')
        text = world.read_text(self.path)
        self.assertIn('max_items = 19', text, 'запись двери легла')
        self.assertIn('label = "hand1"', text, 'правка человека не затёрта')
        self.assertIn('# потолок', text, 'комментарии целы')

    async def test_file_changing_all_the_time_is_an_honest_refusal(self):
        self.hand_edit_during_door_write(1000)
        with self.assertRaises(ModuleSettingsError) as caught:
            await self.ctx.kernel_update_module_settings_async({('limits', 'max_items'): 19})
        self.assertIn('меняется', str(caught.exception))
        text = world.read_text(self.path)
        self.assertNotIn('max_items = 19', text, 'дверь файл не тронула')
        self.assertIn('label = "hand', text, 'последняя правка человека цела')
        self.assertFalse(world.exists(self.path + TEMPORARY_SUFFIX), 'временный файл убран')
