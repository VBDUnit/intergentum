# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы модуля архивов на стенде (навык tools §12): каждый тул на настоящем пуле воркеров — разбор, извлечение и
сборка в процессах-воркерах; отказы по вине вызвавшего — текстом ответа; опасные члены на диск не пишутся.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
import importlib
import os
from pathlib import Path
from unittest.mock import patch

from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.tools import SECRET_PLACEHOLDER
from tests._support.frames import as_module
from tests.stand.archives._support import RAR_PASSWORD, ArchivesStandCase, tar_gz_bytes, zip_bytes


class ListingStand(ArchivesStandCase):
    async def test_list_shows_members_with_details(self):
        text = await self.text('archive_list', archive_path=(self.zip(),))
        self.assertIn('format zip', text)
        self.assertIn('docs/readme.txt | 5 |', text)
        self.assertIn('deflate', text)
        self.assertIn('empty/', text)

    async def test_tree_shows_structure(self):
        text = await self.text('archive_tree', archive_path=(self.zip(),))
        self.assertIn('docs/', text)
        self.assertIn('  readme.txt', text)
        folders = await self.text('archive_tree', archive_path=(self.zip(),), dirs_only='true')
        self.assertNotIn('readme.txt', folders)

    async def test_recursive_looks_into_a_nested_archive(self):
        flat = await self.text('archive_list', archive_path=(self.fixture('nested.zip'),))
        self.assertNotIn('deep.txt', flat)
        deep = await self.text('archive_list', archive_path=(self.fixture('nested.zip'),), recursive='true')
        self.assertIn('inner.zip!/deep.txt', deep)

    async def test_not_an_archive_is_refused_by_bytes(self):
        text = await self.text('archive_list', archive_path=(self.chunk(b'just text', 'application/zip', 'zip'),))
        self.assertIn('is not an archive', text)

    async def test_lying_hint_does_not_matter(self):
        text = await self.text('archive_list', archive_path=(self.chunk(self._zip_data(),
                                                                         'application/octet-stream', 'bin'),))
        self.assertIn('format zip', text)

    def _zip_data(self):
        from tests.stand.archives._support import zip_bytes
        return zip_bytes({'a.txt': b'a'})

    async def test_encrypted_needs_a_password(self):
        refused = await self.text('archive_list', archive_path=(self.fixture('r5_enc_data.rar'),))
        self.assertIn('password', refused)
        shown = await self.text('archive_list', archive_path=(self.fixture('r5_enc_data.rar'),), password=RAR_PASSWORD)
        self.assertIn('format rar5', shown)

    async def test_test_reports_integrity(self):
        self.assertIn('all intact', await self.text('archive_test', archive_path=(self.fixture('sample_ppmd.7z'),)))
        locked = await self.text('archive_test', archive_path=(self.fixture('sample_7z_aes.7z'),))
        self.assertIn('Need a password', locked)


class PasswordStand(ArchivesStandCase):
    """Парольные различия отказов на новом тексте заглушки (ТЗ `TZ_secret_placeholder_single_source` §8). Модуль
    архивов правок не требует: его `password` и `bad_password` — разные тексты (`engine.refusal_of` по
    `PasswordRequired` и `BadPassword`), и тест фиксирует это против новой строки. Распознавателя в этом стенде нет
    (`_support.py:93` грузит два модуля), поэтому отказ «модель вернула заглушку» здесь не проверяется — он в стенде
    распознавателя и в трассе 110."""

    #: Заглушка реестра служебных текстов ядра — та строка, которую модель возвращает в аргумент вместо пароля.
    STUB = SECRET_PLACEHOLDER['en']

    async def test_wrong_password_is_not_a_missing_one(self):
        text = await self.text('archive_list', archive_path=(self.fixture('r5_enc_data.rar'),), password='no-such')
        self.assertIn('is wrong', text)
        self.assertNotIn('give the password', text)

    async def test_the_system_stub_is_an_ordinary_wrong_password(self):
        """Заглушка для модуля — не «пароля нет»: библиотека честно отвечает `BadPassword`, и агент видит «не подошёл».
        Именно это в трассе `larch_20261114_131021` и вводило в заблуждение; чинит её отказ распознавателя, а не
        тексты модуля, — значит тексты обязаны остаться различимыми и на новой строке."""
        text = await self.text('archive_list', archive_path=(self.fixture('r5_enc_data.rar'),), password=self.STUB)
        self.assertIn('is wrong', text)
        self.assertNotIn('give the password', text)

    async def test_the_right_password_lists_and_extracts(self):
        listed = await self.text('archive_list', archive_path=(self.fixture('r5_enc_data.rar'),),
                                 password=RAR_PASSWORD)
        self.assertIn('format rar5', listed)
        answer = await self.answer('archive_extract', archive_path=(self.fixture('r5_enc_data.rar'),),
                                   password=RAR_PASSWORD)
        self.assertTrue(answer[1:], 'верный пароль — члены извлечены')


