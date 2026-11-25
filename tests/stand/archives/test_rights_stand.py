# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Права тулов модуля архивов, наборы `look` и `change` — настоящие ограничения (решение владельца 02.11: «безобидных
аргументов не бывает»; генератор — `tools/rights_trees/archives.py`). В блок `tool-grants` навыка `archives-basics` их
переносит генератор навыков (сверка — `tools/rights_trees/skills.py --check`); ролей модуль не держит (роли-операторы
сняты 06.11).

Стенд грузит модули архивов, файлов, базовых тулов и инференса (тулы прав и утверждения `archive.*`, `path.*`) и
проверяет каждое право обоих наборов:
- `const.true` нет, каждое ограничение загружается строго (как его загрузит распознаватель), тул права существует;
- по каждому аргументу — не меньше пяти легитимных значений проходят и не меньше пяти нелегитимных отвергаются, края —
  по своей стороне границы;
- умолчание необязательного аргумента тула проходит ограничение (проверяется значение, которое получит тул);
- пределы, которые на стенде не набрать байтами (распакованный объём, число членов), — на том же дереве с порогом
  поменьше.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import io
import os
import shutil
import tarfile
import tempfile
import zipfile

from kernel.entities.activity import AgentActivityParams
from kernel.entities.chunks import TextChunk
from kernel.launch_config import LaunchConfiguration
from kernel.lib.strict_yaml import loads
from kernel.rules import CheckContext
from tests._support.frames import as_activity, as_module
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase
from tests.stand.archives._support import FIXTURES, zip_bytes
from tools.rights_trees import archives as generator

MODULES = ('archives', 'files', 'basic_tools', 'inference')
#: Шапка блока ядра по умолчанию (`kernel/settings.py`, `block_header_size`).
HEADER = 4096
LONG = 'x' * 4400


def _many(n, line='a'):
    return '\n'.join([line] * n)


