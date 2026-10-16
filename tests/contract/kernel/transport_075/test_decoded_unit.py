# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15и §2.1 п.2: достройка единицы (`DecodedUnit.resolve_async`) исполняется один раз. Резолвер снимается до
первого `await`: повторный вызов после ошибки не повторяет ввод-вывод (второй копии тела в свой своп не будет), а
поднимает исход первого; удачный исход отдаётся тем же значением. Всё, что резолвер взял (недостроенный блок, окна
чтения и записи), отпускает сам менеджер блоков в своём `finally` — у единицы своего удержания нет."""
from kernel.serialization.structural import StructureError
from kernel.transport.protocol import KIND_MESSAGE, DecodedUnit
from tests.base import FmaosAsyncTestCase


class DecodedUnitResolveOnceTest(FmaosAsyncTestCase):
    async def test_failed_resolution_is_not_repeated_and_raises_the_same_outcome(self):
        calls = []

        async def resolver():
            calls.append(1)
            raise StructureError('тело не восстановилось')

        unit = DecodedUnit(KIND_MESSAGE, None, resolver=resolver)
        with self.assertRaises(StructureError):
            await unit.resolve_async()
        with self.assertRaises(StructureError) as again:
            await unit.resolve_async()
        self.assertIn('не восстановилось', str(again.exception))
        self.assertEqual(len(calls), 1, 'повтор не запускает достройку заново')
        self.assertFalse(unit.is_pending, 'неудачная достройка — не «в достройке»')

    async def test_resolved_value_is_returned_again_without_a_second_call(self):
        calls = []

        async def resolver():
            calls.append(1)
            return 'сообщение 1992'

        unit = DecodedUnit(KIND_MESSAGE, None, resolver=resolver)
        self.assertEqual(await unit.resolve_async(), 'сообщение 1992')
        self.assertEqual(await unit.resolve_async(), 'сообщение 1992')
        self.assertEqual(len(calls), 1)
        self.assertFalse(unit.is_pending)
