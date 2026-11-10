# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""SafeShell 0.6.0 о машине не спрашивает (письмо автора 10.11): стиль путей и кодировки текста ОС говорит дверь
модуля — актами `sys.platform` и `sys.locale`. Без стиля от двери хост не создаётся вовсе.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import types

from kernel.acts import names as act_names
from tests.stand.safe_shell._support import MODULE, ShellStandCase


class _Act:
    def __init__(self, value):
        self.value = value

    def run(self, *args, **kwargs):
        return types.SimpleNamespace(value=self.value)


class MachineThroughTheDoorTest(ShellStandCase):
    def door_with(self, system, locale):
        """Дверь модуля, у которой акты машины отвечают заданным (остальное — настоящее)."""
        door = self.module_state.DOOR
        real = door._act
        answers = {act_names.PLATFORM_ACT_NAME: _Act(types.SimpleNamespace(system=system)),
                   act_names.LOCALE_ACT_NAME: _Act(locale)}
        door._act = lambda name: answers.get(name) or real(name)
        self.addCleanup(setattr, door, '_act', real)
        return door

    async def test_style_and_encodings_follow_the_machine_acts(self):
        door = self.door_with('Windows', 'ru_RU')
        self.assertIs(door.path_style(), True)
        self.assertEqual(tuple(door.os_text_encodings()), ('mbcs', 'oem'))
        door = self.door_with('Linux', 'ru_RU.KOI8-R@euro')
        self.assertIs(door.path_style(), False)
        self.assertEqual(tuple(door.os_text_encodings()), ('KOI8-R',))
        door = self.door_with('Linux', None)
        self.assertEqual(tuple(door.os_text_encodings()), ())

    async def test_the_module_host_takes_its_style_from_the_door(self):
        shell = importlib.import_module(f'modules.{MODULE}.shell')
        self.door_with('Windows', None)
        host = shell.open_host()
        self.assertTrue(host.style.windows)
        self.assertTrue(host.fold)                      # на Windows правила — без учёта регистра
        self.door_with('Linux', None)
        self.assertFalse(shell.open_host().style.windows)
