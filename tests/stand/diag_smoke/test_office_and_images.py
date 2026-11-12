# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сквозной смоук «агент делает документы и картинки сам» (решения владельца 10.11 и 11.11): пример
`modules/diag_smoke/examples/office_and_images` на настоящей копии системы. Сценарная модель грузит навыки и пишет
скрипты run_python так, как их пишет модель (трассы obsidian и shepherd 09.11): Word из markdown, Excel с правкой
ячеек, PowerPoint, pdf с чтением, картинка с кириллицей, анимация, файл из скрипта; и строки run_shell_command
(`convert`, `identify`, `qrencode`, `zbarimg`). Файлы ложатся в рабочую папку копии.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import shutil
import zipfile

from tests.base import ROOT
from tests.stand.diag_smoke._support import SmokeStandCase

EXAMPLE = os.path.join(ROOT, 'modules', 'diag_smoke', 'examples', 'office_and_images')
FILES = ('readme.md', 'readme_py.docx', 'smoke.xlsx', 'smoke.pptx', 'smoke.pdf', 'label.png', 'orbit.gif',
         'thumb.jpg', 'smoke_shell.png', 'qr.png')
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
        where = f'{answer}\n--- conversation: {os.path.join(folder, "conversation.md")}'
        # Сверку ведёт сама сценарная «модель»: в её ленте — ответы тулов; нет метки шага или есть ошибка скрипта —
        # она это перечисляет в последней реплике.
        self.assertIn('SMOKE DONE: missing= errors=0 grants=0', answer, where)
        work = os.path.join(folder, 'workdir')
        missing = [name for name in FILES if not os.path.isfile(os.path.join(work, name))]
        self.assertEqual(missing, [], where)
        for name, part in (('readme_py.docx', 'word/document.xml'), ('smoke.xlsx', 'xl/workbook.xml'),
                           ('smoke.pptx', 'ppt/presentation.xml')):
            with zipfile.ZipFile(os.path.join(work, name)) as archive:
                self.assertIn(part, archive.namelist(), name)
        signatures = {'smoke.pdf': b'%PDF-', 'label.png': PNG, 'smoke_shell.png': PNG, 'qr.png': PNG,
                      'orbit.gif': b'GIF89a', 'thumb.jpg': b'\xff\xd8\xff'}
        for name, signature in signatures.items():
            with open(os.path.join(work, name), 'rb') as stream:
                self.assertEqual(stream.read(len(signature)), signature, name)
        self.assertIn('passed', answer)
