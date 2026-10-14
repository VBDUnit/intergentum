# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.12 §4 п.11: бюджет рендера («серотонин») — защита от бомб в недоверенных шаблонах (концепт 040
«Защищённая функция генерации текста по шаблону»; арх 040 §6.4; ТЗ §1 п.11; записка §4).

Точный учёт проверяется на шаблонах, стоимость которых посчитана вручную по формулам концепта: бюджет, равный
стоимости, — выгорание (серотонин должен остаться больше нуля), на единицу больше — проходит.

CANON-QUESTION: арх 040 §6.4 просит golden-тест «шаблон, проходящий при последовательном списании и падающий при
суммарном». Для положительных списаний это невозможно: итог после суммы и после последовательных вычитаний один,
а последовательная проверка лишь раньше ловит исчерпание. Наблюдаемая разница — место срыва и то, что операция,
на которую не хватило, не выполнена; это и проверяется ниже. Вопрос — в отчёт захода.
"""
import dataclasses

from kernel.render import DEFAULT, RenderBurnoutError
from tests._support import world
from tests.contract.kernel.text_render_and_fs._support import RenderContractCase, render


def budget(units):
    return dataclasses.replace(DEFAULT, serotonin=units)


class SerotoninTest(RenderContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel()

    def exact(self, template, data, cost, expected):
        with self.assertRaises(RenderBurnoutError, msg=f'{template!r} при бюджете {cost}'):
            render(self.kernel, template, data, budget(cost))
        self.assertEqual(render(self.kernel, template, data, budget(cost + 1)), expected)

    def test_plain_text(self):
        # старт: длина шаблона 2; текст «ab» на уровне 0: 1 + 2 (длина) = 3 → итого 5
        self.exact('ab', None, 5, 'ab')

    def test_if_on_level_one(self):
        # старт 18; вход в if: ⌈1.11⁰⌉ = 1; «ab» на уровне 1: 1 + 1 (уровень) + 2 (длина) + 1 ((длина−1)·уровень) = 5
        self.exact('{{#if x}}ab{{/if}}', {'x': True}, 24, 'ab')

    def test_each_iterations(self):
        # старт 22; вход в each: 1; однократно 1000·0 и за итерацию 20·0 — нули не списываются;
        # «a» на уровне 1 на каждой из двух итераций: 1 + 1 + 1 = 3 → итого 22 + 1 + 6 = 29
        self.exact('{{#each xs}}a{{/each}}', {'xs': [1, 2]}, 29, 'aa')

    def test_empty_value_still_costs(self):
        # старт 5 («{{x}}»); значение «» на уровне 0: только 1 → итого 6
        self.exact('{{x}}', {'x': ''}, 6, '')

    def test_huge_value_burns_out_before_being_copied(self):
        with self.assertRaises(RenderBurnoutError):
            render(self.kernel, '{{x}}', {'x': 'a' * 20_000_000})

    def test_nested_each_bomb_burns_out_quickly_with_a_position(self):
        template = '{{#each a}}{{#each ../a}}{{#each ../../a}}x{{/each}}{{/each}}{{/each}}'
        started = world.monotonic()
        with self.assertRaises(RenderBurnoutError) as caught:
            render(self.kernel, template, {'a': list(range(1000))})
        self.assertLess(world.monotonic() - started, 30.0)
        self.assertEqual(caught.exception.line, 1)
        self.assertIsInstance(caught.exception.column, int)

    def test_budget_must_be_positive(self):
        with self.assertRaises(ValueError):
            budget(0)
