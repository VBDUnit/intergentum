# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд TyphonLight: пауза мира, рестарт тула после снимка, крах воркера, отзывчивость системы, пока песочница
считает (ТЗ §13 п.8–10)."""
import asyncio
import os
import signal
import time
import types
import unittest

from tests._support.frames import as_module
from tests._support.waiting import wait_until_async
from tests.stand.typhon_light._support import TyphonStandCase

#: Скрипт на несколько секунд счёта в песочнице (запас — потолок 32 бит, чтобы защита не оборвала раньше).
HEAVY = 'i = 0\nwhile i < 1500000:\n    i += 1\ni'
HEAVY_SEROTONIN = 4_000_000_000


class PauseTest(TyphonStandCase):
    async def test_tool_born_on_pause_starts_after_resume(self):
        spawned = []
        self.subscribe(self.kernel, 'act_run_after_non_atomic',
                       lambda payload: spawned.append(1) if payload.act == 'proc.spawn' else None, module='w')
        with as_module('tester'):
            self.kernel.globals.kernel_pause_world_atomic()
        activity_id = self.launch(self.kernel, self.root, 'calculate', (('expression', '1 + 1'),))
        self.assertFalse(await self.wait_for(lambda: spawned, 1.5), 'на паузе тело не стартует и воркер не поднят')
        with as_module('tester'):
            self.kernel.globals.kernel_resume_world_atomic()
        await self.wait_gone(self.kernel, activity_id)
        self.assertEqual(len(spawned), 1)


class RestartTest(TyphonStandCase):
    async def test_restore_restarts_the_tool_with_the_same_arguments(self):
        activity = types.SimpleNamespace(tool_name='re_sub', arguments=(('pattern', 'a'), ('replacement', 'b'),
                                                                        ('text', 'aa')))
        self.assertIsNone(self.module.get_tool_i_state(None, None, activity))
        self.assertIsNone(self.module.get_tool_p_state(None, None, activity, None, ()))
        body = self.module.restore_tool_state(None, activity, None, (), None)
        handle = self.module_state.CTX.kernel_spawn_task_non_atomic(body, name='воскрешение', awaited=True)
        answer = await handle.result_async(lambda: True)
        self.assertIn('bb', ''.join(chunk.text for chunk in answer.chunks_non_atomic() if hasattr(chunk, 'text')))
        self.assertIsNone(self.module.get_i_state(None, None, lambda: ()))


class CrashAndResponsivenessTest(TyphonStandCase):
    async def test_killed_worker_gives_error_notification_and_neutral_text(self):
        pids, writes = [], []

        def watch(payload):
            if payload.act == 'proc.spawn':
                pids.append(payload.result.pid)
            elif payload.act == 'stdio.write':
                writes.append(1)        # задание ушло воркеру — он занят счётом

        self.subscribe(self.kernel, 'act_run_after_non_atomic', watch, module='w')          # запуск — синхронный акт
        self.subscribe(self.kernel, 'async_act_run_after_non_atomic', watch, module='w2')
        self.module_state.SETTINGS.limits.serotonin_tools = HEAVY_SEROTONIN
        activity_id = self.launch(self.kernel, self.root, 'calculate', (('expression', HEAVY * 4),))
        self.assertTrue(await self.wait_for(lambda: writes))
        os.kill(pids[0], signal.SIGKILL)
        await self.wait_gone(self.kernel, activity_id)
        crashed = self.notifications(self.kernel, code='typhon_light.worker_crashed')
        self.assertEqual(len(crashed), 1)
        self.assertNotIn(HEAVY, str(crashed[0].payload), 'код от модели — только длина и хеш')

    async def test_system_keeps_working_while_the_sandbox_computes(self):
        self.module_state.SETTINGS.limits.serotonin_tools = HEAVY_SEROTONIN
        activity_id = self.launch(self.kernel, self.root, 'calculate', (('expression', HEAVY),))
        gaps = []
        started = time.monotonic()
        while self.kernel.activities.kernel_activity_exists_atomic(activity_id):
            before = time.monotonic()
            await wait_until_async(lambda: False, 0.02)
            gaps.append(time.monotonic() - before)
        total = time.monotonic() - started
        self.assertGreater(total, 1.0, 'скрипт должен считать заметно дольше одного шага наблюдения')
        self.assertLess(max(gaps), 0.5, f'цикл событий стоял {max(gaps):.2f} с, пока песочница считала')


class DoorWaitTest(TyphonStandCase):
    """Ожидание с пределом двери хоста — в задаче вызывающего, срок стережёт сторож хоста (выгружающемуся модулю ядро
    новых задач не даёт)."""

    async def test_deadline_raises_timeout_and_the_task_lives_on(self):
        door = self.module_state.HOST
        with self.assertRaises(TimeoutError):
            await door.wait_for(door.sleep(30), 1)
        await asyncio.sleep(0)                      # отмена снята: следующая точка ожидания не падает
        self.assertEqual(asyncio.current_task().cancelling(), 0)
        self.assertEqual(await door.wait_for(asyncio.sleep(0, result='done'), 5), 'done')

    async def test_parallel_waits_keep_their_own_deadlines(self):
        door = self.module_state.HOST

        async def short():
            with self.assertRaises(TimeoutError):
                await door.wait_for(door.sleep(30), 1)
            return 'short'

        async def long():
            return await door.wait_for(door.sleep(2), 20)

        self.assertEqual(await asyncio.gather(short(), long()), ['short', None])
        self.assert_no_warnings(self.kernel)

    async def test_shutdown_after_a_call_is_quiet(self):
        await self.answer('calculate', expression='6 * 7')
        await self.kernel.kernel_shutdown_async(0)
        self.assert_no_warnings(self.kernel)


if __name__ == '__main__':
    unittest.main()


class ForeignPackageInCurrentDirectoryTest(TyphonStandCase):
    async def test_worker_ignores_a_same_named_package_in_the_current_directory(self):
        """Воркер не берёт пакет с именем библиотеки из текущего каталога процесса системы: `python -m` ставит его
        первым в путь, и папка `typhon_light/`, подложенная туда агентом, исполнилась бы вне песочницы (письмо сессии
        TyphonHeavy 20.10, п.1). Подделка роняет воркер — значит, исполнилась."""
        folder = self.tmp_dir()
        fake = os.path.join(folder, 'typhon_light')
        os.makedirs(os.path.join(fake, 'pool'))
        for name in (os.path.join(fake, '__init__.py'), os.path.join(fake, 'pool', '__init__.py')):
            with open(name, 'w', encoding='utf-8') as f:
                f.write("raise SystemExit('подделка')\n")
        before = os.getcwd()
        os.chdir(folder)
        try:
            answer = await self.answer('calculate', expression='2 + 40')
        finally:
            os.chdir(before)
        self.assertEqual(answer.chunks[0].text, '42')
