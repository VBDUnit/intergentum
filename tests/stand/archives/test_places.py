# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Где тулы архивов трогают диск. Место путей `paths` и `dest` судит распознаватель по праву агента на тул (генератор
`tools/rights_trees/archives.py`, `PLACE`; проверка — `test_rights_stand.py`), своей проверки места у тулов нет (ТЗ
`TZ_files_one_door.md` §5, решение владельца 09.11). Здесь: путь, уходящий за базу (`../`), — отказ канонизации;
недостающие папки `dest` создаёт модуль файлов; обход папки у `archive_create` не уходит по символьной ссылке наружу и
не ходит по кругу; опасное и повторное имя члена — отказ текстом, не ошибка тула; `overwrite=false` не затирает чужой
файл.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import shutil
import tempfile

from kernel.launch_config import LaunchConfiguration
from kernel.workers import WORKER_ACQUIRED
from tests._support.settings import current_settings_path
from tests.stand.archives._support import ArchivesStandCase, zip_bytes


class PlacesStand(ArchivesStandCase):
    def outside(self):
        folder = tempfile.mkdtemp(prefix='archives-outside-')
        self.addCleanup(shutil.rmtree, folder, True)
        with open(os.path.join(folder, 'secret.txt'), 'wb') as handle:
            handle.write(b'top secret')
        return folder

    async def test_path_leaving_its_base_is_refused(self):
        answer = await self.answer('archive_create', paths='../' * 12 + 'etc/passwd')
        self.assertIn('leaves its base', answer[-1].text)

    async def test_missing_folders_of_dest_are_created(self):
        """`dest` в несуществующих папках: архив и распаковка ложатся, папки создаёт модуль файлов (акт записи)."""
        text = await self.text('archive_create', files=(self.chunk(b'a', None, 'txt'),), dest='made/in/deep/a.zip')
        self.assertIn('written to', text)
        self.assertTrue(os.path.getsize(os.path.join(self.workspace, 'made', 'in', 'deep', 'a.zip')) > 0)
        text = await self.text('archive_extract', archive_path=(self.zip(),), dest='unpacked/into/deep')
        self.assertIn('extracted to', text)
        root = os.path.join(self.workspace, 'unpacked', 'into', 'deep')
        self.assertTrue(os.path.exists(os.path.join(root, 'docs', 'readme.txt')))
        self.assertTrue(os.path.isdir(os.path.join(root, 'empty')), 'пустая папка архива создана')

    async def test_absolute_path_inside_the_working_folder_is_fine(self):
        folder = os.path.join(self.workspace, 'abs_inside')
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, 'a.txt'), 'wb') as handle:
            handle.write(b'a')
        await self.text('archive_create', paths=folder, dest=os.path.join(self.workspace, 'abs_inside.zip'))
        self.assertTrue(os.path.exists(os.path.join(self.workspace, 'abs_inside.zip')))

    async def test_walk_does_not_follow_links_outside_and_stops_loops(self):
        folder = self.outside()
        project = os.path.join(self.workspace, 'linked_project')
        os.makedirs(os.path.join(project, 'sub'), exist_ok=True)
        with open(os.path.join(project, 'a.txt'), 'wb') as handle:
            handle.write(b'a')
        with open(os.path.join(project, 'sub', 'b.txt'), 'wb') as handle:
            handle.write(b'b')
        os.symlink(folder, os.path.join(project, 'away'))
        os.symlink(os.path.join(folder, 'secret.txt'), os.path.join(project, 'secret_link.txt'))
        os.symlink(project, os.path.join(project, 'loop'))
        os.symlink(os.path.join(project, 'sub'), os.path.join(project, 'inner'))
        answer = await self.answer('archive_create', paths='linked_project')
        text = '\n'.join(chunk.text for chunk in answer if hasattr(chunk, 'text'))
        self.assertIn('Not packed', text)
        for name in ('away', 'secret_link.txt', 'loop', 'inner'):
            self.assertIn(name, text)
        listed = await self.text('archive_list', archive_path=(answer[-1],))
        self.assertIn('linked_project/a.txt', listed)
        self.assertIn('linked_project/sub/b.txt', listed)
        self.assertNotIn('secret', listed)
        self.assertNotIn('loop/', listed)
        self.assertNotIn('inner/', listed)

    async def test_dangerous_or_repeated_name_is_refused_in_words(self):
        one = self.chunk(b'1', None, 'txt')
        two = self.chunk(b'2', None, 'txt')
        for names in ('../evil.txt', '/etc/x', 'CON.txt', 'a‮txt.exe'):
            text = await self.text('archive_create', files=(one,), names=names)
            self.assertIn('is not fit for an archive member', text, names)
        text = await self.text('archive_create', files=(one, two), names='same.txt\nsame.txt')
        self.assertIn('the same name', text)

    async def test_overwrite_false_keeps_the_existing_file(self):
        target = os.path.join(self.workspace, 'kept.zip')
        with open(target, 'wb') as handle:
            handle.write(b'mine')
        text = await self.text('archive_create', files=(self.chunk(b'a', None, 'txt'),), dest='kept.zip')
        self.assertIn('already exists', text)
        with open(target, 'rb') as handle:
            self.assertEqual(handle.read(), b'mine')
        await self.text('archive_create', files=(self.chunk(b'a', None, 'txt'),), dest='fresh.zip')
        self.assertTrue(os.path.getsize(os.path.join(self.workspace, 'fresh.zip')) > 0)
        self.assertFalse(os.path.exists(os.path.join(self.workspace, 'fresh.zip.partial')))

    async def test_link_is_followed_only_inside_the_packed_folder(self):
        """Ссылка внутри обходимой папки проходится, только если её цель внутри той же папки из `paths` (решение
        владельца 09.11): соседняя папка рабочей папки — тоже «наружу», распознаватель её для этого вызова не судил."""
        project = os.path.join(self.workspace, 'rooted')
        sibling = os.path.join(self.workspace, 'rooted_sibling')
        os.makedirs(os.path.join(project, 'real'), exist_ok=True)
        os.makedirs(sibling, exist_ok=True)
        with open(os.path.join(project, 'real', 'in.txt'), 'wb') as handle:
            handle.write(b'in')
        with open(os.path.join(sibling, 'private.txt'), 'wb') as handle:
            handle.write(b'private')
        os.symlink(os.path.join(project, 'real', 'in.txt'), os.path.join(project, 'alias.txt'))
        os.symlink(sibling, os.path.join(project, 'neighbour'))
        answer = await self.answer('archive_create', paths='rooted')
        text = '\n'.join(chunk.text for chunk in answer if hasattr(chunk, 'text'))
        self.assertIn('neighbour', text)
        listed = await self.text('archive_list', archive_path=(answer[-1],))
        self.assertIn('rooted/alias.txt', listed)
        self.assertNotIn('private', listed)

    async def test_create_cannot_write_to_emitter_feed(self):
        answer = await self.text('archive_create', files=(self.chunk(b'hello', None, 'txt'),),
                                 dest=f'/mnt/attachments_in_feed_as_files/{self.root.value}/a.zip')
        self.assertIn('read-only', answer.lower())

    async def test_extract_into_an_existing_folder_keeps_files_already_there(self):
        """Распаковка в существующую папку (решение владельца 03.11): свой файл не затирается без `overwrite`,
        ответ называет его; остальное ложится рядом."""
        folder = os.path.join(self.workspace, 'existing_dest', 'docs')
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, 'readme.txt'), 'wb') as handle:
            handle.write(b'mine')
        text = await self.text('archive_extract', archive_path=(self.zip(),), dest='existing_dest')
        self.assertIn('not overwritten', text)
        self.assertIn('docs/readme.txt', text)
        with open(os.path.join(folder, 'readme.txt'), 'rb') as handle:
            self.assertEqual(handle.read(), b'mine')
        self.assertTrue(os.path.exists(os.path.join(self.workspace, 'existing_dest', 'data', 'n.csv')))

    async def test_two_zip_parts_share_a_destination_across_the_default_batch_boundary(self):
        source = os.path.join(self.workspace, 'zip sequences')
        os.makedirs(source)
        frames = {f'shot/{number:04}.png': bytes((number,)) for number in range(20)}
        first = list(frames.items())
        parts = (('part A (.zip)', dict(first[:17]), 3), ('part B (.zip)', dict(first[17:]), 2))
        originals = {}
        for name, members, expected_leases in parts:
            original = originals[name] = zip_bytes(members)
            with open(os.path.join(source, name), 'wb') as stream:
                stream.write(original)
            answer = await self.answer('read_binary_file', path=f'zip sequences/{name}')
            attachment = answer[-1]
            self.assertIn('shot/', await self.text('archive_tree', archive_path=(attachment,)))
            leases = self.collect(self.kernel, WORKER_ACQUIRED)
            result = await self.text('archive_extract', archive_path=(attachment,), dest='zip sequences/result',
                                     overwrite='false')
            self.assertIn(f'{len(members)} files', result)
            self.assertEqual(len(leases), expected_leases)  # Оглавление и по одной аренде на каждую пачку.

        dest = os.path.join(source, 'result')
        self.assertEqual(sorted(os.listdir(os.path.join(dest, 'shot'))),
                         [name.removeprefix('shot/') for name in frames])
        for name, data in frames.items():
            with open(os.path.join(dest, name), 'rb') as stream:
                self.assertEqual(stream.read(), data)
        for name, data in originals.items():
            with open(os.path.join(source, name), 'rb') as stream:
                self.assertEqual(stream.read(), data)
        self.assert_no_warnings(self.kernel)


class ConfiguredDiskBatchStand(ArchivesStandCase):
    def make_tools_kernel(self, **overrides):
        settings_dir = self.tmp_dir('archives-settings-')
        path = current_settings_path(settings_dir, 'archives')
        os.makedirs(os.path.dirname(path))
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write('[extract]\ndisk_batch_size = 2\n')
        return super().make_tools_kernel(launch=LaunchConfiguration(settings_dir=settings_dir), **overrides)

    async def test_disk_extraction_uses_the_batch_size_from_user_settings(self):
        files = {'a.txt': b'a', 'b.txt': b'b', 'c.txt': b'c', 'd.txt': b'd', 'e.txt': b'e'}
        leases = self.collect(self.kernel, WORKER_ACQUIRED)
        result = await self.text('archive_extract', archive_path=(self.zip(files),), dest='custom_batch')
        self.assertIn('5 files', result)
        self.assertEqual(len(leases), 4)  # Оглавление и три пачки: 2, 2, 1.
        for name, data in files.items():
            with open(os.path.join(self.workspace, 'custom_batch', name), 'rb') as stream:
                self.assertEqual(stream.read(), data)
        self.assert_no_warnings(self.kernel)
