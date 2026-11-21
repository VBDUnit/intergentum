# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Принятые настройки, каталог аватаров и декларация прав двух серверов."""
from pathlib import Path
import sys

from tests.stand.mcp_tools._support import MODULE, McpStandCase, as_module

FIXTURE = Path(__file__).with_name('fixtures') / 'arithmetic_server.py'
ARGUMENT_RULES = {'left': {'constraint': 'assert: str.value_in\nvalues: ["9"]'},
                  'right': {'constraint': 'assert: str.value_in\nvalues: ["4"]'}}
DEFAULT_RULES = {name: {'constraint': 'assert: const.true\n'} for name in ARGUMENT_RULES}


def key(*parts):
    return '-'.join(part.encode().hex() for part in parts)


class PolicyTest(McpStandCase):
    WAIT_FOR = ('first_smoke_add', 'second_smoke_subtract')
    CURRENT = '[servers.first]\nprefix = "first_"\n[servers.second]\nprefix = "second_"\nmax_output_kib = "12"\n'

    def servers(self):
        return {server: {'command': sys.executable, 'args': [str(FIXTURE), self.log_path(server)]}
                for server in ('first', 'second')}

    async def public(self, function, *args):
        with as_module('test_probe'):
            return await self.kernel.modules.kernel_call_module_function_async(MODULE, function, *args)

    async def grants(self):
        result = await self.public('get_skill_body', 'mcp', ('grants',), self.root)
        return {item['tool']: item['arguments'] for item in result['grants']['tools']}

    async def apply(self, **changes):
        # Наблюдатель настроек асинхронен. Следующий read_skill должен видеть именно принятые значения.
        keys = {tuple(k.split('.')): v for k, v in changes.items()}
        await self.write_settings_async(keys)

        def accepted():
            with as_module('test_probe'):
                data = self.kernel.modules.kernel_get_module_settings_atomic(MODULE)
            for parts, value in keys.items():
                node = data
                for part in parts:
                    node = node.get(part, {})
                if node != value:
                    return False
            return True
        self.assertTrue(await self.wait_for(accepted, 10))

    async def test_catalog_is_complete_and_both_toggles_preserve_registration(self):
        catalog = await self.public('get_settings_catalog', 'mcp_servers')
        first = catalog['first']['children']['skill_tools']['rows']
        self.assertEqual([row['title'] for row in first],
                         ['first_smoke_add (smoke-add)', 'first_smoke_subtract (smoke-subtract)'])
        self.assertIsNone(first[0]['children']['skill_arguments']['rows'][0]['status'])
        names = ('first_smoke_add', 'first_smoke_subtract', 'second_smoke_add', 'second_smoke_subtract')
        self.assertEqual(await self.grants(), dict.fromkeys(names, DEFAULT_RULES))

        constraints = {key(server, tool, arg): spec for server in ('first', 'second')
                       for tool in ('smoke-add', 'smoke-subtract') for arg, spec in ARGUMENT_RULES.items()}
        await self.apply(skill_arguments=constraints)
        self.assertEqual(await self.grants(), dict.fromkeys(names, ARGUMENT_RULES))

        await self.apply(skill_tools={key('first', 'smoke-add'): {'included': False}},
                         **{'servers.second.include_in_skill': False})
        self.assertEqual(await self.grants(), {'first_smoke_subtract': ARGUMENT_RULES})
        await self.apply(**{'servers.second.include_in_skill': True})
        self.assertEqual(set(await self.grants()), {'first_smoke_subtract', 'second_smoke_add', 'second_smoke_subtract'})
        self.assertIsNotNone(self.tool('first_smoke_add'), 'тул всё ещё зарегистрирован')

        invalid = key('second', 'smoke-subtract', 'left')
        constraints[invalid] = {'constraint': 'assert: ['}
        await self.apply(skill_arguments=constraints)
        self.assertEqual(set(await self.grants()), {'first_smoke_subtract', 'second_smoke_add'})

        constraints[invalid] = {'constraint': ''}
        await self.apply(skill_arguments=constraints)
        self.assertNotIn('second_smoke_subtract', await self.grants(), 'сохранённое пустое ограничение действует')
        constraints[invalid] = {'constraint': 'auto'}
        await self.apply(skill_arguments=constraints)
        self.assertEqual((await self.grants())['second_smoke_subtract'],
                         {**ARGUMENT_RULES, 'left': DEFAULT_RULES['left']})

    async def test_timeouts_and_output_thresholds_inherit_at_each_level(self):
        first = 'first_smoke_add'
        peer = 'first_smoke_subtract'
        unrelated = 'second_smoke_subtract'
        row = key('first', 'smoke-add')

        async def check(first_timeout, first_output, peer_timeout, peer_output):
            self.assertTrue(await self.wait_for(lambda: self.tool(first).default_timeout == first_timeout))
            self.assertEqual(self.tool(peer).default_timeout, peer_timeout)
            self.assertEqual(self.tool(unrelated).default_timeout, 60)
            catalog = await self.public('get_settings_catalog', 'mcp_servers')
            a, b = catalog['first']['children']['skill_tools']['rows']
            self.assertIn(f'{first_output} KiB', a['note']['en'])
            self.assertIn(f'{peer_output} KiB', b['note']['en'])
            self.assertIn('12 KiB', catalog['second']['note']['en'])

        await check(60, 16, 60, 16)
        await self.apply(**{'servers.first.timeout_sec': '75', 'servers.first.max_output_kib': '8'})
        await check(75, 8, 75, 8)
        await self.apply(skill_tools={row: {'timeout_sec': '0', 'max_output_kib': '24'}})
        await check(0, 24, 75, 8)
        await self.apply(skill_tools={row: {'timeout_sec': 'default', 'max_output_kib': 'default'}})
        await check(75, 8, 75, 8)