class ExtractStand(ArchivesStandCase):
    async def test_legacy_extract_keeps_sequential_overwrite_for_equivalent_paths(self):
        source = self.zip({'sequence/frame.txt': b'first', 'sequence/./frame.txt': b'second'})
        for overwrite, expected in (('false', b'first'), ('true', b'second')):
            dest = f'legacy-collision-{overwrite}'
            text = await self.text('archive_extract', archive_path=(source,), dest=dest, overwrite=overwrite)
            self.assertEqual((Path(self.workspace) / dest / 'sequence' / 'frame.txt').read_bytes(), expected)
            self.assertEqual('not overwritten' in text, overwrite == 'false', text)
            if overwrite == 'false':
                self.assertIn('sequence/./frame.txt', text)

    async def test_strip_prefix_requires_dest_and_uses_whole_components_after_selection(self):
        source = self.zip({'frames/': b'', 'frames/inside/': b'', 'frames/inside/0001.txt': b'frame',
                           'frames-other/0002.txt': b'other'})
        text = await self.text('archive_extract', archive_path=(source,), strip_prefix='frames/')
        self.assertIn('Set dest', text)
        root = Path(self.workspace) / 'strip-components'
        text = await self.text('archive_extract', archive_path=(source,), dest=root.name, strip_prefix='frames/')
        self.assertIn('frames-other/0002.txt', text)
        self.assertIn('Adjust members or strip_prefix', text)
        self.assertFalse(root.exists())
        text = await self.text('archive_extract', archive_path=(source,), dest=root.name, strip_prefix='frames',
                               members='frames/')
        self.assertIn('1 files, 2 folders', text)
        self.assertEqual((root / 'inside' / '0001.txt').read_bytes(), b'frame')
        self.assertFalse((root / 'frames').exists())

    async def test_strip_prefix_checks_all_targets_before_creating_any(self):
        conflicts = (
            ('frames/frame.txt', 'frames/./frame.txt'),
            ('frames/café.txt', 'frames/cafe\u0301.txt'),
            ('frames/shot', 'frames/shot/frame.txt'),
            ('frames/shot/frame.txt', 'frames/shot'),
            ('frames/shot', 'frames/shot/'),
        )
        for index, (first, second) in enumerate(conflicts):
            with self.subTest(first=first, second=second):
                source = self.zip({'frames/ok.txt': b'ok', first: b'1', second: b'2'})
                dest = Path(self.workspace) / f'planned-collision-{index}'
                text = await self.text('archive_extract', archive_path=(source,), dest=dest.name,
                                       strip_prefix='frames/', overwrite='true')
                self.assertIn('conflict at', text)
                self.assertIn(first, text)
                self.assertIn(second, text)
                self.assertFalse(dest.exists())

    async def test_archive_batch_mismatch_rejects_the_whole_batch_and_reports_prior_files(self):
        extract = importlib.import_module('modules.archives.tools.extract')
        original = extract.run_effector
        for index, (reason, change) in enumerate((
            ('count', lambda chunks: chunks[:1]),
            ('type', lambda chunks: (chunks[0], TextChunk('unexpected'))),
            ('origin', lambda chunks: tuple(reversed(chunks))),
            ('origin', lambda chunks: chunks),
        )):
            async def corrupt(archive, effector, chunk, parameters):
                if parameters['members'][0] != 'frames/2.txt':
                    return await original(archive, effector, chunk, parameters)
                if index == 3:
                    parameters = dict(parameters, source='another.zip')
                return change(await original(archive, effector, chunk, parameters))

            prefix = 'frames/' if index % 2 else ''
            subfolder = '' if prefix else 'frames'
            source = self.zip({f'frames/{n}.txt': str(n).encode() for n in range(4)})
            dest = Path(self.workspace) / f'invalid-batch-{index}'
            with patch.object(extract.state.SETTINGS.extract, 'disk_batch_size', 2), patch.object(extract, 'run_effector', corrupt):
                text = await self.text('archive_extract', archive_path=(source,), dest=dest.name, strip_prefix=prefix)
            self.assertIn('Extraction stopped', text)
            self.assertIn('2 files, 0 folders', text)
            written = sorted((dest / subfolder).iterdir())
            self.assertEqual([path.name for path in written], ['0.txt', '1.txt'])
            self.assertEqual([path.read_bytes() for path in written], [b'0', b'1'])
            events = self.notifications(self.kernel, 'archives.extract_batch_mismatch')
            self.assertEqual(events[-1].payload['reason'], reason)

    async def test_strip_prefix_on_virtual_disk_uses_case_insensitive_names(self):
        activity = self.launch(self.kernel, self.root, 'create_global_disk', (('name', '/frames-volume'), ('size', '4MB')))
        await self.wait_gone(self.kernel, activity)
        self.assertIn('/frames-volume', await self.text('list_virtual_disks'))
        source = self.zip({'frames/Frame.txt': b'A', 'frames/frame.txt': b'B'})
        text = await self.text('archive_extract', archive_path=(source,), dest='/frames-volume/new',
                               strip_prefix='frames')
        self.assertIn('conflict at', text)
        self.assertIn('frames/Frame.txt', text)
        self.assertIn('frames/frame.txt', text)
        disk = await self.text('list_dir', path='/frames-volume')
        self.assertNotIn('new', disk)
        text = await self.text('archive_extract', archive_path=(source,), dest='/frames-volume/new',
                               strip_prefix='frames', members='frames/Frame.txt')
        self.assertIn('1 files', text)
        answer = await self.answer('read_binary_file', path='/frames-volume/new/Frame.txt')
        member = next(item for item in answer if isinstance(item, BinaryChunk))
        self.assertEqual(await self.body(member), b'A')

    async def test_cancelling_between_batches_keeps_files_from_the_first_batch(self):
        extract = importlib.import_module('modules.archives.tools.extract')
        original = extract.run_effector
        reached = asyncio.Event()

        async def wait_at_second(archive, effector, chunk, parameters):
            if parameters['members'][0] == 'frames/2.txt':
                reached.set()
                await asyncio.Future()
            return await original(archive, effector, chunk, parameters)

        source = self.zip({f'frames/{n}.txt': str(n).encode() for n in range(4)})
        dest = Path(self.workspace) / 'cancelled-extract'
        with patch.object(extract.state.SETTINGS.extract, 'disk_batch_size', 2), patch.object(extract, 'run_effector', wait_at_second):
            activity = self.launch(self.kernel, self.root, 'archive_extract',
                                   (('archive_path', (source,)), ('dest', dest.name), ('strip_prefix', 'frames')))
            self.assertTrue(await self.wait_for(reached.is_set))
            with as_module('tester'):
                await self.kernel.activities.kernel_delete_activity_async(activity)
            await self.wait_gone(self.kernel, activity)
        self.assertEqual(sorted(path.name for path in dest.iterdir()), ['0.txt', '1.txt'])
        self.assertEqual((dest / '1.txt').read_bytes(), b'1')

    async def test_extract_two_disk_archives_to_the_same_destination(self):
        workspace = Path(self.workspace)
        source = workspace / 'zip сиквенсы'
        source.mkdir()
        paths = []
        for first in (0, 2):
            members = {f'Пролёт/frame{index:04d}.png': b'frame' for index in range(first, first + 2)}
            archive = source / f'Пролёт, кадры {first:04d}–{first + 1:04d} (.zip)'
            archive.write_bytes(zip_bytes(members))
            paths.append(archive)
            chunks = await self.answer('read_binary_file', path=archive.relative_to(workspace).as_posix())
            binary = tuple(chunk for chunk in chunks if isinstance(chunk, BinaryChunk))
            self.assertEqual(len(binary), 1, chunks)
            tree = await self.text('archive_tree', archive_path=binary)
            self.assertIn(f'frame{first:04d}.png', tree)
            await self.answer('archive_extract', archive_path=binary, dest='Готовые кадры')

        extracted = workspace / 'Готовые кадры' / 'Пролёт'
        self.assertEqual(sorted(path.name for path in extracted.iterdir()),
                         [f'frame{index:04d}.png' for index in range(4)])
        self.assertTrue(all(path.is_file() for path in paths))

    async def test_extract_into_the_feed_keeps_member_names(self):
        answer = await self.answer('archive_extract', archive_path=(self.zip(),))
        names = sorted(chunk.visible_name for chunk in answer[1:])
        self.assertEqual(names, ['n.csv', 'readme.txt'])
        readme = next(chunk for chunk in answer[1:] if chunk.visible_name == 'readme.txt')
        self.assertEqual(await self.body(readme), b'hello')
        self.assertEqual(readme.type_hint, 'application/octet-stream')
        found, value = readme.meta.find_visible('archives.extracted_from')
        self.assertTrue(found)
        self.assertEqual(value['member'], 'docs/readme.txt')

    async def test_members_by_mask(self):
        answer = await self.answer('archive_extract', archive_path=(self.zip(),), members='data/*')
        self.assertEqual([chunk.visible_name for chunk in answer[1:]], ['n.csv'])
        refused = await self.text('archive_extract', archive_path=(self.zip(),), members='nothing/*')
        self.assertIn('no members matching', refused)

    async def test_nested_archive_comes_out_as_an_archive_and_opens_again(self):
        answer = await self.answer('archive_extract', archive_path=(self.fixture('nested.zip'),))
        inner = answer[1]
        self.assertEqual(inner.visible_name, 'inner.zip')
        text = await self.text('archive_list', archive_path=(inner,))
        self.assertIn('deep.txt', text)

    async def test_extract_to_disk_skips_dangerous_members(self):
        dest = 'out_evil'
        text = await self.text('archive_extract', archive_path=(self.fixture('evil.zip'),), dest=dest)
        self.assertIn('ok.txt', os.listdir(os.path.join(self.workspace, dest)))
        self.assertIn('../../escape.txt', text)
        self.assertIn('/abs.txt', text)
        self.assertFalse(os.path.exists(os.path.join(self.workspace, 'escape.txt')))

    async def test_links_are_never_extracted(self):
        data = tar_gz_bytes({'src/main.py': b'print(1)\n'}, link=('src/link', '/etc/passwd'))
        chunk = self.chunk(data, 'application/gzip', 'gz')
        text = await self.text('archive_extract', archive_path=(chunk,), dest='out_link')
        self.assertIn('src/link', text)
        self.assertEqual(os.listdir(os.path.join(self.workspace, 'out_link', 'src')), ['main.py'])

    async def test_overwrite_is_off_by_default(self):
        await self.text('archive_extract', archive_path=(self.zip(),), dest='out_twice')
        again = await self.text('archive_extract', archive_path=(self.zip(),), dest='out_twice')
        self.assertIn('not overwritten', again)
        forced = await self.text('archive_extract', archive_path=(self.zip(),), dest='out_twice', overwrite='true')
        self.assertNotIn('not overwritten', forced)


