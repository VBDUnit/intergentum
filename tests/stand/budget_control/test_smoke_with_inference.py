# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Смоук: настоящий инференс (дамми-провайдер реально генерирует) + подсказки + бюджеты в одном мире. Проверяется
стык (ТЗ §2): генерация считается бюджетом по настоящим публичным событиям; напоминания ложатся под повод и не
порождают лишних генераций; ответ агента не становится поводом; служебные вставки модулей не цепляют друг друга.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import shutil

from kernel.entities.meta import AREA_GLOBAL
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.stand.inference._support import InferenceStandCase, TESTER, as_module, module_set

MODULE = 'inference'


def meta(message):
    return {key.name: value for key, value in message.meta}


class SmokeTest(InferenceStandCase):
    SCRIPT = ([{'content': 'ok'}],) * 10

    def load_modules(self):
        folder = self.tmp_dir('smoke-modules-')
        shutil.copytree(os.path.join(module_set(), MODULE), os.path.join(folder, MODULE))
        for name in ('hints', 'budget_control'):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        report = load_modules(self.kernel, folder, {MODULE: {'critical': True}, 'hints': {'critical': True},
                                                    'budget_control': {'critical': True}})
        self.load_report = report

    def feed(self, agent):
        return self.acts.kernel_get_feed_snapshot_non_atomic(agent).messages

    def spent(self, target):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_atomic('budget_control', 'budget_get_spent', target)

    async def test_generation_is_counted_and_reminders_do_not_add_generations(self):
        import importlib
        budget_state = importlib.import_module('modules.budget_control.state')
        agent = self.agent()
        await self.quiet()
        self.add(agent, 'hi')
        await self.settle(agent)
        await self.quiet()
        self.assertEqual(len(self.requests), 1, 'одна реплика — одна генерация')
        await self.wait_for(lambda: self.spent(agent)['total'].get('generations') == 1, 5)
        dummy = self.spent(agent)['providers']['dummy']
        self.assertGreater(dummy['tokens_out'], 0, 'выход посчитан по настоящему паспорту')
        self.assertNotIn('usd', dummy, 'дамми — локальный: денег нет')
        self.assertEqual(self.spent(self.room_id)['total']['generations'], 1, 'эскалация в комнату')

        # подсказка «каждый ответ» + исчерпанный бюджет с вероятностью 1: на следующую реплику — оба напоминания
        with as_module(TESTER):
            self.kernel.modules.kernel_call_module_function_non_atomic('hints', 'hints_add_declaration', agent,
                                                                       'Keep timecodes.', '1 messages')
        await self.quiet()
        room = self.acts.kernel_get_activity_atomic(self.room_id)
        with as_module(TESTER):
            room.meta.set(AREA_GLOBAL, 'budget.dummy.tokens', 1)
        budget_state.SETTINGS.reminders.probability_curve = [[0.0, 1.0], [100.0, 1.0]]
        self.add(agent, 'warm up')                       # агент отвечает раз после декларации: период «1 ответ» взведён
        await self.settle(agent, answers=2)
        await self.quiet()
        before = len(self.requests)
        occasion = self.add(agent, 'next')
        await self.settle(agent, answers=3)
        await self.quiet()
        self.assertEqual(len(self.requests), before + 1, 'напоминания не порождают лишних генераций')
        feed = self.feed(agent)
        index = [m.id for m in feed].index(occasion)
        after = feed[index + 1:]
        hints = [m for m in after if meta(m).get('hint') is True]
        budget = [m for m in after if 'budget_control.reminder' in meta(m)]
        self.assertEqual(len(hints), 1, 'подсказка — одна, без цепочки')
        self.assertEqual(len(budget), 1, 'напоминание бюджета — одно, без цепочки')
        request = self.request()['messages']
        joined = ' '.join(str(item.get('content')) for item in request)
        self.assertIn('Keep timecodes.', joined, 'напоминание попало в ту же сборку')
        self.assertEqual(self.notifications(self.kernel, severity='ERROR'), ())
