# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui: названия ролей для подписи пачки роли в ленте (`role_titles`; решение владельца 02.11) — у
настоящего модуля ролей, обязательной процедурой."""
from tests.stand.gui.test_actions_stand import ActionsCase


class RoleTitlesTest(ActionsCase):
    async def test_titles_come_from_the_roles_module(self):
        titles = (await self.done('role_titles'))['titles']
        self.assertTrue(titles, 'у модуля ролей стенда роли есть')
        for name, bank in titles.items():
            self.assertIsInstance(name, str)
            self.assertTrue(bank.get('en') or bank.get('ru'), f'у роли {name} есть название')
