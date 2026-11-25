# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сессия через реальные proc/stdio-акты и дочерний Python."""
import asyncio
from unittest.mock import patch

from kernel.acts import names
from kernel.modules.context import ModuleContext
from modules.hardware import session
from tests._support.processes import process_alive
from tests.base import ROOT
from tests.contract.kernel.modules_manager._support import ModulesAsyncContractCase, as_module


class CollectorSessionTests(ModulesAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_modules_kernel(kernel_clock_period_ms=20)
        self.load(self.kernel, 'integrity')
        self.owner = 'plain_mod'
        self.ctx = ModuleContext(self.kernel, self.kernel.modules, self.owner)
        self.client = session.CollectorSession(self.ctx, ROOT)
        self.addAsyncCleanup(self._close)

    async def _close(self):
        with as_module(self.owner):
            await self.client.close_async()

    async def test_reuses_process_and_reader_talons(self):
        with as_module(self.owner):
            await self.client.open_async()
            pid = self.client.pid
            quarantine = self.kernel.acts.quarantine_for_kernel()
            count = quarantine.talon_count()
            for _ in range(30):
                reply = await self.client.request_async('get_os_info')
                self.assertIn(reply['status'], ('ok', 'partial'))
                self.assertEqual(self.client.pid, pid)
                self.assertEqual(quarantine.talon_count(), count)
            await asyncio.sleep(0.3)
            reply = await self.client.request_async('not_an_operation')
            self.assertEqual(reply['status'], 'unsupported')
            self.assertEqual(self.client.pid, pid)
            await self.client.close_async()
            await self.client.close_async()
            self.assertLess(quarantine.talon_count(), count)
            self.assertFalse(process_alive(pid, kernel=self.kernel, module=self.owner))
            with self.assertRaises(session.CollectorError):
                await self.client.request_async('get_os_info')

    async def test_parallel_requests_share_a_channel(self):
        with as_module(self.owner):
            await self.client.open_async()
            results = await asyncio.gather(self.client.request_async('get_os_info'),
                                           self.client.request_async('get_cpu_info'))
            self.assertIn('family', results[0]['data'])
            self.assertIn('logical_count', results[1]['data'])

    async def test_hung_process_is_reaped_and_next_request_restarts(self):
        with as_module(self.owner):
            with patch.object(session, '_WORKER', 'tests.stand.system_info.collector_peer'):
                await self.client.open_async()
                pid = self.client.pid
                with self.assertRaises(TimeoutError):
                    await self.client.request_async('get_os_info', timeout=0.2)
                self.assertIsNone(self.client.pid)
                self.assertFalse(process_alive(pid, kernel=self.kernel, module=self.owner))
            self.assertIn((await self.client.request_async('get_os_info'))['status'], ('ok', 'partial'))
            self.assertNotEqual(self.client.pid, pid)

    async def test_process_death_is_reported(self):
        with as_module(self.owner):
            await self.client.open_async()
            pid = self.client.pid
            handles = self.client._handles
            kill = self.ctx.kernel_get_act_atomic(names.PROC_KILL_ACT_NAME)
            kill.run(handles.process)
            with self.assertRaises(session.CollectorError):
                await self.client.request_async('get_os_info')
            self.assertFalse(process_alive(pid, kernel=self.kernel, module=self.owner))
