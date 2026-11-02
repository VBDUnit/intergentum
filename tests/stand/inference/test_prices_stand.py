# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Цены моделей (ТЗ семейств инференса, Э8; заявка модуля бюджетов 02.11 — «автоденьги»): поля `prices` карточки
(за 1 млн токенов: вход, выход, чтение кеша, запись кеша; валюта; дата цены) и записи оператора `[models.<имя>]`
(выше карточки — цены устаревают), выдача наружу публичной функцией `inference_get_model_prices` с источником.
Цена без валюты или даты, отрицательная — ошибка загрузки карточки с её номером, а не молчание."""
import importlib

from tests.stand.inference._support import InferenceStandCase, MODULE, TESTER, as_module

PRICED = {'match': ['*standprice-model*'], 'source': 'https://example.org/price-1992',
          'prices': {'input': 4.0, 'output': 20.0, 'cached_read': 0.2, 'cache_write': 5.0, 'currency': 'USD',
                     'date': '2026-09-05'}}


class PricesCase(InferenceStandCase):
    CARDS = (PRICED,)
    MODEL = 'standprice-model-905'

    def prices(self, provider='dummy', model=None):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_non_atomic(MODULE, 'inference_get_model_prices',
                                                                              provider, model)


class CardPricesTest(PricesCase):
    async def test_the_card_prices_come_out_with_their_source(self):
        self.assertEqual(self.prices(), {'input': 4.0, 'output': 20.0, 'cached_read': 0.2, 'cache_write': 5.0,
                                         'currency': 'USD', 'date': '2026-09-05',
                                         'source': 'https://example.org/price-1992'})

    async def test_a_model_without_prices_gives_none(self):
        self.assertIsNone(self.prices(model='dummy-unpriced'))

    async def test_an_unknown_provider_is_refused(self):
        with self.assertRaises(ValueError):
            self.prices(provider='no_such_provider')


class OperatorPricesTest(PricesCase):
    SETTINGS_TAIL = ('[models."standprice-model-905"]\n'
                     'prices = { input = 1.0, output = 2.0, currency = "EUR", date = "2026-11-02" }\n')

    async def test_the_operator_record_is_above_the_card(self):
        self.assertEqual(self.prices(), {'input': 1.0, 'output': 2.0, 'currency': 'EUR', 'date': '2026-11-02',
                                         'source': 'model'})


class BadPricesTest(InferenceStandCase):
    async def test_a_price_without_currency_or_date_or_negative_is_refused(self):
        knowledge = importlib.import_module('modules.inference.providers.knowledge')
        for prices in ({'input': 1.0, 'output': 2.0, 'date': '2026-11-02'},
                       {'input': 1.0, 'output': 2.0, 'currency': 'USD'},
                       {'input': -1.0, 'output': 2.0, 'currency': 'USD', 'date': '2026-11-02'},
                       {'input': 1.0, 'output': 2.0, 'currency': 'USD', 'date': '2026-11-02', 'bitcoin': 9.0}):
            with self.subTest(prices=prices), self.assertRaises(ValueError):
                knowledge.check_prices('карточка №1', prices)
