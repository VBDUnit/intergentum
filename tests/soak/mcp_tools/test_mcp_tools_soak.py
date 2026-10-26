# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Нагрузка модуля `mcp_tools` (ТЗ модуля §5, «Soak») — только под `--slow`: тысяча вызовов аватара пачками
параллельно (ответы не путаются, дескрипторы не прибавляются), полсотни падений и подъёмов сервера (живой процесс
сервера — ровно один, ни сирот, ни зомби; дескрипторы — в пределах шума).

Дескрипторы и процессы считаются по `/proc` (Linux); где его нет — эти проверки пропускаются, остальные идут.
Пороги — с запасом над замером 26.10 на машине разработки (тысяча вызовов — секунды)."""
import os
import time

from tests._support import world
from tests.contract.kernel.tools_manager._support import TOOL_FINISHED
from tests.stand.mcp_tools._support import STAND_DEADLINE, McpStandCase

CALLS = 1000
PARALLEL = 8
CRASHES = 50
#: Дескрипторов сверх исходного после нагрузки: каналы одного процесса сервера + шум оснастки.
FD_SLACK = 30
#: Потолок времени на тысячу вызовов, с.
CALLS_CEILING = 120.0
PROC = '/proc'
SERVER_SCRIPT = 'reference_server.py'


def open_descriptors():
    path = os.path.join(PROC, 'self', 'fd')
    return len(world.listdir(path)) if world.isdir(path) else None


def server_processes():
    """Дочерние процессы эталонного сервера этого процесса тестов → (живые, зомби); без `/proc` — `None`."""
    if not world.isdir(PROC):
        return None
    me = str(os.getpid())
    alive = zombies = 0
    for name in world.listdir(PROC):
        if not name.isdigit():
            continue
        try:
            with open(os.path.join(PROC, name, 'stat'), encoding='utf-8') as stream:
                stat = stream.read()
            with open(os.path.join(PROC, name, 'cmdline'), 'rb') as stream:
                cmdline = stream.read()
        except OSError:
            continue                    # процесс кончился, пока читали
        fields = stat.rpartition(')')[2].split()
        if fields[1] != me or SERVER_SCRIPT.encode() not in cmdline:
            continue
        if fields[0] == 'Z':
            zombies += 1
        else:
            alive += 1
    return alive, zombies


class McpToolsSoakTest(McpStandCase):
    async def test_thousand_calls(self):
        await self.call('echo', text='прогрев')
        before = open_descriptors()
        finished = self.collect(self.kernel, TOOL_FINISHED, module='soak')
        started = time.monotonic()
        for batch in range(0, CALLS, PARALLEL):
            launched = {self.launch(self.kernel, self.root, 'echo', (('text', f'вызов {number}'),)): number
                        for number in range(batch, min(batch + PARALLEL, CALLS))}
            for activity in launched:
                await self.wait_gone(self.kernel, activity, STAND_DEADLINE)
        elapsed = time.monotonic() - started
        mine = [payload for payload in finished if payload.tool_name == 'echo']
        self.assertEqual(len(mine), CALLS)
        self.assertTrue(all(payload.outcome == 'result' for payload in mine),
                        [payload.error_text for payload in mine if payload.outcome != 'result'][:3])
        self.assertLess(elapsed, CALLS_CEILING, f'тысяча вызовов — {elapsed:.1f} с')
        if before is not None:
            self.assertLessEqual(open_descriptors(), before + FD_SLACK, 'дескрипторы не текут')
        self.assert_no_warnings(self.kernel)

    async def test_crash_and_lift_cycles(self):
        await self.call('echo', text='прогрев')
        before = open_descriptors()
        for cycle in range(CRASHES):
            crashed, _, _ = await self.call('crash')
            self.assertEqual(crashed.outcome, 'error', cycle)
            again, texts, _ = await self.call('echo', text=f'подъём {cycle}')
            self.assertEqual((again.outcome, texts[-1]), ('result', f'подъём {cycle}'), again.error_text)
        processes = server_processes()
        if processes is not None:
            ok = await self.wait_for(lambda: server_processes() == (1, 0), STAND_DEADLINE)
            self.assertTrue(ok, f'процессы сервера (живые, зомби): {server_processes()}')
        if before is not None:
            self.assertLessEqual(open_descriptors(), before + FD_SLACK, 'дескрипторы не текут')
