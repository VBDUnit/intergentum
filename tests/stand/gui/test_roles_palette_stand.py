# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui с настоящим модулем ролей: палитра «Роли» целиком — элементы, цели, бросок на агента (роль
агенту — вызов `assign_role_interroom` лентой GUI-активности) и на ноду GUI (новый агент в этой роли — `create_agent`).
Проверяется цепочка, а не функции по отдельности: вызовы печатает gui, права GUI-активности сверяет распознаватель."""
from tests.stand.gui._support import as_module
from tests.stand.gui.test_actions_stand import ActionsCase

ROLES = 'roles'
ROLE = 'concierge'


class RolesPaletteTest(ActionsCase):
    def children_of(self, activity_id):
        """Агенты, рождённые активностью (тул `create_agent` — потомок GUI, агент — его потомок)."""
        with as_module('tester'):
            found = self.kernel.activities.kernel_get_descendants_atomic(activity_id)
        return [item for item in (getattr(x, 'id', x) for x in found) if item.value.startswith('agent_')]

    def role_of(self, agent_id):
        from modules.roles import install, state
        with as_module(ROLES):
            found = install.identify(state.CTX, agent_id)
        return found[0] if found else None

    async def test_items_and_targets(self):
        value = await self.done('palette_items', module=ROLES, palette=ROLES, language='en')
        ids = [item['id'] for item in value['items']]
        self.assertIn(ROLE, ids, 'роли с полок — элементами палитры')
        value = await self.done('palette_targets', module=ROLES, palette=ROLES, item=ROLE,
                                candidates=[self.agent_id.value, self.activity_id.value])
        self.assertEqual(sorted(value['allow']), sorted([self.agent_id.value, self.activity_id.value]),
                         'цели — агент и нода самой GUI')

    async def test_drop_on_agent_assigns_the_role(self):
        result = await self.result_of('palette_drop', module=ROLES, palette=ROLES, item=ROLE,
                                      activity=self.agent_id.value)
        self.assertEqual(result['status'], 'done', result)
        self.assertTrue(await self.wait_for(lambda: self.role_of(self.agent_id) == ROLE, 5), 'агент получил роль')

    async def test_drop_on_gui_creates_an_agent_in_the_role(self):
        before = set(self.children_of(self.activity_id))
        result = await self.result_of('palette_drop', module=ROLES, palette=ROLES, item=ROLE,
                                      activity=self.activity_id.value)
        self.assertEqual(result['status'], 'done', result)
        born = lambda: [a for a in self.children_of(self.activity_id) if a not in before]
        self.assertTrue(await self.wait_for(lambda: born(), 5), 'родился агент')
        self.assertTrue(await self.wait_for(lambda: self.role_of(born()[0]) == ROLE, 5), 'новый агент — в этой роли')