#: Вид аргумента → (пропускает, отвергает); строки «@…» подставляются на стенде (чанки, пути рабочей папки).
CASES = {
    'archive': (['@zip', '@targz', '@rar5', '@7z_aes', '@ar_empty', '@zip_empty', '@nested'],
                ['@png', '@pk4', '@empty_bin', '@pdf', '@two_zips', '@text_pk', '@chunks0', 'abc']),
    'archive_extract': (['@zip', '@targz', '@rar5', '@7z_aes', '@rar5_enc', '@zip_empty', '@nested', '@evil'],
                        ['@png', '@pk4', '@empty_bin', '@pdf', '@two_zips', '@text_pk', '@chunks0', 'abc']),
    'password': (['TestPass123', '12345', 'пароль с пробелами', 'a', 'x' * 256, 'p@$$w0rd!"#\\'],
                 ['', 'x' * 257, 'a\nb', 'a\x00b', 'tab\tpw', 'del\x7f']),
    'flag': (['true', 'false', 'TRUE', 'False', 'fAlSe'], ['yes', '1', 'да', ' true', 'truee', '', 'on']),
    'max_depth': (['', '1', '2', '5', '64', '09'],
                  ['0', '65', '+3', '1_0', '٣', '2.5', 'inf', '-1', '100', ' 3', '064']),
    'members': (['', 'docs/*.pdf', 'src/', 'a.txt\nb.txt', '*', 'docs/*.pdf\n', 'Отчёт 2026.docx', 'm' * 4096,
                 _many(64)],
                ['\n', 'a\rb', 'a\x00', 'a\u202eb', 'm' * 4097, _many(65), 'a\u2028b', 'a\x85b']),
    'strip_prefix': (['', 'frames', 'frames/', 'frames/inside', 'Пролёт камеры/04/', 'n' * 255 + '/'],
                     ['/frames', 'C:/frames', '../frames', 'frames/../other', 'frames//', 'frames/./other',
                      'frames\\inside', 'frames*/', 'frames\n', 'frames/CON/', 'n' * 256]),
    # существующая папка — законна (решение владельца 03.11: `out`, сама рабочая папка); существующий файл — нет
    'extract_dest': (['', 'new', 'unpacked/2026', './x', 'a b/c', '@workdir/x', 'Отчёт/распаковано',
                      '/mnt/attachments_in_feed_as_files/agent_fixture/temp/unpacked', 'out', '.', '@workdir', 'out/..'],
                     ['/etc', ' /etc', '/etc ', '../x', '   ', 'a\n/etc', 'a\r/etc', '\u00a0/etc', 'out/r.txt',
                      '@workdir/out/r.txt', '/tmp']),
    'files': (['@bin3', '@zip', '@empty_bin', '@chunks2', '@chunks64', '@text'],
              ['@chunks65', '@chunks0', 'abc', '', '@chunks92']),
    'paths': (['', 'out', 'out/r.txt', 'out\nout/r.txt', 'out/r.txt\n', '@workdir/out', 'new file.txt',
               '/mnt/attachments_in_feed_as_files/agent_fixture/temp/x', _many(64, 'out')],
              ['/etc/passwd', ' /etc/passwd', 'a\r/etc/passwd', 'out\n/etc', '\n', '../x', 'a\u2028/etc',
               _many(65, 'out'), 'a\x0b/etc', 'out\n ../x', '/tmp']),
    'names': (['', 'report.zip', 'docs/a.txt', 'a\nb', 'Отчёт.docx', 'src', 'my file.txt', 'con2.txt',
               _many(128, 'n')],
              ['/etc/x', '../x', 'a/../b', 'a\\..\\b', 'CON', 'con.txt', 'a.', 'a ', 'x:y', 'a\n\nb', 'a//b', 'a/',
               'C:/x', 'a\u202egnp.exe', 'a\n', _many(129, 'n'), 'n' * 256, 'a\rb']),
    'format': (['zip', 'tar', 'tar.gz', 'TAR.XZ', 'gz', 'bz2', 'xz', 'tar.bz2'],
               ['7z', 'rar', 'tgz', ' zip', 'zip ', '', 'tar.zst', 'zip;rm']),
    'create_dest': (['', 'report.zip', 'out/r.tar.gz', 'a.tgz', 'x.TAR', 'b.xz', '@workdir/a.zip',
                     '/mnt/attachments_in_feed_as_files/agent_fixture/temp/a.zip', 'out/r.txt.zip'],
                    ['/tmp/a.zip', ' /tmp/a.zip', 'main.py', 'a.zip/..', '../a.zip', '.bashrc', 'zip', 'a.zip ',
                     'a\n.zip', '@workdir/../a.zip']),
    'text': (['Готово.', 'а\nб\nв', 'x' * 19000, 'Привет 👋', '?', 'x' * 19920],
             ['', 'x' * 19921, 'x' * 199205, LONG * 10, 'y' * 92050]),
    'chunks': (['@text', '@chunks2', '@chunks16', '@empty_bin', '@bin3'],
               ['@chunks17', '@chunks92', '', 'abc', '@chunks0']),
    'variants': (['да\nнет', '\n'.join('abcdefghi'), 'x' * 205, 'A\nB\nC', 'один вариант', '\n'.join(['y' * 205] * 9)],
                 ['\n'.join('abcdefghij'), 'x' * 206, '', _many(1992), 'x' * 2000]),
    'answer': (['Готово: файл report.md', 'x' * 50000, 'x' * 92050, '| a | b |\n|---|---|', 'Done.'],
               ['', 'x' * 92051, 'x' * 199205, LONG * 30, 'y' * 100000]),
}

#: (тул, аргумент) → вид примеров; нет в таблице — вид — имя аргумента.
KIND = {('finish_task', 'attachments'): 'chunks', ('archive_extract', 'archive_path'): 'archive_extract', ('archive_extract', 'dest'): 'extract_dest',
        ('archive_create', 'dest'): 'create_dest', ('archive_list', 'archive_path'): 'archive',
        ('archive_tree', 'archive_path'): 'archive', ('archive_test', 'archive_path'): 'archive',
        ('archive_list', 'recursive'): 'flag', ('archive_tree', 'recursive'): 'flag',
        ('archive_tree', 'dirs_only'): 'flag', ('archive_extract', 'overwrite'): 'flag',
        ('archive_create', 'overwrite'): 'flag', ('get_alive_parent_id', 'agents'): 'flag',
        ('get_alive_parent_id', 'tools'): 'flag'}
#: Уже ограниченные утверждением ядра о родословной — проверяются тестами модуля ролей.
OWN_TESTS = {('send_message', 'target_activity_id')}


def _rights(name):
    return loads(generator.render(generator.TREES[name]))[0]['tools']


def _fixture(name):
    with open(os.path.join(FIXTURES, name), 'rb') as handle:
        return handle.read()


