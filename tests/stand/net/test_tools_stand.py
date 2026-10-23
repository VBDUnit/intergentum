# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд тулов модуля `net` (арх net §7; ТЗ модуля net §6.6, §8): `check_port` — свободен / занят чужим / занят нашим
слушателем (чьим), порт не числом — отказ текстом; `get_net_status` — слушатели, владельцы, счётчики; паспорта
(группа, опциональность, внешнее взаимодействие, таймаут); пер-туловая тройка — рестарт; приватные акты не видны чужим."""
import importlib
import socket

from tests.stand.net._support import NetStandCase, as_module, free_port

BEFORE_DELETE = 'before_kernel_delete_activity_atomic'


class ToolsTest(NetStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.texts = importlib.import_module('modules.net.tools.diagnostics')     # тексты — на языке системы

    async def call(self, name, **arguments):
        """Вызвать тул модуля и вернуть текст его финального сообщения."""
        feeds = {}
        launched = []

        def grab(payload):
            if launched and payload.activity_id == launched[0]:
                feeds['feed'] = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(payload.activity_id).messages

        self.subscribe(self.kernel, BEFORE_DELETE, grab, module=f'grab-{name}')
        launched.append(self.launch(self.kernel, self.root, name, tuple(arguments.items())))
        await self.wait_gone(self.kernel, launched[0])
        last = feeds['feed'][-1]
        return ''.join(chunk.text for chunk in last.chunks if hasattr(chunk, 'text'))

    async def test_check_port_free_foreign_and_ours(self):
        free = free_port()
        self.assertEqual(await self.call('check_port', port=str(free)),
                         self.texts.text('free', port=free, address='127.0.0.1', reason=''))
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as foreign:
            foreign.bind(('127.0.0.1', 0))
            foreign.listen(1)
            busy = foreign.getsockname()[1]
            text = await self.call('check_port', port=str(busy))
        prefix = self.texts.text('busy', port=busy, address='127.0.0.1', reason='').rstrip('()')
        self.assertTrue(text.startswith(prefix), text)
        await self.listen(module='gui')
        text = await self.call('check_port', port=f' {self.port} ')
        self.assertIn('gui', text, 'наш слушатель — с владельцем')
        self.assertIn(f'127.0.0.1:{self.port}', text)

    async def test_check_port_refuses_a_non_port_by_text(self):
        for value in ('http', '0', '70000', '-1'):
            with self.subTest(value=value):
                text = await self.call('check_port', port=value)
                self.assertIn(value, text)
        self.assert_no_warnings(self.kernel)

    async def test_net_status_lists_listeners_and_totals(self):
        empty = await self.call('get_net_status')
        self.assertEqual(empty.splitlines()[0], self.texts.text('status_none'))
        await self.listen(module='gui')
        text = await self.call('get_net_status', context='что слушает')
        self.assertIn(f'HTTP 127.0.0.1:{self.port}', text)
        self.assertIn('gui', text)
        self.assertEqual(len(text.splitlines()), 3, 'заголовок, слушатель, итоги')

    async def test_passports_and_privacy(self):
        with as_module('consumer'):
            for name in ('net.status.read', 'net.port.check'):
                self.assertFalse(self.kernel.acts.kernel_act_exists_atomic(name), f'{name} — приватный')
        for name in ('check_port', 'get_net_status'):
            info = self.kernel.tools.kernel_get_tool_info_atomic(name)
            self.assertEqual((info.group, info.required, info.external, info.default_timeout),
                             ('diagnostics', False, True, 30), name)
            self.assertEqual(set(info.description), {'ru', 'en'}, name)

    async def test_restore_is_a_restart(self):
        import types
        snapshot = importlib.import_module('modules.net.snapshot')
        activity = types.SimpleNamespace(tool_name='check_port', arguments=(('port', 'x'),))
        restart = snapshot.tool_restore_body(None, activity, None, (), None)
        self.assertEqual(await restart(), self.texts.text('bad_port', value='x'), 'тело заново с теми же аргументами')
