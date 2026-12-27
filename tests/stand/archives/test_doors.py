# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Две двери модуля архивов к своей библиотеке (навык content-modules §10): команды оболочки (`.safe_shell/archives.py`
— `zip`, `unzip`, `tar` и родня) и фасад TyphonHeavy (`.facades/` — `zipfile`, `tarfile` и родня) находятся в
служебных подпапках модуля и работают над копией либы модуля.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.stand.safe_shell import _support as shell_support
from tests.stand.safe_shell._support import ShellStandCase
from tests.stand.typhon_heavy import _support as heavy_support
from tests.stand.typhon_heavy._support import HeavyStandCase

ARCHIVES = 'archives'
_SETS = {}


def module_set(owner):
    """Папка набора с копиями модуля-двери (`safe_shell` или `typhon_heavy`) и модуля архивов."""
    if owner not in _SETS:
        import atexit
        folder = tempfile.mkdtemp(prefix=f'fmaos-archives-{owner}-')
        atexit.register(shutil.rmtree, folder, True)
        for name in (owner, ARCHIVES):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SETS[owner] = folder
    return _SETS[owner]


class ShellDoorTest(ShellStandCase):
    async def asyncSetUp(self):
        await super(ShellStandCase, self).asyncSetUp()
        self.kernel = self.make_tools_kernel()
        load_modules(self.kernel, module_set(shell_support.MODULE),
                     {shell_support.MODULE: {'critical': True}, ARCHIVES: {'critical': True}})
        self.room_id, self.root = self.room(self.kernel)
        self.module = importlib.import_module(f'modules.{shell_support.MODULE}.main')
        self.module_state = importlib.import_module(f'modules.{shell_support.MODULE}.state')
        self.work = os.path.realpath(self.tmp_dir())

    async def test_zip_writes_and_unzip_lists(self):
        names = set(self.module_state.COMMANDS)
        self.assertTrue({'zip', 'unzip', 'tar', 'gzip', '7z', 'unrar'} <= names, names)
        self.assertEqual(self.notifications(self.kernel, 'safe_shell.command_load_failed'), ())
        work = self.work
        with open(os.path.join(work, 'note.txt'), 'w', encoding='utf-8') as handle:
            handle.write('hello archive\n')
        text = self.text_of(await self.call(f'zip -q -j {work}/out.zip {work}/note.txt && unzip -l {work}/out.zip',
                                            'zip, unzip', paths=f'{work} rw'))
        self.assertIn('[exit code: 0]', text, text)
        self.assertIn('note.txt', text, text)
        self.assertEqual(self.read('out.zip')[:2], b'PK')


class _ArchiveFacadeCase(HeavyStandCase):
    async def asyncSetUp(self):
        await super(HeavyStandCase, self).asyncSetUp()
        self.kernel = self.make_tools_kernel()
        load_modules(self.kernel, module_set(heavy_support.MODULE),
                     {heavy_support.MODULE: {'critical': True}, ARCHIVES: {'critical': False}})
        self.room_id, self.root = self.room(self.kernel)
        self.module_state = importlib.import_module(f'modules.{heavy_support.MODULE}.state')
        self.work = os.path.realpath(self.tmp_dir())


class FacadeDoorTest(_ArchiveFacadeCase):
    async def test_zipfile_facade_writes_and_reads_back(self):
        await self.catalog_ready()
        path = f'{self.work}/made.zip'
        script = (f'z = zipfile.ZipFile("{path}", "w", zipfile.ZIP_DEFLATED)\nz.writestr("a/b.txt", "hello")\n'
                  f'z.close()\nr = zipfile.ZipFile("{path}")\nnames = r.namelist()\ndata = r.read("a/b.txt")\n'
                  f'r.close()\n[names, data]')
        _, answer = await self.call(script=script, packages='Archives', paths=f'{self.work} rw')
        text = self.text_of(answer)
        self.assertIn('a/b.txt', text, text)
        self.assertIn('hello', text, text)
        self.assertEqual(self.read('made.zip')[:2], b'PK')

    async def test_archives_the_way_a_model_writes(self):
        """`import`, `with`, `tarfile.open`, `extractall` — так, как пишет модель (фасад под TyphonHeavy 0.11)."""
        await self.catalog_ready()
        work = self.work
        with open(os.path.join(work, 'note.txt'), 'w', encoding='utf-8') as stream:
            stream.write('report text\n')
        script = ('import zipfile\nimport tarfile\nimport os\n'
                  f'with zipfile.ZipFile("{work}/a.zip", "w", zipfile.ZIP_DEFLATED) as z:\n'
                  f'    z.write("{work}/note.txt", "docs/note.txt")\n'
                  '    z.writestr("docs/extra.txt", "more")\n'
                  f'with zipfile.ZipFile("{work}/a.zip") as z:\n'
                  '    names = z.namelist()\n'
                  '    sizes = [info.file_size for info in z.infolist()]\n'
                  f'    z.extractall("{work}/out")\n'
                  f'with tarfile.open("{work}/b.tar.gz", "w:gz") as t:\n'
                  f'    t.add("{work}/note.txt", arcname="note.txt")\n'
                  f'with tarfile.open("{work}/b.tar.gz") as t:\n'
                  '    members = t.getnames()\n'
                  f'[sorted(names), sizes[0], members, os.path.exists("{work}/out/docs/note.txt")]')
        _, answer = await self.call(script=script, packages='Archives', paths=f'{work} rw')
        text = self.text_of(answer)
        self.assertIn("[['docs/extra.txt', 'docs/note.txt'], 12, ['note.txt'], True]", text, text)
        self.assertEqual(self.read('b.tar.gz')[:2], b'\x1f\x8b')
