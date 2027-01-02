# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ссылки в путях скрипта (`[links]`, решение владельца 12.11; TyphonHeavy 0.11.1): режим `deny_except` и
папки-исключения. По умолчанию в списке — папка системных шрифтов (`system_fonts`): на Windows у каждого её файла второе
имя в хранилище компонентов, и запрет «файл с несколькими именами» не пускал ни один шрифт. Проверяется на настоящих
ссылках скриптом, как его пишет модель (`with open(...)`): файл с двумя именами в папке-исключении читается, вне
списка — отказ, запись в него — отказ и в папке из списка; символьная ссылка в папке-исключении — только если цель
разрешена (цель читает акт `fs.link.read` модуля работы с файлами через канал ядра файлов; модуля нет — ссылка
отвергается).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from kernel.launch_config import LaunchConfiguration
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.stand.typhon_heavy._support import MODULE, HeavyStandCase

FILES = 'files'
_SETS = {}


def _folder(prefix):
    import atexit
    path = os.path.realpath(tempfile.mkdtemp(prefix=prefix))
    atexit.register(shutil.rmtree, path, True)
    return path


def link_set(with_files):
    """Набор модулей с папкой-исключением в настройках: `(папка набора, папка-исключение, папка вне списка, папка без
    правил)`. Папки живут весь процесс тестов: путь исключения пишется в настройки до загрузки."""
    if with_files not in _SETS:
        folder = _folder('fmaos-heavy-links-')
        excepted, plain, outside = _folder('fmaos-excepted-'), _folder('fmaos-plain-'), _folder('fmaos-outside-')
        for name in (MODULE, FILES) if with_files else (MODULE,):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        if with_files:
            # Стенд не создаёт рабочую папку в настоящих «Документах» пользователя.
            settings = os.path.join(folder, FILES, 'settings.toml')
            with open(settings, encoding='utf-8') as handle:
                text = handle.read()
            with open(settings, 'w', encoding='utf-8') as handle:
                handle.write(text.replace('override = ""', f'override = {plain!r}'))
        settings = os.path.join(folder, MODULE, 'settings.toml')
        with open(settings, encoding='utf-8') as handle:
            text = handle.read()
        assert 'exceptions = ["system_fonts"]' in text, 'умолчание списка исключений сменилось — поправить стенд'
        with open(settings, 'w', encoding='utf-8') as handle:
            handle.write(text.replace('exceptions = ["system_fonts"]', f'exceptions = ["system_fonts", {excepted!r}]'))
        for place in (excepted, plain):
            with open(os.path.join(place, 'a.txt'), 'w', encoding='utf-8') as handle:
                handle.write('two names')
            os.link(os.path.join(place, 'a.txt'), os.path.join(place, 'b.txt'))
        with open(os.path.join(outside, 'secret.txt'), 'w', encoding='utf-8') as handle:
            handle.write('secret')
        os.symlink(os.path.join(excepted, 'a.txt'), os.path.join(excepted, 'inside.txt'))
        os.symlink(os.path.join(outside, 'secret.txt'), os.path.join(excepted, 'away.txt'))
        _SETS[with_files] = (folder, excepted, plain, outside)
    return _SETS[with_files]


class LinksCase(HeavyStandCase):
    WITH_FILES = False

    async def asyncSetUp(self):
        await super(HeavyStandCase, self).asyncSetUp()
        folder, self.excepted, self.plain, self.outside = link_set(self.WITH_FILES)
        self.kernel = self.make_tools_kernel(launch=LaunchConfiguration(settings_dir=self.tmp_dir('settings-')))
        table = {MODULE: {'critical': True}}
        if self.WITH_FILES:
            table[FILES] = {'critical': True}
        load_modules(self.kernel, folder, table)
        self.room_id, self.root = self.room(self.kernel)
        self.module_state = importlib.import_module(f'modules.{MODULE}.state')
        self.work = os.path.realpath(self.tmp_dir())

    async def read_text(self, path, paths):
        _, answer = await self.call(script=f'with open("{path}") as f:\n    text = f.read()\n"got:" + text',
                                    paths=paths)
        return self.text_of(answer)


class HardLinksTest(LinksCase):
    async def test_default_list_is_the_system_font_folder_and_the_mode_is_deny_except(self):
        access = importlib.import_module(f'modules.{MODULE}.access')
        self.assertEqual(self.module_state.SETTINGS.links.mode, 'deny_except')
        found = access.link_exceptions()
        if self.module_state.FONTS is not None:
            self.assertEqual(found[0], self.module_state.FONTS.root.rstrip('/'))
        self.assertEqual(found[-1], self.excepted)

    async def test_file_with_two_names_reads_in_an_exception_folder(self):
        text = await self.read_text(f'{self.excepted}/b.txt', f'{self.excepted} r')
        self.assertIn('got:two names', text, text)

    async def test_file_with_two_names_is_refused_outside_the_list(self):
        text = await self.read_text(f'{self.plain}/b.txt', f'{self.plain} r')
        self.assertNotIn('got:', text, text)
        self.assertIn('Error while running', text, text)

    async def test_writing_a_file_with_two_names_is_refused_even_in_an_exception_folder(self):
        _, answer = await self.call(script=f'with open("{self.excepted}/b.txt", "w") as f:\n    f.write("changed")\n1',
                                    paths=f'{self.excepted} rw')
        text = self.text_of(answer)
        self.assertIn('Error while running', text, text)
        with open(os.path.join(self.excepted, 'a.txt'), encoding='utf-8') as handle:
            self.assertEqual(handle.read(), 'two names')

    async def test_symbolic_link_is_refused_without_the_files_module(self):
        text = await self.read_text(f'{self.excepted}/inside.txt', f'{self.excepted} r')
        self.assertNotIn('got:', text, text)


class SymbolicLinksTest(LinksCase):
    WITH_FILES = True

    async def test_redundant_feed_declaration_allows_execution(self):
        path = f'/mnt/attachments_in_feed_as_files/{self.root.value}'
        _, answer = await self.call(script='1', paths=f'{path} rw')
        self.assertIn('1', self.text_of(answer))
        for separator in (' ', ':'):
            script = f'with open("{path}/blocked.txt", "w") as f:\n    f.write("blocked")'
            _, answer = await self.call(script=script, paths=path + separator + 'rw')
            text = self.text_of(answer)
            self.assertIn('Error while running', text)
            self.assertEqual(text.count('In paths, interpreted'), int(separator == ':'), text)

    async def test_symbolic_link_with_an_allowed_target_reads(self):
        text = await self.read_text(f'{self.excepted}/inside.txt', f'{self.excepted} r')
        self.assertIn('got:two names', text, text)

    async def test_symbolic_link_with_a_target_outside_the_rules_is_refused(self):
        text = await self.read_text(f'{self.excepted}/away.txt', f'{self.excepted} r')
        self.assertNotIn('secret', text, text)
        self.assertIn('Error while running', text, text)

    async def test_makedirs_creates_declared_subtree_in_a_virtual_volume(self):
        volume = '/heavy-makedirs'
        _, created = await self.call('create_global_disk', name=volume, size='64MB')
        self.assertIn(volume, self.text_of(created))
        for name, separator in [('drafts', ' '), ('other', '\n')]:
            path = f'{volume}/{name}/word/_rels'
            script = f'import os\nos.makedirs({path!r}, exist_ok=True)\nos.path.isdir({path!r})'
            _, answer = await self.call(script=script, paths=f'{volume}/{name}{separator}rw')
            self.assertEqual(self.script_output(answer, 'value'), ['True'], self.text_of(answer))
