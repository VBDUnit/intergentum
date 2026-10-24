# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Глобальные виртуальные диски на настоящих процессах (модуль files, заход 3; решения владельца 23.10): родитель —
`python -m launch.main` с настоящим bootstrap, модулем files и фикстурой `stand_vdisk`; он головной процесс — хозяин
всех глобальных дисков. Процессная комната — второй настоящий процесс с тем же набором. Ребёнок подключается к диску
родителя (тот же сегмент разделяемой памяти машины), читает записанное родителем, пишет своё и просит головной создать
ещё один глобальный диск — родитель видит и запись, и диск.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import shutil

from tests.base import ROOT
from tests.stand.bootstrap._support import BootstrapStandCase

FILES_DIR = os.path.join(ROOT, 'modules', 'files')


class GlobalDisksAcrossProcessesTest(BootstrapStandCase):
    def files_set(self):
        modules, settings = self.module_set(root={'kind': 'agent', 'task': 'стенд дисков'},
                                            extra=('stand_rooms', 'stand_vdisk'))
        target = os.path.join(modules, 'files')
        shutil.copytree(FILES_DIR, target, ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        workspace = os.path.join(os.path.dirname(modules), 'workspace')
        os.makedirs(workspace)
        path = os.path.join(target, 'settings.toml')
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write(text.replace('override = ""', f'override = {workspace!r}', 1))
        return modules, settings

    async def test_child_attaches_reads_writes_and_asks_the_head_to_create(self):
        kernel, _ = self.make_channels_kernel()
        modules, settings = self.files_set()
        parent = await self.spawn(kernel, modules, settings)
        received = []
        await self.lines_until(parent, lambda lines: 'стенд дисков' in lines, received)
        await self.say(parent, 'vdisk')
        await self.lines_until(parent, lambda lines: any(line.startswith('vdisk:') for line in lines), received)
        result = next(line for line in received if line.startswith('vdisk:'))
        self.assertIn('ребёнок прочёл: от родителя', result, 'ребёнок видит запись родителя: тот же сегмент памяти')
        self.assertIn('made=True', result, 'диск, о котором попросил ребёнок, создан у головного процесса')
        await parent.channel().close_write_async()
        code, stderr = await self.finish(parent)
        self.assertEqual(code, 0, stderr)