class CreateStand(ArchivesStandCase):
    async def test_create_zip_from_attachments_and_list_it(self):
        one = self.chunk(b'alpha', None, 'txt')
        two = self.chunk(b'beta', None, 'txt')
        answer = await self.answer('archive_create', files=(one, two), names='a/one.txt\nb/two.txt')
        made = answer[-1]
        self.assertEqual(made.type_hint, 'application/zip')
        text = await self.text('archive_list', archive_path=(made,))
        self.assertIn('a/one.txt', text)
        self.assertIn('b/two.txt', text)

    async def test_create_tar_gz_from_a_folder_on_disk(self):
        folder = os.path.join(self.workspace, 'project')
        os.makedirs(os.path.join(folder, 'src'), exist_ok=True)
        with open(os.path.join(folder, 'src', 'main.py'), 'wb') as handle:
            handle.write(b'print(2)\n')
        text = await self.text('archive_create', paths='project', format='tar.gz', dest='project.tar.gz')
        self.assertIn('project.tar.gz', text)
        with open(os.path.join(self.workspace, 'project.tar.gz'), 'rb') as handle:
            data = handle.read()
        listed = await self.text('archive_list', archive_path=(self.chunk(data, None, 'gz'),))
        self.assertIn('project/src/main.py', listed)
        self.assertIn('format tar.gz', listed)
