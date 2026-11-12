# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ссылки в путях команд (`[links]`, решение владельца 12.11; SafeShell 0.7.0): режим `deny_except` и папки-исключения.
По умолчанию в списке — папка системных шрифтов (`system_fonts`): на Windows у каждого её файла второе имя в хранилище
компонентов, и запрет «файл с несколькими именами» не пускал ни один шрифт. Проверяется на настоящих ссылках: файл с
двумя именами в папке-исключении читается, вне списка — отказ, запись в него — отказ и в папке из списка; символьная
ссылка в папке-исключении — только если цель разрешена (цель читает акт `fs.link.read` модуля работы с файлами; модуля
нет — ссылка отвергается).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from kernel.launch_config import LaunchConfiguration
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.stand.safe_shell._support import MODULE, ShellStandCase

FILES = 'files'
_SETS = {}


def _folder(prefix):
    import atexit
    path = os.path.realpath(tempfile.mkdtemp(prefix=prefix))
    atexit.register(shutil.rmtree, path, True)
    return path


def link_set(with_files):
    """Набор модулей с папкой-исключением в настройках оболочки: `(папка набора, папка-исключение, папка вне списка,
    папка без правил)`. Папки — живые на весь процесс тестов: путь исключения пишется в настройки до загрузки."""
    if with_files not in _SETS:
        folder = _folder('fmaos-shell-links-')
        excepted, plain, outside = _folder('fmaos-excepted-'), _folder('fmaos-plain-'), _folder('fmaos-outside-')
        for name in (MODULE, FILES) if with_files else (MODULE,):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        settings = os.path.join(folder, MODULE, 'settings.toml')
        with open(settings, encoding='utf-8') as handle:
            text = handle.read()
        assert 'exceptions = ["system_fonts"]' in text, 'умолчание списка исключений сменилось — поправить стенд'
        with open(settings, 'w', encoding='utf-8') as handle:
            handle.write(text.replace('exceptions = ["system_fonts"]', f'exceptions = ["system_fonts", {excepted!r}]'))
        for place in (excepted, plain):
            with open(os.path.join(place, 'a.txt'), 'w', encoding='utf-8') as handle:
                handle.write('two names\n')
            os.link(os.path.join(place, 'a.txt'), os.path.join(place, 'b.txt'))
        with open(os.path.join(outside, 'secret.txt'), 'w', encoding='utf-8') as handle:
            handle.write('secret\n')
        os.symlink(os.path.join(excepted, 'a.txt'), os.path.join(excepted, 'inside.txt'))
        os.symlink(os.path.join(outside, 'secret.txt'), os.path.join(excepted, 'away.txt'))
        _SETS[with_files] = (folder, excepted, plain, outside)
    return _SETS[with_files]


class LinksCase(ShellStandCase):
    WITH_FILES = False

    async def asyncSetUp(self):
        await super(ShellStandCase, self).asyncSetUp()
        folder, self.excepted, self.plain, self.outside = link_set(self.WITH_FILES)
        self.kernel = self.make_tools_kernel(launch=LaunchConfiguration(settings_dir=self.tmp_dir('settings-')))
        table = {MODULE: {'critical': True}}
        if self.WITH_FILES:
            table[FILES] = {'critical': True}
        load_modules(self.kernel, folder, table)
        self.room_id, self.root = self.room(self.kernel)
        self.module = importlib.import_module(f'modules.{MODULE}.main')
        self.module_state = importlib.import_module(f'modules.{MODULE}.state')
        self.work = os.path.realpath(self.tmp_dir())

    async def cat(self, path, paths):
        return self.text_of(await self.call(f'cat {path}', 'cat', paths=paths))


class HardLinksTest(LinksCase):
    async def test_default_list_is_the_system_font_folder_and_the_mode_is_deny_except(self):
        shell = importlib.import_module(f'modules.{MODULE}.shell')
        settings = self.module_state.SETTINGS.links
        self.assertEqual(settings.mode, 'deny_except')
        found = shell.link_exceptions()
        if self.module_state.FONTS is not None:
            self.assertEqual(found[0], self.module_state.FONTS.root)
        self.assertEqual(found[-1], self.excepted)

    async def test_file_with_two_names_reads_in_an_exception_folder(self):
        text = await self.cat(f'{self.excepted}/b.txt', f'{self.excepted} r')
        self.assertIn('two names', text, text)
        self.assertIn('[exit code: 0]', text, text)

    async def test_file_with_two_names_is_refused_outside_the_list(self):
        text = await self.cat(f'{self.plain}/b.txt', f'{self.plain} r')
        self.assertNotIn('two names', text, text)
        self.assertNotIn('[exit code: 0]', text, text)

    async def test_writing_a_file_with_two_names_is_refused_even_in_an_exception_folder(self):
        text = self.text_of(await self.call(f'echo changed > {self.excepted}/b.txt', 'echo', paths=f'{self.excepted} rw'))
        self.assertNotIn('[exit code: 0]', text, text)
        with open(os.path.join(self.excepted, 'a.txt'), encoding='utf-8') as handle:
            self.assertEqual(handle.read(), 'two names\n')

    async def test_an_exception_folder_does_not_open_access(self):
        text = await self.cat(f'{self.excepted}/b.txt', f'{self.work} r')
        self.assertNotIn('two names', text, text)

    async def test_symbolic_link_is_refused_without_the_files_module(self):
        text = await self.cat(f'{self.excepted}/inside.txt', f'{self.excepted} r')
        self.assertNotIn('two names', text, text)
        self.assertNotIn('[exit code: 0]', text, text)


class SymbolicLinksTest(LinksCase):
    WITH_FILES = True

    async def test_symbolic_link_with_an_allowed_target_reads(self):
        text = await self.cat(f'{self.excepted}/inside.txt', f'{self.excepted} r')
        self.assertIn('two names', text, text)
        self.assertIn('[exit code: 0]', text, text)

    async def test_symbolic_link_with_a_target_outside_the_rules_is_refused(self):
        text = await self.cat(f'{self.excepted}/away.txt', f'{self.excepted} r')
        self.assertNotIn('secret', text, text)
        self.assertNotIn('[exit code: 0]', text, text)
