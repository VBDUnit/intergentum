# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Смоук с записью ленты: процесс ждёт, пока его живой вывод появится в кадре."""
import json
import os
from pathlib import Path
import shlex
import shutil
import sys
import unittest

from tests.stand.diag_smoke._support import SmokeStandCase


PROBE = r"""
import os
from pathlib import Path
import time

os.write(1, b'shell-live-first\nshell-live-second\nshell-live-progress\r')
os.write(2, b'shell-live-diagnostic\n')

def wait_for_file(name):
    deadline = time.monotonic() + 35
    while not Path(name).exists():
        if time.monotonic() >= deadline:
            raise SystemExit(4)
        time.sleep(0.02)

wait_for_file('continue')
os.write(1, b'shell-live-end\n')
"""

HARNESS = """def agent(request):
    return "WAIT"
def human(conversation):
    if conversation == "":
        return "Run the console output probe."
    if "[exit code: 0]" in conversation:
        return "CLOSE"
    return "WAIT"
"""


@unittest.skipUnless(os.name == 'posix', 'uses the system POSIX shell in the smoke copy')
class ShellStreamingSmokeTest(SmokeStandCase):
    async def test_shell_command(self):
        argv = shlex.join([sys.executable, 'probe.py'])
        await self._check_trace('run_shell_command_full', f'command = {json.dumps(argv)}')

    async def test_direct_process(self):
        await self._check_trace('run_process', f'path = {json.dumps(sys.executable)}\narguments = "probe.py"')

    async def _check_trace(self, tool, arguments):
        name = f'{tool}_live'
        config = (f'name = "{name}"\ntimeout_sec = 75\n[root]\nkind = "tool"\nname = "{tool}"\n'
                  f'[root.args]\n{arguments}\n[expect]\nlast_answer_contains = "[exit code: 0]"\n')
        folder = self.scenario(name, config, HARNESS, {'workdir/probe.py': PROBE})
        activity = self.start(folder)
        seen = {}

        def trace_contains(*markers):
            for run in map(Path, self.run_folders(name)):
                for frame in sorted((run / 'workdir' / 'recordings').rglob('*.frame')):
                    if frame not in seen:
                        seen[frame] = frame.read_bytes()
            return all(any(marker in data for data in seen.values()) for marker in markers)

        markers = (b'shell-live-first', b'shell-live-second', b'shell-live-progress', b'shell-live-diagnostic')
        self.assertTrue(await self.wait_for(lambda: trace_contains(*markers), seconds=30), self.answer_of(activity))
        self.assertTrue(self.kernel.activities.kernel_activity_exists_atomic(activity))
        self.assertFalse(any(b'shell-live-end' in data for data in seen.values()))
        run, = map(Path, self.run_folders(name))
        (run / 'workdir' / 'continue').touch()
        await self.wait_gone(self.kernel, activity, seconds=40)
        summary = (run / 'summary.md').read_text(encoding='utf-8')
        self.assertIn('**Outcome:** passed', summary, summary)
        self.assertIn('shell-live-end', (run / 'conversation.md').read_text(encoding='utf-8'))
        if keep := os.environ.get('FMAOS_SMOKE_KEEP'):
            shutil.copytree(run, Path(keep) / run.name)
