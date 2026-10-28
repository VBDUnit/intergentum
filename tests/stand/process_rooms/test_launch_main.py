# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.14 §4 п.11 (§1 п.9; 070 §2): точка входа `python -m launch.main` — конфиг больше потолка: смерть с текстом в
stderr без чтения файла целиком; посторонний вывод модуля уходит в stderr, канал stdout стерилен; штатный выход — 0."""
import os

from kernel.channels.kinds import SubtreeReport
from kernel.channels.node import make_protocol
from kernel.launch_config import LAUNCH_CONFIG_MAX_BYTES
from kernel.transport import KIND_OBJECT, ChildProcess
from tests.base import ROOT
from tests.contract.kernel.process_rooms._support import set_dir
from tests.stand.process_rooms._support import CHILD_DEADLINE, ProcessRoomStandCase


class LaunchMainTest(ProcessRoomStandCase):
    async def _run(self, kernel, *arguments):
        child = await ChildProcess.spawn_async(kernel, (kernel.executable, '-m', 'launch.main', *arguments), cwd=ROOT,
                                               name='launch-main')
        self.addAsyncCleanup(child.close_async)
        channel = child.channel()
        received = b''
        while True:
            piece = await channel.pop_bytes_async()
            if piece is None:
                break
            received += piece
        code = await child.wait_async(CHILD_DEADLINE)
        await child.wait_stderr_async(CHILD_DEADLINE)
        return code, received, child.stderr_tail.decode('utf-8', 'replace')

    async def test_config_over_the_ceiling_kills_the_start_with_a_clear_text(self):
        kernel, _ = self.make_channels_kernel()
        folder = self.tmp_dir()
        path = os.path.join(folder, 'error_processing.toml')
        with open(path, 'wb') as stream:
            stream.truncate(LAUNCH_CONFIG_MAX_BYTES + 1)             # разреженный файл: на диске почти ничего
        code, received, stderr = await self._run(kernel, f'--settings_dir={folder}', f'--error_processing={path}')
        self.assertNotEqual(code, 0)
        self.assertIn('error_processing.toml', stderr)
        self.assertIn(str(LAUNCH_CONFIG_MAX_BYTES), stderr)
        self.assertEqual(received, b'')

    async def test_stray_output_goes_to_stderr_and_the_channel_stays_sterile(self):
        kernel, _ = self.make_channels_kernel()
        code, received, stderr = await self._run(kernel, f'--modules={set_dir("printer_set")}',
                                                 '--stdio_protocol=native')
        self.assertEqual(code, 0, stderr)
        self.assertIn('посторонний вывод модуля', stderr)
        # В канале — только единицы протокола: доклад о поддереве при старте (1.15е §2.5), ни байта постороннего.
        decoder = make_protocol(kernel, 'native').decoder()
        units = decoder.feed(received) + decoder.finish()
        self.assertEqual([unit.kind for unit in units], [KIND_OBJECT], 'в канал протокола не попало ни байта постороннего вывода')
        self.assertIsInstance(units[0].value, SubtreeReport)
