# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж (найдено прогоном пакета 4.11): тела актов, открывающие файл в потоке пула (`block.read.begin`,
`block.write.begin`, `fs.stream.read.begin`, `fs.stream.write.begin`), не теряют открытый файл, когда ожидание
прервано — отмена достройки тела по дедлайну раньше оставляла незакрытый временный файл свопа до сборщика.
Открытие задержано воротами: ожидание отменяется, пока поток держит открытие, потом ворота отпускаются."""
import asyncio
import os

from kernel.acts.builtin import block as block_acts
from kernel.acts.builtin import fs as fs_acts
from sync.signals import ManualResetEvent
from tests._support import world
from tests._support.waiting import deadline_sanity
from tests.base import FmaosAsyncTestCase

#: Срок ожидания «поток вошёл в открытие».
ENTER_DEADLINE = 19.92


class _NoTalons:
    """Карантин, до которого прерванное начало не доходит: талон выдаётся только открытому и отданному файлу."""

    def issue_talon(self, value):
        raise AssertionError('прерванное начало выдало талон')


class AcquireOnInterruptTest(FmaosAsyncTestCase):
    async def _interrupted(self, module, name, call):
        """Подменить функцию открытия `module.name` воротами, начать `call()`, отменить ожидание внутри открытия,
        отпустить ворота; вернуть файл, который открыл поток."""
        original = getattr(module, name)
        gate = ManualResetEvent(name='gate')
        entered = ManualResetEvent(name='entered')
        opened = []

        def gated(*args, **kwargs):
            entered.set()
            gate.wait(deadline_sanity(), 0.05)
            handle = original(*args, **kwargs)
            opened.append(handle)
            return handle
        setattr(module, name, gated)
        self.addCleanup(setattr, module, name, original)
        task = asyncio.ensure_future(call())
        stop = world.monotonic() + ENTER_DEADLINE
        while not entered.is_set():
            self.assertLess(world.monotonic(), stop, 'поток не вошёл в открытие')
            await asyncio.sleep(0.01)
        task.cancel()
        await asyncio.sleep(0)
        gate.set()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(len(opened), 1, 'поток открыл файл и после отмены')
        return opened[0]

    async def test_block_write_begin_closes_and_removes_the_temporary_file(self):
        tmp_path = os.path.join(self.tmp_dir(), 'body-1992.swap.tmp')
        handle = await self._interrupted(block_acts, '_open_tmp',
                                         lambda: block_acts.write_begin(tmp_path, quarantine=_NoTalons()))
        self.assertTrue(handle.closed, 'временный файл закрыт')
        self.assertFalse(world.exists(tmp_path), 'и удалён — записи по нему не будет')

    async def test_block_read_begin_closes_the_file(self):
        path = os.path.join(self.tmp_dir(), 'swap-0905.bin')
        world.write_bytes(path, b'\x19\x92\x09\x05')
        handle = await self._interrupted(block_acts, 'open_at',
                                         lambda: block_acts.read_begin(path, 0, 4, 4, quarantine=_NoTalons()))
        self.assertTrue(handle.closed)

    async def test_fs_writable_session_open_closes_before_issuing_talon_on_cancel(self):
        path = os.path.join(self.tmp_dir(), 'session.bin')
        handle = await self._interrupted(fs_acts, '_open_session_file',
                                         lambda: fs_acts.session_open_async(True, path, 'write', quarantine=_NoTalons()))
        self.assertTrue(handle.closed)

    async def test_fs_stream_begins_close_the_file(self):
        path = os.path.join(self.tmp_dir(), 'stream-1992.bin')
        world.write_bytes(path, b'\x09\x05')
        reader = await self._interrupted(fs_acts, '_open_for',
                                         lambda: fs_acts.stream_read_begin(path, quarantine=_NoTalons()))
        self.assertTrue(reader.closed)
        writer = await self._interrupted(fs_acts, '_open_for',
                                         lambda: fs_acts.stream_write_begin(True, path, quarantine=_NoTalons()))
        self.assertTrue(writer.closed)
