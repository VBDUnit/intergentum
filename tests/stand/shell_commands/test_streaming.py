# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Живой вывод и закрытие труб обоих тулов на настоящих процессах."""
import os
from pathlib import Path
import shlex
import sys
import unittest

from kernel.tools.manager import TOOL_FINISHED
from tests.stand.shell_commands._support import BEFORE_DELETE, MODULE, PROCESS_TOOL, TOOL, ShellStandCase


LIVE_SCRIPT = r"""
import os
from pathlib import Path
import time

def wait_for_file(name):
    deadline = time.monotonic() + 15
    while not Path(name).exists():
        if time.monotonic() >= deadline:
            raise SystemExit(4)
        time.sleep(0.02)

os.write(1, b'first\nsecond\r\nprogress 10%\r')
os.write(2, b'diagnostic A\ndiagnostic B\n')
wait_for_file('continue')
os.write(1, b'\nprogress 90%\r\n\npar\xd0')
wait_for_file('finish')
os.write(1, b'\xa0tial')
"""

BLOCKED_SCRIPT = r"""
import os
from pathlib import Path
import subprocess
import sys
import time

child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
Path('pids').write_text(f'{os.getpid()} {child.pid}')
os.write(1, b'cancel here\r')
if sys.argv[1] == 'linger':
    time.sleep(60)
"""


def _pipes():
    paths = Path('/proc/self/fd')
    return {target for fd in paths.iterdir() if (target := _fd_target(fd)).startswith('pipe:')}


def _fd_target(fd):
    try:
        return os.readlink(fd)
    except FileNotFoundError:
        return ''


def _running(pid):
    try:
        stat = Path(f'/proc/{pid}/stat').read_text()
    except FileNotFoundError:
        return False
    return stat.rpartition(') ')[2].split()[0] != 'Z'


class StreamingTest(ShellStandCase):
    def _launch_script(self, tool, source, args=(), stdin=None):
        self.put('streaming.py', source.encode('utf-8'))
        argv = ['streaming.py', *args]
        if tool == TOOL:
            arguments = [('command', shlex.join([sys.executable, *argv]))]
        else:
            arguments = [('path', sys.executable), ('arguments', '\n'.join(argv))]
        arguments.append(('working_directory', self.work))
        if stdin is not None:
            arguments.append(('stdin', stdin))
        return self.launch(self.kernel, self.root, tool, tuple(arguments))

    def _output(self, messages):
        return [(m.id, ''.join(c.text for c in m.chunks)) for m in messages if self.meta_of(m, 'import') == MODULE]

    def _live_output(self, activity):
        if not self.kernel.activities.kernel_activity_exists_atomic(activity):
            return []
        return self._output(self.kernel.activities.kernel_get_feed_snapshot_non_atomic(activity).messages)

    async def _check_stream(self, tool):
        before = _pipes() if sys.platform == 'linux' else None
        path = Path(self.work)
        feeds = {}

        def capture(payload):
            if payload.activity_id == activity:
                feeds['last'] = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(activity).messages

        self.subscribe(self.kernel, BEFORE_DELETE, capture, module='stream-recorder')
        activity = self._launch_script(tool, LIVE_SCRIPT)
        try:
            expected = {'first', 'second', 'progress 10%', '[stderr] diagnostic A', '[stderr] diagnostic B'}
            self.assertTrue(await self.wait_for(lambda: expected <= {text for _, text in self._live_output(activity)}))
            self.assertEqual(len(self._live_output(activity)), len(expected))
            (path / 'continue').touch()
            self.assertTrue(await self.wait_for(lambda: 'par' in dict(self._live_output(activity)).values()))
            live = dict(self._live_output(activity))
            partial, = (mid for mid, text in live.items() if text == 'par')
            self.assertEqual(len(live), len(expected) + 3)
            self.assertIn('progress 90%', live.values())
            self.assertIn('\n', live.values())
        finally:
            (path / 'continue').touch()
            (path / 'finish').touch()
        await self.wait_gone(self.kernel, activity)
        messages = feeds['last']
        self.assertEqual(dict(self._output(messages[:-1]))[partial], 'parРtial')
        self.assertEqual(self.output_chunks(messages[-1], 'stdout'),
                         ['first\nsecond\r\nprogress 10%\r\nprogress 90%\r\n\nparРtial'])
        self.assertEqual(self.output_chunks(messages[-1], 'stderr'), ['diagnostic A\ndiagnostic B\n'])
        self.assertEqual(self.meta_of(messages[-1], 'shell_commands.exit_code'), 0)
        if before is not None:
            self.assertEqual(_pipes() - before, set())

    async def test_shell_streams_while_the_process_waits(self):
        await self._check_stream(TOOL)

    async def test_program_streams_while_the_process_waits(self):
        await self._check_stream(PROCESS_TOOL)

    @unittest.skipUnless(sys.platform == 'linux', 'uses /proc to verify processes and pipes')
    async def test_cancel_shell_with_a_pending_stdin_write(self):
        await self._check_cancel(TOOL, 'linger', stdin='x' * (2 * 65536))

    @unittest.skipUnless(sys.platform == 'linux', 'uses /proc to verify processes and pipes')
    async def test_cancel_program_after_the_leader_exits_but_its_child_keeps_the_pipes(self):
        await self._check_cancel(PROCESS_TOOL, 'exit')

    async def _check_cancel(self, tool, mode, stdin=None):
        before = _pipes()
        finished = self.collect(self.kernel, TOOL_FINISHED)
        activity = self._launch_script(tool, BLOCKED_SCRIPT, (mode,), stdin=stdin)
        try:
            self.assertTrue(await self.wait_for(lambda: 'cancel here' in dict(self._live_output(activity)).values()))
            parent, child = map(int, Path(self.work, 'pids').read_text().split())
            self.assertTrue(_running(child))
            if mode == 'exit':
                self.assertTrue(await self.wait_for(lambda: not _running(parent)))
        finally:
            await self.kernel.activities.kernel_delete_activity_async(activity, cancel=True)
        self.assertTrue(await self.wait_for(lambda: not _running(parent) and not _running(child)))
        outcome, = [event for event in finished if event.activity_id == activity]
        self.assertEqual(outcome.outcome, 'stopped')
        self.assertEqual(outcome.stop_reason, 'cancelled')
        self.assertEqual(_pipes() - before, set())
