# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ограниченная доставка stderr и уход процесса с заполненной трубой."""
import asyncio
import sys
import threading
import unittest

from tests._support import world
from kernel.stderr import MAX_CHARS, MAX_PENDING, StderrWriter


class Sink:
    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()
        self.text = ''

    def write(self, line):
        self.entered.set()
        if not self.release.wait(5):
            raise TimeoutError()
        self.text += line[:7]
        return min(7, len(line))

    def flush(self):
        pass


class WriterTest(unittest.IsolatedAsyncioTestCase):
    async def test_full_queue_bounds_memory_preserves_tail_and_partial_writes(self):
        sink = Sink()
        writer = StderrWriter(sink)
        try:
            writer.submit('ERROR', 'test', 'test.first', 'я' * (MAX_CHARS * 2))
            self.assertTrue(await asyncio.to_thread(sink.entered.wait, 2))
            for i in range(MAX_PENDING + 3):
                writer.submit('ERROR', 'test', 'test.tail', str(i))
            self.assertEqual(writer.debug_snapshot(), {'pending': MAX_PENDING, 'lost': 3})
        finally:
            sink.release.set()
            writer.close()
            await writer.wait_closed_async()
        lines = sink.text.splitlines()
        self.assertTrue(lines[0].endswith('…'))
        self.assertLessEqual(len(lines[0]), MAX_CHARS)
        self.assertEqual([line.split()[-1] for line in lines[1:]], [str(i) for i in range(3, MAX_PENDING + 3)])

    async def test_failed_boot_leaves_blocked_sink_with_its_own_writer(self):
        import io
        from kernel.kernel import Kernel
        from kernel.notifications import SEVERITY_ERROR
        from kernel.subsystem import KernelSubsystem

        class FailsAtStart(KernelSubsystem):
            def __init__(self, kernel):
                super().__init__(kernel, 'probe')

            def _start(self):
                self._notify(SEVERITY_ERROR, 'probe.old', 'старое ядро')
                raise RuntimeError('прерванный старт')

        previous = Sink()
        try:
            with self.assertRaisesRegex(RuntimeError, 'прерванный старт'):
                Kernel(stderr=previous, subsystems=(*Kernel.SUBSYSTEMS, ('probe', FailsAtStart)))
            self.assertTrue(await asyncio.to_thread(previous.entered.wait, 2))
            current = io.StringIO()
            kernel = Kernel(stderr=current)
            try:
                kernel.notifications.kernel_notify_atomic(SEVERITY_ERROR, 'probe.new', 'новое ядро')
            finally:
                kernel.shutdown()
                await kernel.stderr_writer.wait_closed_async()
            self.assertIn('новое ядро', current.getvalue())
            self.assertNotIn('старое ядро', current.getvalue())
        finally:
            previous.release.set()

    async def test_write_only_host_sink(self):
        lines = []
        class WriteOnly:
            def write(self, text):
                lines.append(text)
        writer = StderrWriter(WriteOnly())
        writer.submit('ERROR', 'probe', 'probe.host', 'текст')
        writer.close()
        await writer.wait_closed_async()
        self.assertEqual(lines, ['[ERROR] probe probe.host: текст\n'])
        self.assertEqual(writer.debug_snapshot()['lost'], 0)

    async def test_absent_and_broken_sink(self):
        class Broken:
            def write(self, line):
                raise BrokenPipeError()

        for sink in (None, Broken()):
            writer = StderrWriter(sink)
            writer.submit('CRITICAL', 'owner', 'owner.failed', 'broken')
            writer.close()
            await writer.wait_closed_async()
            self.assertEqual(writer.debug_snapshot()['lost'], 1)


class ProcessExitTest(unittest.TestCase):
    @unittest.skipIf(world.OS_NAME == 'nt' and sys.version_info < (3, 12), 'неблокирующая труба Windows с Python 3.12')
    def test_stalled_descriptor_allows_process_exit(self):
        rd, wr = world.pipe()
        try:
            world.fill_pipe(wr)
            script = """import asyncio
from kernel.kernel import Kernel
from kernel.errors import EXIT_CODE_ERROR_POLICY, ErrorKind
async def main():
    kernel = Kernel()
    kernel.kernel_attach_event_loop_non_atomic()
    kernel.errors.kernel_report_error_non_atomic(RuntimeError('blocked'), ErrorKind.INTERNAL_KERNEL_ERROR)
    await kernel.shutdown_completed.wait(lambda: True)
    assert kernel.exit_code == EXIT_CODE_ERROR_POLICY
asyncio.run(main())
"""
            result = world.run_process([world.PYTHON, '-c', script], stderr=wr, timeout=8)
            self.assertEqual(result.returncode, 0)
        finally:
            world.close_fd(rd)
            world.close_fd(wr)
