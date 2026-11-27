# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ограниченная доставка stderr и уход процесса с заполненной трубой."""
import asyncio
import os
import subprocess
import sys
import threading
import unittest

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
    @unittest.skipIf(os.name == 'nt' and sys.version_info < (3, 12), 'неблокирующая труба Windows с Python 3.12')
    def test_stalled_descriptor_allows_process_exit(self):
        rd, wr = os.pipe()
        try:
            os.set_blocking(wr, False)
            for block in (b'x' * 4096, b'x'):
                try:
                    while os.write(wr, block):
                        pass
                except BlockingIOError:
                    pass
            os.set_blocking(wr, True)
            script = """import asyncio
from kernel.kernel import Kernel
from kernel.notifications import SEVERITY_ERROR
async def main():
    kernel = Kernel()
    kernel.kernel_attach_event_loop_non_atomic()
    kernel.notifications.kernel_notify_atomic(SEVERITY_ERROR, 'test.exit', 'blocked')
    await kernel.kernel_shutdown_async()
    print('finished')
asyncio.run(main())
"""
            result = subprocess.run([sys.executable, '-c', script], stderr=wr, stdout=subprocess.PIPE, timeout=8)
            self.assertEqual((result.returncode, result.stdout.strip()), (0, b'finished'))
        finally:
            os.close(rd)
            os.close(wr)
