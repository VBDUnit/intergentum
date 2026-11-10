# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сквозной смоук «агент делает документы и картинки сам» (решение владельца 10.11): пример
`modules/diag_smoke/examples/office_and_images` на настоящей копии системы. Сценарная модель грузит навыки, пишет
скрипты run_python (Word, Excel, PowerPoint пакетом Documents, картинку пакетом Pillow, текстовый файл — `open`
скрипта) и строки run_shell_command (`convert`, `qrencode`); файлы ложатся в рабочую папку копии.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import shutil
import zipfile

from tests.base import ROOT
from tests.stand.diag_smoke._support import SmokeStandCase

EXAMPLE = os.path.join(ROOT, 'modules', 'diag_smoke', 'examples', 'office_and_images')
FILES = ('smoke.docx', 'smoke.xlsx', 'smoke.pptx', 'smoke_py.png', 'notes.txt', 'smoke_shell.png', 'qr.png')
PNG = b'\x89PNG\r\n\x1a\n'
#: Куда скопировать папку прогона (трасса, разговор, рабочая папка) для разбора глазами: стенд свою стирает.
KEEP_VARIABLE = 'FMAOS_SMOKE_KEEP'


class OfficeAndImagesTest(SmokeStandCase):
    async def test_the_agent_makes_office_files_and_pictures_by_scripts_and_commands(self):
        with open(os.path.join(EXAMPLE, 'scenario.toml'), encoding='utf-8') as stream:
            toml = stream.read()
        with open(os.path.join(EXAMPLE, 'script.ty'), encoding='utf-8') as stream:
            script = stream.read()
        answer = await self.run_scenario(self.scenario('office_and_images', toml, script))
        [folder] = self.run_folders('office_and_images')
        keep = os.environ.get(KEEP_VARIABLE)
        if keep:
            shutil.copytree(folder, os.path.join(keep, os.path.basename(folder)))
        work = os.path.join(folder, 'workdir')
        missing = [name for name in FILES if not os.path.isfile(os.path.join(work, name))]
        self.assertEqual(missing, [], f'{answer}\n--- conversation: {os.path.join(folder, "conversation.md")}')
        for name, part in (('smoke.docx', 'word/document.xml'), ('smoke.xlsx', 'xl/workbook.xml'),
                           ('smoke.pptx', 'ppt/presentation.xml')):
            with zipfile.ZipFile(os.path.join(work, name)) as archive:
                self.assertIn(part, archive.namelist(), name)
        for name in ('smoke_py.png', 'smoke_shell.png', 'qr.png'):
            with open(os.path.join(work, name), 'rb') as stream:
                self.assertEqual(stream.read(8), PNG, name)
        with open(os.path.join(work, 'notes.txt'), encoding='utf-8') as stream:
            self.assertEqual(stream.read(), 'made by the script\n')
        self.assertIn('passed', answer)
