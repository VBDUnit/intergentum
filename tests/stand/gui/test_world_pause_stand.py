# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui: пауза мира из окна — `world_pause` / `world_resume` (арх gui §8б: прямые ядерные команды-функции,
работают и на паузе, идемпотентны). Флаг паузы окно видит в кадрах — глобальная `kernel_pause`."""
from tests.stand.gui._support import GuiStandCase, as_module
from tests.stand.gui.test_actions_stand import ActionsCase


class WorldPauseTest(ActionsCase):
    async def test_pause_and_resume_are_idempotent_functions(self):
        globals_ = self.kernel.globals
        self.assertEqual(await self.done('world_pause'), {'paused': True})
        self.assertTrue(globals_.kernel_is_world_paused_atomic())
        self.assertEqual(await self.done('world_pause'), {'paused': True}, 'повтор — то же состояние')
        self.assertEqual(await self.done('world_resume'), {'paused': False}, 'на паузе команда-функция работает')
        self.assertFalse(globals_.kernel_is_world_paused_atomic())
        self.assertEqual(await self.done('world_resume'), {'paused': False})


class LaunchOnPauseTest(GuiStandCase):
    """`launch_gui` — тул с флагом `pause_aware` (арх gui §8б, перечень `APPENDIX_pause_aware_tools.md`): мир на
    паузе — сервер всё равно поднимается, иначе снять паузу было бы нечем (окно — единственные руки оператора)."""

    async def test_server_starts_while_the_world_is_paused(self):
        with as_module('tester'):
            self.kernel.globals.kernel_pause_world_atomic()
        self.addCleanup(self._resume)
        activity_id, link = await self.gui_up()
        self.assertTrue(self.kernel.globals.kernel_is_world_paused_atomic(), 'пауза не снималась')
        self.assertIn('http', link)
        self.assertTrue(self.state.SERVERS.try_get(activity_id)[0])

    def _resume(self):
        with as_module('tester'):
            self.kernel.globals.kernel_resume_world_atomic()
