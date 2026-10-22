# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Умолчание необязательного аргумента тула (ТЗ `TZ_kernel_settings_live` К2; решение архитектора 21.10): умолчание
живёт в регистрации (`ToolArgument.default`) и видно в `ToolInfo` всем — распознаватель знает, что получит тело, если
агент аргумент не указал; подставляет его ядро — в запись активности, первое сообщение и тело.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.lib import strict_yaml
from kernel.tools import ToolArgument, ToolChanges, ToolRegistrationError
from tests.contract.kernel.tools_manager._support import A, ToolsAsyncContractCase, as_module


def D(name, default, kind='text', *, optional=True, secret=False):
    """Аргумент с умолчанием и описаниями на двух языках."""
    return ToolArgument(name, kind, {'ru': f'аргумент {name}', 'en': f'argument {name}'}, optional=optional,
                        secret=secret, default=default)


class DefaultGatesTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()

    def test_default_is_kept_in_tool_info(self):
        self.register(self.kernel, 'read_file', arguments=(A('path'), D('limit', '1992')))
        info = self.kernel.tools.kernel_get_tool_info_atomic('read_file')
        self.assertEqual([argument.default for argument in info.arguments], [None, '1992'])

    def test_default_only_for_an_optional_plain_text_argument(self):
        for bad in (D('limit', '5', optional=False), D('files', 'a.txt', 'chunks'), D('token', 'x', secret=True),
                    D('limit', 5)):
            with self.subTest(bad=bad), self.assertRaises(ToolRegistrationError):
                self.register(self.kernel, 'bad_tool', arguments=(bad,))

    def test_optional_without_default_is_legal(self):
        self.register(self.kernel, 'read_file', arguments=(A('path'), A('limit', optional=True)))
        self.assertIsNone(self.kernel.tools.kernel_get_tool_info_atomic('read_file').arguments[1].default)


class DefaultSubstitutionTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.room_id, self.root = self.room(self.kernel)
        self.seen = []

        async def body(**kwargs):
            self.seen.append(kwargs)
            return 'done'
        self.body = body
        self.register(self.kernel, 'read_file', body, (A('path'), D('limit', '1992'), A('mode', optional=True)))

    def first_text(self, activity_id):
        return self.kernel.activities.kernel_get_feed_snapshot_non_atomic(activity_id).messages[0].chunks[0].text

    async def test_missing_argument_gets_the_default_everywhere(self):
        activity_id = self.launch(self.kernel, self.root, 'read_file', (('path', 'a.txt'),))
        record = self.kernel.activities.kernel_get_activity_atomic(activity_id)
        self.assertEqual(dict(record.arguments), {'path': 'a.txt', 'limit': '1992'})
        document = strict_yaml.loads(self.first_text(activity_id))[0]
        self.assertEqual(sorted(document), ['limit', 'path'], 'первое сообщение несёт подставленное умолчание')
        self.assertEqual(str(document['limit']), '1992')
        await self.wait_gone(self.kernel, activity_id)
        self.assertEqual(self.seen, [{'path': 'a.txt', 'limit': '1992'}], 'необязательный без умолчания не приходит')

    async def test_given_value_is_not_replaced(self):
        activity_id = self.launch(self.kernel, self.root, 'read_file', (('path', 'a.txt'), ('LIMIT', '5')))
        await self.wait_gone(self.kernel, activity_id)
        self.assertEqual(self.seen, [{'path': 'a.txt', 'limit': '5'}])

    async def test_updated_default_applies_to_new_calls(self):
        with as_module('tester'):
            self.kernel.tools.kernel_update_tool_atomic('read_file', ToolChanges(
                arguments=(A('path'), D('limit', '905'), A('mode', optional=True))))
        activity_id = self.launch(self.kernel, self.root, 'read_file', (('path', 'a.txt'),))
        await self.wait_gone(self.kernel, activity_id)
        self.assertEqual(self.seen, [{'path': 'a.txt', 'limit': '905'}])

    def test_call_text_does_not_print_defaults(self):
        text = self.kernel.kernel_generate_tool_call_text_atomic('read_file', (('path', 'a.txt'),))
        self.assertNotIn('limit', text)


class RoomRootDefaultTest(ToolsAsyncContractCase):
    async def test_root_tool_of_a_room_gets_its_defaults(self):
        """Корень-тул комнаты рождается своей дорогой (`tool_room` с нагрузкой) — умолчания и у него."""
        from kernel.entities.activity import ToolLaunchParams
        kernel = self.make_tools_kernel()
        _room_id, root = self.room(kernel)
        seen = []

        async def body(**kwargs):
            seen.append(kwargs)
            return 'done'
        self.register(kernel, 'read_file', body, (A('path'), D('limit', '1992')))
        self.register_tool_room(kernel, 'tool_room')
        room_id = self.launch(kernel, root, 'tool_room', (('tool', ToolLaunchParams('read_file', (('path', 'a'),))),))
        await self.wait_gone(kernel, room_id)
        self.assertEqual(seen, [{'path': 'a', 'limit': '1992'}])