def _tar_gz():
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w:gz') as sink:
        info = tarfile.TarInfo('a.txt')
        info.size = 3
        sink.addfile(info, io.BytesIO(b'abc'))
    return out.getvalue()


def _empty_zip():
    out = io.BytesIO()
    zipfile.ZipFile(out, 'w').close()
    return out.getvalue()


class ArchivesRightsStand(SnapshotsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        folder = tempfile.mkdtemp(prefix='archives-rights-')
        self.addCleanup(shutil.rmtree, folder, True)
        modules = os.path.join(folder, 'modules')
        os.makedirs(modules)
        for name in MODULES:
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(modules, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        workdir = os.path.join(folder, 'workspace')
        os.makedirs(os.path.join(workdir, 'out'))
        with open(os.path.join(workdir, 'out', 'r.txt'), 'w', encoding='utf-8') as stream:
            stream.write('r')
        settings = os.path.join(modules, 'files', 'settings.toml')
        with open(settings, encoding='utf-8') as stream:
            text = stream.read()
        with open(settings, 'w', encoding='utf-8') as stream:
            stream.write(text.replace('override = ""', f'override = {workdir!r}', 1))
        # шапка блока — как у ядра по умолчанию (4 КБ): распознавание архива читает 512 байт шапки синхронно
        self.kernel = self.make_snapshot_kernel(launch=LaunchConfiguration(settings_dir=self.tmp_dir('s-')),
                                                block_header_size=HEADER)
        load_modules(self.kernel, modules, {})
        self.addAsyncCleanup(self._shutdown)
        self.workdir = importlib.import_module('modules.files.public.api').working_dir()
        acts = self.kernel.activities
        with as_module('tester'):
            room = acts.kernel_create_agent_room_atomic(None, AgentActivityParams())
            root = acts.kernel_get_activity_info_atomic(room).root_activity_id
        with as_activity('tester', root, room):
            created = acts.kernel_create_agent_activity_atomic(room, AgentActivityParams())
        self.caller = getattr(created, 'id', created)
        self.table = self._chunks()

    async def _shutdown(self):
        await self.kernel.multimodal.shutdown_pool_async(emergency=True)
        await self.kernel.kernel_shutdown_async(0)

    def _binary(self, data, extension='bin'):
        with as_module('tester'):
            return self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data, extension=extension)

    def _chunks(self):
        text = TextChunk('a')
        zipped = self._binary(zip_bytes({'docs/readme.txt': b'hello', 'data/n.csv': b'a,b\n1,2\n', 'empty/': b''}),
                              'zip')
        bin3 = self._binary(b'abc')
        return {
            '@zip': zipped, '@targz': self._binary(_tar_gz(), 'gz'), '@rar5': self._binary(_fixture('sample_rar5.rar'),
                                                                                           'rar'),
            '@rar5_enc': self._binary(_fixture('r5_enc_data.rar'), 'rar'),
            '@7z_aes': self._binary(_fixture('sample_7z_aes.7z'), '7z'), '@nested': self._binary(_fixture('nested.zip'),
                                                                                                 'zip'),
            '@evil': self._binary(_fixture('evil.zip'), 'zip'), '@ar_empty': self._binary(b'!<arch>\n', 'a'),
            '@zip_empty': self._binary(_empty_zip(), 'zip'), '@png': self._binary(b'\x89PNG\r\n\x1a\n' + b'0' * 92,
                                                                                   'png'),
            '@pk4': self._binary(b'PK\x03\x04', 'zip'), '@empty_bin': self._binary(b''),
            '@pdf': self._binary(b'%PDF-1.4\n' + b'0' * 92, 'pdf'), '@two_zips': (zipped, zipped),
            '@text_pk': TextChunk('PK\x03\x04' + 'x' * 600), '@text': text, '@bin3': bin3, '@chunks0': (),
            '@chunks2': (text, bin3), '@chunks16': (text,) * 16, '@chunks17': (text,) * 17,
            '@chunks64': (bin3,) * 64, '@chunks65': (bin3,) * 65, '@chunks92': (text,) * 92,
        }

    def value(self, sample):
        if not isinstance(sample, str) or not sample.startswith('@'):
            return sample
        if sample.startswith('@workdir'):
            return self.workdir + sample[len('@workdir'):]
        return self.table[sample]

    def root(self, tool, argument, value):
        """Корень проверки: значение; у права с `uses` — словарь `{value, …}` (как его соберёт распознаватель)."""
        uses = generator.USES.get((tool, argument))
        if not uses:
            return value
        return {'value': value, **{used: self.table['@zip'] for used in uses}}

    async def check(self, tree, value):
        with as_module('tester'):
            return await self.kernel.rules.kernel_check_assertion_tree_async(tree, value,
                                                                              CheckContext(caller=self.caller))

    def parse(self, text, where):
        with as_module('tester'):
            tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(text, 'yaml', name=where, strict=True)
        self.assertEqual(tree.issues, (), where)
        return tree

    def tool(self, name):
        with as_module('tester'):
            found = self.kernel.tools.kernel_find_tool_atomic(name, False)
        self.assertIsNotNone(found, f'право на тул «{name}», которого нет в системе')
        return found[0]

    async def test_every_right_is_a_real_constraint(self):
        problems = []
        checked = 0
        for rel in generator.TREES:
            for right in _rights(rel):
                info = self.tool(right['tool'])
                declared = {argument.name: argument for argument in info.arguments}
                for argument, spec in (right.get('arguments') or {}).items():
                    where = f'{rel}: {right["tool"]}.{argument}'
                    self.assertIn(argument, declared, f'{where}: у тула нет такого аргумента')
                    text = spec['constraint']
                    self.assertNotIn('const.true', text, where)
                    tree = self.parse(text, where)
                    if (right['tool'], argument) in OWN_TESTS:
                        continue
                    accept, reject = CASES[KIND.get((right['tool'], argument), argument)]
                    self.assertGreaterEqual(len(accept), 5, where)
                    self.assertGreaterEqual(len(reject), 5, where)
                    for sample, want in [(s, True) for s in accept] + [(s, False) for s in reject]:
                        got = await self.check(tree, self.root(right['tool'], argument, self.value(sample)))
                        checked += 1
                        if (got is True) != want:
                            problems.append(f'{where}: {str(sample)[:40]!r} → {"пропущено" if got is True else got}')
                    default = declared[argument].default
                    if default is not None:
                        got = await self.check(tree, self.root(right['tool'], argument, default))
                        if got is not True:
                            problems.append(f'{where}: умолчание {default!r} не проходит: {got}')
        self.assertEqual(problems, [], '\n'.join(problems))
        self.assertGreater(checked, 300, 'проверок слишком мало — примеры не подставились')

    async def test_unpacked_size_ceiling(self):
        """Предел распакованного у `archive_extract` — на пороге 10 байт: zip на 13 байт — провал; архив, чьё
        оглавление без распаковки не видно, — проход по страховочной ветке."""
        text = generator.ARCHIVE_EXTRACT.replace(f'max: {generator.UNPACKED_MAX}', 'max: 10')
        self.assertNotEqual(text, generator.ARCHIVE_EXTRACT)
        tree = self.parse(text, 'archive_extract.archive_path (порог 10)')
        self.assertIsNot(await self.check(tree, self.table['@zip']), True)
        self.assertIs(await self.check(tree, self.table['@zip_empty']), True)
        small = self._binary(zip_bytes({'a.txt': b'0123456789'}), 'zip')
        self.assertIs(await self.check(tree, small), True)

    async def test_disk_member_ceiling(self):
        """Предел файлов при распаковке на диск — на пороге 2: zip из трёх файлов — провал для новой папки, пустой
        `dest` (в ленту) — проход при любом архиве."""
        text = generator.EXTRACT_DEST.replace(f'max: {generator.DISK_MEMBERS_MAX}', 'max: 2')
        self.assertNotEqual(text, generator.EXTRACT_DEST)
        tree = self.parse(text, 'archive_extract.dest (порог 2)')
        many = self._binary(zip_bytes({'a.txt': b'a', 'b.txt': b'b', 'c.txt': b'c'}), 'zip')
        two = self._binary(zip_bytes({'a.txt': b'a', 'b.txt': b'b'}), 'zip')
        got = await self.check(tree, {'value': 'new', 'archive_path': many})
        self.assertIsNot(got, True, got)
        self.assertIs(await self.check(tree, {'value': 'new', 'archive_path': two}), True)
        self.assertIs(await self.check(tree, {'value': '', 'archive_path': many}), True)
        empty = {'value': 'new', 'archive_path': self.table['@zip_empty']}
        self.assertIsNot(await self.check(tree, empty), True, 'пустой архив на диск — распаковывать нечего')
