# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сквозной смоук «строки команд картинок, которые агент пишет по памяти» (трасса sandal 09.11: исполнитель строки
падал на каждой): пример `modules/diag_smoke/examples/shell_lines` на настоящей копии системы. Проверяет, что строки
исполняются или получают внятный отказ, градиент, полотно, сведения и склейка работают, а объявленная агентом
ленточная точка (`paths: /mnt/temp w`) получает отказ своими словами — и у run_shell_command, и у run_python.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import shutil

from tests.base import ROOT
from tests.stand.diag_smoke._support import SmokeStandCase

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
        # Сверку ведёт сама сценарная «модель»: удачных строк шесть (`convert -list format`, градиент, полотно,
        # `identify -help`, сведения, склейка; `montage -help` печатает справку и выходит с 1, как ImageMagick 6;
        # строка с `echo` — отказ: команды нет в списке); ни одного падения исполнителя; отказ о ленточной точке —
        # у обоих тулов.
        self.assertIn('SMOKE DONE: missing= exits=6 crashes=0 open=2', answer, where)
        work = os.path.join(run, 'workdir')
        for name in ('grad.png', 'white.png', 'pair.png'):
            with open(os.path.join(work, name), 'rb') as stream:
                self.assertEqual(stream.read(8), PNG, name)
