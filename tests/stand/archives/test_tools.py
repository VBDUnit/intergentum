# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы модуля архивов на стенде (навык tools §12): каждый тул на настоящем пуле воркеров — разбор, извлечение и
сборка в процессах-воркерах; отказы по вине вызвавшего — текстом ответа; опасные члены на диск не пишутся.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os

from kernel.tools import SECRET_PLACEHOLDER
from tests.stand.archives._support import RAR_PASSWORD, ArchivesStandCase, tar_gz_bytes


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
