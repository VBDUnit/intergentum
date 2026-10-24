# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «сборка прав без установки» (решение архитектора 23.10 по письму GUI §3): публичная
функция `roles_build_rights(rights, strong)` превращает список прав в формате секции `tools:` файла роли в свободные
сообщения-права — правильный формат, описания тулов, ограничения прозой — и никуда их не ставит. Кладёт их в свою
ленту сам вызывающий (доверенный код инструментальной активности пишет себе права — 110 §4); тула раздачи прав нет.
Сильное право — без `extended_tool`, слабое — с ним; меты роли нет (права переживают смену роли)."""
from kernel.modules import FUNCTION_ASYNC
from tests.stand.roles._support import MODULE, RolesStandCase

READ = {'tool': 'shelf_read', 'arguments': {'path': {'constraint': 'assert: const.true\n'}}}


def text(message):
    return message.chunks_non_atomic()[0].text


def meta(message, key):
    found, value = message.meta.find_visible(key)
    return value if found else None


class BuildRightsTest(RolesStandCase):
    async def build(self, rights, strong=True):
        return await self.call_async('roles_build_rights', rights, strong)

    async def test_strong_rights(self):
        [message] = await self.build([READ])
        self.assertEqual(meta(message, 'type'), 'tool')
        self.assertIsNone(meta(message, 'extended_tool'))
        self.assertIsNone(meta(message, 'role_filepath'), 'не роль: переживает смену роли')
        document = self.kernel.kernel_parse_strict_yaml_non_atomic(text(message))[0]
        self.assertEqual(document['tool'], 'shelf_read')
        self.assertIn('Known files: 7', document['description'], 'описание с подстановкой владельца')

    async def test_weak_rights(self):
        [message] = await self.build([READ], False)
        self.assertIs(meta(message, 'extended_tool'), True)

    async def test_several_in_order(self):
        messages = await self.build([{'tool': 'shelf_plain'}, READ])
        self.assertEqual([self.kernel.kernel_parse_strict_yaml_non_atomic(text(item))[0]['tool'] for item in messages],
                         ['shelf_plain', 'shelf_read'])

    async def test_bad_right_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            await self.build([{'tool': 'shelf_read', 'description': 'mine'}])
        self.assertIn('description', str(caught.exception))
        with self.assertRaises(ValueError):
            await self.build({'tool': 'shelf_read'})

    async def test_unknown_tool_is_a_note(self):
        self.allow_loud('roles.unknown_tool_in_role')
        [message] = await self.build([{'tool': 'ghost'}])
        self.assertIn('ghost', text(message))

    async def test_registered_as_async(self):
        functions = {item.name: item for item in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        self.assertEqual(functions['roles_build_rights'].function_class, FUNCTION_ASYNC)
