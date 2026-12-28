# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Остановка настоящих исполнителей в разных точках обмена, без подбора задержек.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
import importlib

from tests._support.frames import as_module
from tests.stand.typhon_heavy._support import HeavyStandCase, MODULE, TOOL


class ShutdownCase(HeavyStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.processes = []
        self.host = self.module_state.HOST
        self.lib = importlib.import_module(f'modules.{MODULE}.lib.typhon_heavy')
        self.arrived = asyncio.Event()
        self.release = asyncio.Event()
        self.phase = getattr(self, 'hold', None)
        self.started = set()
        spawn = self.host.spawn
        write = self.host.write
        read = self.host.read_stdout

        async def watch(command, env):
            handle = await spawn(command, env)
            process = self.kernel.acts.quarantine_for_kernel().by_talon(handle.talons.process)
            self.processes.append((handle, process))
            return handle

        async def request(handle, data):
            await write(handle, data)
            self.started.add(handle)

        async def at_read(handle, size):
            if self.phase == ('response' if handle in self.started else 'ready'):
                self.arrived.set()
                await self.release.wait()
            return await read(handle, size)

        self.host.spawn = watch
        self.host.write = request
        self.host.read_stdout = at_read
        self.addCleanup(self.release.set)

    async def check_shutdown(self):
        await self.kernel.kernel_shutdown_async(0)
        self.assert_no_warnings(self.kernel)
        self.assertTrue(self.processes)
        for handle, process in self.processes:
            with self.subTest(pid=process.pid):
                self.assertTrue(handle.reaped)
                self.assertIsNotNone(process.returncode)
                self.assertTrue(all(pipe.closed for pipe in (process.stdin, process.stdout, process.stderr)))
                self.assertTrue(all(done.is_set() for done in handle.pumped))
        self.assertFalse([t.get_name() for t in asyncio.all_tasks() if t.get_name().startswith(MODULE + ':')])

    async def asyncTearDown(self):
        self.release.set()
        await super().asyncTearDown()


class BeforeReadyTest(ShutdownCase):
    hold = 'ready'

    async def test_unload_during_ready(self):
        await asyncio.wait_for(self.arrived.wait(), 10)
        await self.check_shutdown()


class CatalogReplyTest(ShutdownCase):
    hold = 'response'

    async def test_unload_during_catalog_reply(self):
        await asyncio.wait_for(self.arrived.wait(), 10)
        await self.check_shutdown()


class PoolTest(ShutdownCase):
    async def start_loop(self):
        await self.catalog_ready()
        tool = self.launch(self.kernel, self.root, TOOL, (('script', 'print("started")\nwhile True:\n    pass'),))

        def working():
            messages = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(tool).messages
            return any('started' in self.text_of(m) for m in messages[1:])

        self.assertTrue(await self.wait_for(working, seconds=10))
        return tool

    async def test_cancel_running_script(self):
        tool = await self.start_loop()
        with as_module('tester'):
            await self.kernel.activities.kernel_delete_activity_async(tool)
        await self.wait_gone(self.kernel, tool)
        await self.check_shutdown()

    async def test_unload_with_running_script(self):
        await self.start_loop()
        await self.check_shutdown()

    async def test_completed_script_and_idle_catalog_process(self):
        await self.catalog_ready()
        _, answer = await self.call(script='40 + 2')
        self.assertEqual(self.script_output(answer, 'value'), ['42'])
        await self.check_shutdown()

    async def test_reset_with_a_script_in_flight(self):
        await self.catalog_ready()
        self.assertTrue(await self.wait_for(lambda: self.lib.get_provider_settings() is not None))
        self.phase = 'response'
        run = asyncio.create_task(self.call(script='40 + 2'))
        try:
            await asyncio.wait_for(self.arrived.wait(), 10)
            self.lib.configure(max_workers=self.lib.get_configuration()['max_workers'])
        finally:
            self.release.set()
        _, answer = await run
        self.assertEqual(self.script_output(answer, 'value'), ['42'])
        await self.check_shutdown()
