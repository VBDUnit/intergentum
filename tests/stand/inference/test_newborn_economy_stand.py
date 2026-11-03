# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Уровень экономии для новорождённых (ТЗ семейств инференса, Э8; заявка модуля бюджетов 02.11; решение владельца
(б)): публичная функция задаёт провайдеру уровень, который читает только рождение агента — новорождённому он пишется в
регулировку, живых агентов не задевает ни при каком запечатлении (смена сборки у живого — пересчёт кеша промпта).
Уровень ниже действующего у новорождённого не опускает (наследованное наказание родителя остаётся); `None` — снять."""
from tests.stand.inference._support import MODULE, TESTER, as_activity, as_module
from tests.stand.inference.test_adjust_stand import AdjustStandCase

ECONOMY = 'economy_level'


class NewbornEconomyTest(AdjustStandCase):
    def set_newborn(self, provider, level):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_atomic(MODULE, 'inference_set_newborn_economy',
                                                                          provider, level)

    def level(self, agent):
        return self.effective(agent)[ECONOMY]

    async def test_newborns_get_the_level_living_agents_do_not(self):
        living = self.agent()
        before = self.level(living)
        self.set_newborn('dummy', 3)
        born = self.agent()
        self.assertEqual(self.level(born), (3, 'agent'), 'новорождённому — в регулировку')
        self.assertEqual(self.level(living), before, 'живого не задевает')

    async def test_none_removes_the_level(self):
        self.set_newborn('dummy', 3)
        self.set_newborn('dummy', None)
        born = self.agent()
        self.assertNotEqual(self.level(born)[1], 'agent', 'надстройки нет — регулировка не пишется')

    async def test_a_higher_inherited_level_stays(self):
        parent = self.agent()
        self.adjust(parent, {ECONOMY: 4})
        self.set_newborn('dummy', 2)
        # ребёнок агента наследует его регулировку: ниже наследованного уровень новорождённого не опускает
        with as_activity(TESTER, parent, self.room_id):
            child = self.agent()
        self.assertEqual(self.level(child), (4, 'ancestor'))

    async def test_a_wrong_provider_or_level_is_refused(self):
        with self.assertRaises(ValueError):
            self.set_newborn('no_such_provider', 1)
        for level in (-1, 1.5, True, '2'):
            with self.subTest(level=level), self.assertRaises(ValueError):
                self.set_newborn('dummy', level)
