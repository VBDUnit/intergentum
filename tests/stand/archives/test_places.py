# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Где тулы архивов трогают диск (арх §7: «путь в working_dir»): пути `paths` и `dest` вне рабочей папки и виртуальных
дисков — отказ текстом; обход папки у `archive_create` не уходит по символьной ссылке наружу и не ходит по кругу;
опасное и повторное имя члена — отказ текстом, не ошибка тула; `overwrite=false` не затирает чужой файл.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from tests.stand.archives._support import ArchivesStandCase

OUTSIDE = 'outside the working folder'


class PlacesStand(ArchivesStandCase):
    def outside(self):
        folder = tempfile.mkdtemp(prefix='archives-outside-')
        self.addCleanup(shutil.rmtree, folder, True)
        with open(os.path.join(folder, 'secret.txt'), 'wb') as handle:
            handle.write(b'top secret')
        return folder

    async def test_create_refuses_paths_outside(self):
        folder = self.outside()
        for paths in (os.path.join(folder, 'secret.txt'), folder, 'notes\n' + folder):
            answer = await self.answer('archive_create', paths=paths)
            self.assertIn(OUTSIDE, answer[-1].text, paths)
        answer = await self.answer('archive_create', paths='../' * 12 + folder.lstrip('/'))
        self.assertIn('leaves its base', answer[-1].text)

    async def test_create_refuses_dest_outside(self):
        folder = self.outside()
        target = os.path.join(folder, 'made.zip')
        text = await self.text('archive_create', files=(self.chunk(b'a', None, 'txt'),), dest=target)
        self.assertIn(OUTSIDE, text)
        self.assertFalse(os.path.exists(target))

    async def test_absolute_path_inside_the_working_folder_is_fine(self):
        folder = os.path.join(self.workspace, 'abs_inside')
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, 'a.txt'), 'wb') as handle:
            handle.write(b'a')
        text = await self.text('archive_create', paths=folder, dest=os.path.join(self.workspace, 'abs_inside.zip'))
        self.assertNotIn(OUTSIDE, text)
        self.assertTrue(os.path.exists(os.path.join(self.workspace, 'abs_inside.zip')))

    async def test_extract_refuses_dest_outside(self):
        folder = self.outside()
        target = os.path.join(folder, 'unpacked')
        text = await self.text('archive_extract', archive_path=(self.zip(),), dest=target)
        self.assertIn(OUTSIDE, text)
        self.assertFalse(os.path.exists(target))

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

    async def test_a_virtual_disk_path_is_a_legal_place(self):
        """Место вне рабочей папки — виртуальный носитель: решает публичная функция модуля файлов `is_virtual_path`
        (решение владельца 03.11), архивы зовут её по обязательной процедуре."""
        common = importlib.import_module('modules.archives.tools.common')
        self.assertEqual(await common.place('/mnt/temp/unpacked'), '/mnt/temp/unpacked')
        self.assertIs(await common.allowed('/mnt/temp/unpacked'), True)
        self.assertIs(await common.allowed(self.outside()), False, 'настоящая папка вне рабочей — не виртуальная')

    async def test_create_into_the_temp_feed_point_is_an_attachment(self):
        """`dest=/mnt/temp/a.zip`: архив пишется как всегда — исключительное создание имени, поток во временный
        `a.zip.partial`, переименование на место; лентовая точка — своя лента тула, архив — её вложение `a.zip`, и он
        открывается `archive_list`. До правки модуля файлов поток на точке отвечал «Operation not supported»."""
        feed = await self.call('archive_create', files=(self.chunk(b'hello', None, 'txt'),), dest='/mnt/temp/a.zip')
        answer = ''.join(chunk.text for chunk in feed[-1].chunks if hasattr(chunk, 'text'))
        self.assertNotIn('not supported', answer)
        made = [chunk for message in feed for chunk in message.chunks
                if not hasattr(chunk, 'text') and chunk.visible_name == 'a.zip']
        self.assertEqual(len(made), 1, [getattr(c, 'visible_name', None) for m in feed for c in m.chunks])
        self.assertFalse([chunk for message in feed for chunk in message.chunks
                          if getattr(chunk, 'visible_name', '').endswith('.partial')], 'временный файл не остался')
        listed = await self.text('archive_list', archive_path=(made[0],))
        self.assertIn('format zip', listed)

    async def test_extract_into_an_existing_folder_keeps_files_already_there(self):
        """Распаковка в существующую папку (решение владельца 03.11): свой файл не затирается без `overwrite`,
        ответ называет его; остальное ложится рядом."""
        folder = os.path.join(self.workspace, 'existing_dest', 'docs')
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, 'readme.txt'), 'wb') as handle:
            handle.write(b'mine')
        text = await self.text('archive_extract', archive_path=(self.zip(),), dest='existing_dest')
        self.assertNotIn(OUTSIDE, text)
        self.assertIn('not overwritten', text)
        self.assertIn('docs/readme.txt', text)
        with open(os.path.join(folder, 'readme.txt'), 'rb') as handle:
            self.assertEqual(handle.read(), b'mine')
        self.assertTrue(os.path.exists(os.path.join(self.workspace, 'existing_dest', 'data', 'n.csv')))
