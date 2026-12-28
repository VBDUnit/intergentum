# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сквозной смоук «строки команд картинок, которые агент пишет по памяти» (трасса sandal 09.11: исполнитель строки
падал на каждой): пример `modules/diag_smoke/examples/shell_lines` на настоящей копии системы. Проверяет, что строки
исполняются или получают внятный отказ, градиент, полотно, сведения и склейка работают. Сверяем обе публикации
по данным, фактически попавшим в ленту.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import shutil
import struct
from pathlib import Path

from tests._support import world
from tests.base import ROOT
from tests.stand.diag_smoke._support import SmokeStandCase, body_tokens, trace_kit

EXAMPLE = os.path.join(ROOT, 'modules', 'diag_smoke', 'examples', 'shell_lines')
PNG = b'\x89PNG\r\n\x1a\n'
#: Куда скопировать папку прогона (трасса, разговор, рабочая папка) для разбора глазами: стенд свою стирает.
KEEP_VARIABLE = 'FMAOS_SMOKE_KEEP'


class ShellLinesTest(SmokeStandCase):
    async def test_picture_command_lines_from_memory_run_or_refuse_in_plain_words(self):
        with open(os.path.join(EXAMPLE, 'scenario.toml'), encoding='utf-8') as stream:
            toml = stream.read()
        with open(os.path.join(EXAMPLE, 'script.ty'), encoding='utf-8') as stream:
            script = stream.read()
        folder = self.scenario('shell_lines', toml, script)
        answer = await self.run_scenario(folder)
        [run] = self.run_folders('shell_lines')
        keep = os.environ.get(KEEP_VARIABLE)
        if keep:
            shutil.copytree(run, os.path.join(keep, os.path.basename(run)))
        where = f'{answer}\n--- conversation: {os.path.join(run, "conversation.md")}'
        # Сценарий проверяет рабочую папку и публикацию из SafeShell и Python.
        self.assertIn('SMOKE DONE: missing= exits=9 crashes=0', answer, where)
        work = os.path.join(run, 'workdir')
        for name in ('grad.png', 'white.png', 'pair.png'):
            with open(os.path.join(work, name), 'rb') as stream:
                self.assertEqual(stream.read(8), PNG, name)

        recording, = (p for p in (Path(work) / 'recordings').iterdir() if p.is_dir())
        state = trace_kit().build(str(recording))
        tokens = body_tokens(str(recording))
        agent, = (a for a in (*state.acts.values(), *state.dead.values()) if a.kind == 'agent')
        shell, python = [c for m in agent.feed for c in m.chunks if c.ext == 'png']
        self.assertEqual(world.read_bytes(recording / 'bodies' / f'{tokens[shell.id]}.body'),
                         world.read_bytes(Path(work) / 'white.png'))
        image = world.read_bytes(recording / 'bodies' / f'{tokens[python.id]}.body')
        self.assertEqual(image[:8], PNG)
        self.assertEqual(struct.unpack('>II', image[16:24]), (8, 8))
