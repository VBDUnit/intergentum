# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль ролей на настоящих процессах (ТЗ 2.5 §2.9, §4 «Процессы»): родитель — ядро теста с набором «bootstrap +
фикстуры стендов + роли», ребёнок — процессная комната, вложенная в главную комнату родителя, с тем же набором.
`create_agent_room` с `isolation=process` — функция настройки и сборка набора исполняются в ребёнке его модулем ролей
и его файлами; `assign_role_interroom` / `revoke_role_interroom` до агента в мире ребёнка — запросами `roles.assign` /
`roles.revoke`. Проверка — вопросом миру ребёнка его же обработчиком (`roles.revoke` отвечает именем снятой роли).

Файл не называется `test_*`: его запускает отдельным интерпретатором обёртка `test_process_e2e.py` — копия пакета
`modules.roles` в процессе тестов одна, и быстрый стенд ролей её занимает своей копией.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
import os
import unittest

from kernel.entities.activity import AgentActivityParams
from kernel.entities.identifiers import AgentActivityId
from kernel.tools import OUTCOME_RESULT, OUTCOME_VOID
from tests._support import world
from tests.base import ROOT
from tests.e2e.basic_tools.scenario_interroom import InterroomProcessCase
from tests.stand.process_rooms._support import CHILD_DEADLINE, as_module, wait_until_async

ROLES_DIR = os.path.join(ROOT, 'modules', 'roles')
TABLE = {'roles': {'critical': True}}
WORKER = '''---
name: worker
titles:
  ru: Работник
  en: Worker
description:
  ru: Делает работу.
  en: Does the work.
---
You work on: {{task|nothing}}.
'''


class RolesProcessTest(InterroomProcessCase):
    COMPANION_DIR = ROLES_DIR
    TABLE = TABLE

    def prepare_set(self, modules):
        """Роль `worker` — в `.roles` копии модуля ролей: её видят и родитель, и ребёнок."""
        world.makedirs(os.path.join(modules, 'roles', '.roles'), exist_ok=True)
        world.write_text(os.path.join(modules, 'roles', '.roles', 'worker.md'), WORKER)

    async def call(self, kernel, emitter, name, arguments):
        """Тул от имени эмиттера → текст ответа; повтор той же роли — void: ответ кладёт тело (канон v26.69)."""
        activity_id = self.launch(kernel, emitter, name, arguments)
        await self.gone(kernel, activity_id)
        self.assertIn(self.outcomes[activity_id], ((OUTCOME_RESULT, None), (OUTCOME_VOID, None)),
                      self.last.get(activity_id))
        return self.last.get(activity_id, '')

    async def ask_child(self, kernel, room_id, kind, payload):
        with as_module('tester'):
            outcome = await kernel.channels.kernel_request_module_async(kind, payload, scope='world', target=room_id,
                                                                        deadline=CHILD_DEADLINE)
        return next(iter(outcome.replies.values()), None)

    async def wait_modules_of(self, kernel, room_id):
        """Модули ребёнка поднимаются позже канала: ждём обработчик ролей пробным запросом с id настоящей формы."""
        probe = {'target': AgentActivityId.generate().value}

        async def ready():
            if kernel.rooms.channel_of(room_id) is None or kernel.rooms.channel_of(room_id).peer_identity is None:
                return False
            return isinstance(await self.ask_child(kernel, room_id, 'roles.revoke', probe), dict)
        deadline = CHILD_DEADLINE
        while not await ready():
            deadline -= 0.25
            self.assertGreater(deadline, 0, 'модули ребёнка не поднялись')
            await asyncio.sleep(0.25)

    async def revoked_in_child(self, kernel, room_id, root_id):
        """Снять роль корневой ребёнка его же обработчиком → какую роль сняли ('' — роли не было)."""
        reply = await self.ask_child(kernel, room_id, 'roles.revoke', {'target': root_id.value})
        self.assertEqual(reply['found'], True, reply)
        return reply['role'] if reply['removed'] else ''

    async def test_create_agent_room_in_a_process_builds_the_set_in_the_child(self):
        kernel = await self.parent_kernel()
        sender = self.sender(kernel)
        room_id = self.launch(kernel, sender, 'create_agent_room',
                              (('role', 'worker'), ('task', 'fix it'), ('isolation', 'process')))
        await self.wait_shell_attached(kernel, room_id)
        await self.wait_modules_of(kernel, room_id)
        root_id = kernel.activities.kernel_get_activity_atomic(room_id).root_id
        removed = []

        async def set_in_child():
            removed.append(await self.revoked_in_child(kernel, room_id, root_id))
            return removed[-1] == 'worker'
        deadline = CHILD_DEADLINE
        while not await set_in_child():
            deadline -= 0.25
            self.assertGreater(deadline, 0, f'набор роли в ребёнке не появился: {removed[-5:]}')
            await asyncio.sleep(0.25)
        self.assertEqual(await self.revoked_in_child(kernel, room_id, root_id), '', 'второй раз снимать нечего')
        self.assertTrue(kernel.activities.kernel_activity_exists_atomic(room_id), 'комната живёт, пока жив корень')

    async def test_assign_and_revoke_interroom_reach_an_agent_in_a_process_room(self):
        kernel = await self.parent_kernel()
        sender = self.sender(kernel)
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_agent_room_atomic(sender, AgentActivityParams(), 'process')
        await self.wait_shell_attached(kernel, room_id)
        await self.wait_modules_of(kernel, room_id)
        root_id = kernel.activities.kernel_get_activity_atomic(room_id).root_id
        assigned = await self.call(kernel, sender, 'assign_role_interroom',
                                   (('target_activity_id', root_id.value), ('role', 'worker')))
        self.assertIn('worker', assigned)
        self.assertIn(root_id.value, assigned)
        again = await self.call(kernel, sender, 'assign_role_interroom',
                                (('target_activity_id', root_id.value), ('role', 'worker')))
        self.assertIn('already has the role worker', again, 'повтор той же роли — ничего не делать')
        revoked = await self.call(kernel, sender, 'revoke_role_interroom', (('target_activity_id', root_id.value),))
        self.assertIn('worker', revoked)
        self.assertEqual(await self.revoked_in_child(kernel, room_id, root_id), '', 'роль снята в мире ребёнка')
        nowhere = await self.call(kernel, sender, 'assign_role_interroom',
                                  (('target_activity_id', AgentActivityId.generate().value), ('role', 'worker')))
        self.assertIn('not found in any world', nowhere)
        self.assert_no_warnings(kernel, ('roles.convention',))   # роль сценария писана не под конвенцию — мягко


if __name__ == '__main__':
    unittest.main()
