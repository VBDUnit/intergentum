# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui: кнопка «Стоп» поля ввода (решение владельца 12.11; `server/stop.py`) — команда
`stop_generation` зовёт `inference_abort_generation` по обязательной процедуре. Модуля инференса на стенде нет —
честный отказ `no_function`, без заплаток; активность вне зоны — отказ зоны. Сама остановка в любой фазе —
стенд инференса (`tests/stand/inference/test_stop_stand.py`)."""
from tests.stand.gui.test_actions_stand import ActionsCase


class StopTest(ActionsCase):
    async def test_without_inference_it_is_an_honest_refusal(self):
        self.assertFalse(self.kernel.modules.kernel_module_exists_atomic('inference'))
        status, reason, _text, _value = await self.intent('stop_generation', activity=self.agent_id.value)
        self.assertEqual((status, reason), ('refused', 'no_function'))

    async def test_unknown_activity_is_refused(self):
        status, reason, _text, _value = await self.intent('stop_generation', activity='agent_nope')
        self.assertEqual((status, reason), ('refused', 'activity_gone'))
