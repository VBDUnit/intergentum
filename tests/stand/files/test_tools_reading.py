# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд тулов листинга и чтения модуля работы с файлами (арх §7): вызов тула от корневой комнаты, ответ — текст
финального сообщения ленты тула. Нечёткое попадание в путь и раздел, кодировки, номера строк, отказы текстом,
`virt_`-двойник, восстановление после загрузки снимка (рестарт и обрыв по контракту).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import hashlib
import importlib
import os
import zlib

from tests.stand.files._support import FilesStandCase

MARKDOWN = '''# Введение
Текст введения.

## 2. Установка
Общее.

### Linux
apt install

### Windows
скачать

## Использование **[v2]**
Запуск.
'''


#: Пишущие бинарные тулы: метка потока `import` им не ставится (прочитанного извне в ответе нет).
WRITERS = frozenset(('write_binary_file', 'create_binary_file', 'append_binary_file', 'edit_binary_file'))
#: Тулы управления дисками, которые ничего с дисков не читают (сведения и перечень — читают тома).
DISK_MANAGERS = frozenset(('create_virtual_disk', 'create_shading_virtual_disk', 'delete_virtual_disk',
                           'modify_virtual_disk', 'create_global_disk', 'create_shading_global_disk',
                           'delete_global_disk', 'modify_global_disk'))


class ToolsCase(FilesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        os.makedirs(os.path.join(self.workspace, self.folder()), exist_ok=True)

    def folder(self):
        """Своя папка теста в общей рабочей папке стенда (копия модуля одна на процесс)."""
        return self.id().rsplit('.', 1)[-1]

    def put(self, name, data):
        return self.write(f'{self.folder()}/{name}', data)

    def rel(self, name=''):
        return f'{self.folder()}/{name}' if name else self.folder()

    def get(self, name):
        with open(os.path.join(self.workspace, self.folder(), name), encoding='utf-8', newline='') as handle:
            return handle.read()


class RegistrationTest(ToolsCase):
    async def test_every_tool_has_a_virtual_twin(self):
        names = self.module_state.TOOLS
        originals = [name for name in names if not name.startswith('virt_')]
        self.assertIn('read_file', originals)
        self.assertIn('list_dir', originals)
        for gone in ('list_files', 'list_directories', 'directory_tree'):
            self.assertNotIn(gone, originals, 'один тул списка (ТЗ «Порядок 04.11» §1)')
        for name in originals:
            self.assertIn('virt_' + name, names)
            info, _by_alias = self.kernel.tools.kernel_find_tool_atomic(name)
            self.assertTrue(info.external)
            self.assertFalse(info.required)
            meta = dict(info.meta)
            self.assertEqual(meta['auto_export_mark'], ('filesystem',))
            if info.group == 'file_writing' or name in WRITERS or name in DISK_MANAGERS:
                self.assertNotIn('auto_import_mark', meta)
            else:
                self.assertEqual(meta['auto_import_mark'], ('filesystem',))

    async def test_defaults_come_from_settings_as_text(self):
        info, _by_alias = self.kernel.tools.kernel_find_tool_atomic('read_file')
        defaults = {argument.name: argument.default for argument in info.arguments}
        self.assertEqual(defaults['max_len'], '10000')
        self.assertEqual(defaults['line_numbers'], 'true')
        self.assertEqual(defaults['stamp'], 'false')


class ListingTest(ToolsCase):
    """`list_dir` (ТЗ «Порядок 04.11» §1): один тул вместо `list_files`, `list_directories`, `directory_tree`; по
    умолчанию — один уровень, и файлы, и папки; глубже — дерево отступами; маска — по именам файлов."""

    async def test_one_level_shows_files_and_folders(self):
        self.put('a.py', 'x')
        self.put('b.md', 'yy')
        self.put('sub/c.py', 'z')
        answer = await self.call('list_dir', path=self.rel())
        self.assertIn('sub/', answer)
        self.assertIn('a.py  (1 B)', answer)
        self.assertIn('b.md  (2 B)', answer)
        self.assertNotIn('c.py', answer, 'глубина по умолчанию — 1')
        lines = answer.splitlines()
        self.assertLess(lines.index('sub/'), lines.index('a.py  (1 B)'), 'папки первыми')

    async def test_files_folders_and_the_mask(self):
        self.put('a.py', 'x')
        self.put('b.md', 'yy')
        self.put('sub/c.py', 'z')
        files = await self.call('list_dir', path=self.rel(), filter='??only_files??')
        self.assertIn('a.py', files)
        self.assertNotIn('sub/', files)
        folders = await self.call('list_dir', path=self.rel(), filter='??only_dirs??')
        self.assertIn('sub/', folders)
        self.assertNotIn('a.py', folders)
        only_py = await self.call('list_dir', path=self.rel(), filter='*.py')
        self.assertNotIn('b.md', only_py)
        self.assertNotIn('sub/', only_py, 'маска применяется к именам выбранных объектов')
        nothing = await self.call('list_dir', path=self.rel(), filter='??only_files??;??only_dirs??')
        self.assertIn('only_files', nothing)
        self.assertIn('only_dirs', nothing)

    async def test_listing_names_a_similar_folder_and_does_not_list_it(self):
        """Похожее не подставляется (права на чужой путь распознаватель не проверял — решение владельца 09.11):
        отказ называет похожее, агент повторит вызов с верным именем."""
        self.put('documents/x.txt', 'x')
        answer = await self.call('list_dir', path=self.rel('documets'))
        self.assertIn('documets', answer)
        self.assertIn('«documents»', answer)
        self.assertNotIn('x.txt', answer)

    async def test_info_does_not_substitute(self):
        self.put('config.yaml', 'a: 1')
        answer = await self.call('get_file_info', path=self.rel('confg.yaml'))
        self.assertIn('config.yaml', answer)
        self.assertNotIn('a: 1', answer)
        self.assertFalse('штамп' in answer or 'stamp' in answer, answer)
        exact = await self.call('get_file_info', path=self.rel('config.yaml'))
        self.assertRegex(exact, r'\d+:4')

    async def test_info_of_folder_and_file_mismatch(self):
        self.put('dir/f.txt', 'f')
        refused = await self.call('get_file_info', path=self.rel('dir'))
        self.assertIn('dir', refused)
        folder = await self.call('get_directory_info', path=self.rel('dir'))
        self.assertIn('1', folder)

    async def test_deeper_is_a_tree_depth_first_with_ceilings(self):
        self.put('t/a/deep/x.txt', 'x')
        self.put('t/b.txt', 'b')
        tree = await self.call('list_dir', path=self.rel('t'), max_depth='3')
        lines = tree.splitlines()
        self.assertEqual([line.strip() for line in lines[1:5]], ['a/', 'deep/', 'x.txt  (1 B)', 'b.txt  (1 B)'])
        self.assertTrue(lines[2].startswith('  ') and lines[3].startswith('    '), 'отступ — по глубине')
        shallow = await self.call('list_dir', path=self.rel('t'))
        self.assertNotIn('deep/', shallow)
        self.assertIn('max_depth', shallow, 'глубже потолка есть — сказано, как посмотреть')
        cut = await self.call('list_dir', path=self.rel('t'), max_depth='3', max_lines='4')
        self.assertNotIn('b.txt', cut)

    async def test_bad_number_is_a_text_refusal(self):
        self.put('t/x', 'x')
        answer = await self.call('list_dir', path=self.rel('t'), max_depth='много')
        self.assertIn('max_depth', answer)
        self.assertIn('много', answer)

    async def test_the_default_depth_is_one_and_comes_from_the_settings(self):
        info = self.kernel.tools.kernel_get_tool_info_atomic('list_dir')
        defaults = {argument.name: argument.default for argument in info.arguments}
        self.assertEqual(defaults['max_depth'], '1')
        self.assertLessEqual(len(info.arguments), 10)


#: Тулы листинга с необязательным аргументом `format` (решение архитектора 27.10: ответ данными — по просьбе, YAML).
LISTING = ('list_dir', 'get_file_info', 'get_directory_info')


class ListingYamlTest(ToolsCase):
    """`format=yaml` — ответ данными: одно YAML-отображение; отказ — `{refused: текст}`; по умолчанию — текст."""

    async def yaml(self, name, **arguments):
        answer = await self.call(name, format='yaml', **arguments)
        value = self.kernel.kernel_load_yaml_non_atomic(answer)
        self.assertIsInstance(value, dict, answer)
        return value

    async def test_registration_has_an_optional_format_defaulting_to_text(self):
        for name in LISTING + tuple('virt_' + name for name in LISTING):
            with self.subTest(name):
                arguments = {argument.name: argument for argument in self.kernel.tools.kernel_get_tool_info_atomic(name).arguments}
                self.assertIn('format', arguments)
                self.assertTrue(arguments['format'].optional)
                self.assertEqual(arguments['format'].default, 'text')

    async def test_entries_of_one_level(self):
        self.put('a.py', 'x')
        self.put('b.md', 'yy')
        self.put('sub/c.py', 'z')
        listed = await self.yaml('list_dir', path=self.rel())
        self.assertTrue(listed['path'].endswith(self.rel()), listed)
        self.assertEqual([(entry['name'], entry['kind']) for entry in listed['entries']],
                         [('sub', 'd'), ('a.py', 'f'), ('b.md', 'f')])
        first = listed['entries'][1]
        self.assertEqual(first['size'], 1)
        for key in ('modified', 'created', 'hidden', 'readonly', 'id'):
            self.assertIn(key, first)
        self.assertEqual(first['path'], listed['path'].rstrip('/') + '/a.py')
        self.assertFalse(first['hidden'])
        self.assertNotIn('note', listed)
        self.assertNotIn('entries', listed['entries'][0], 'глубже потолка — без entries')
        self.assertEqual(listed['depth_limit'], 1)
        self.put('.hidden', 'h')
        hidden = await self.yaml('list_dir', path=self.rel(), filter='.hidden;??only_files??')
        self.assertTrue(hidden['entries'][0]['hidden'])
        empty = await self.yaml('list_dir', path=self.rel('sub'), filter='*.txt')
        self.assertEqual(empty['entries'], [])

    async def test_similar_folder_in_data_form_is_a_refusal(self):
        self.put('documents/x.txt', 'x')
        answer = await self.call('list_dir', path=self.rel('documets'), format='yaml')
        self.assertIn('«documents»', answer)
        self.assertNotIn('x.txt', answer)

    async def test_info(self):
        self.put('dir/f.txt', 'f')
        info = await self.yaml('get_file_info', path=self.rel('dir/f.txt'))
        self.assertEqual(info['size'], 1)
        self.assertRegex(info['stamp'], r'\d+:1')
        for key in ('path', 'modified', 'created', 'mode'):
            self.assertIn(key, info)
        folder = await self.yaml('get_directory_info', path=self.rel('dir'))
        self.assertEqual(folder['count'], 1)

    async def test_tree_is_nested(self):
        self.put('t/a/deep/x.txt', 'x')
        self.put('t/b.txt', 'b')
        tree = await self.yaml('list_dir', path=self.rel('t'), max_depth='3')
        names = lambda entries: [(entry['name'], entry['kind'], names(entry['entries']) if 'entries' in entry else None)
                                 for entry in entries]
        self.assertEqual(names(tree['entries']),
                         [('a', 'd', [('deep', 'd', [('x.txt', 'f', None)])]), ('b.txt', 'f', None)])
        self.assertNotIn('cut_at', tree)
        self.assertNotIn('depth_limit', tree, 'всё видно — потолка глубины не было')
        cut = await self.yaml('list_dir', path=self.rel('t'), max_depth='3', max_lines='2')
        self.assertEqual(cut['cut_at'], 2)

    async def test_refusal_is_yaml_too_and_a_bad_format_is_text(self):
        self.put('dir/f.txt', 'f')
        refused = await self.yaml('get_file_info', path=self.rel('dir'))
        self.assertEqual(set(refused), {'refused'})
        self.assertIn('dir', refused['refused'])
        bad = await self.call('list_dir', path=self.rel(), format='json')
        self.assertIn('format', bad)
        self.assertIn('json', bad)
        text = await self.call('list_dir', path=self.rel('dir'))
        self.assertIn('f.txt  (1 B)', text, 'по умолчанию — текст, как был')

class EditorYamlTest(ToolsCase):
    """Редактор текстовых файлов окна GUI (письмо сессии gui 30.10): чтение и запись данными, «файл изменился» и
    бинарный файл — отказами, которые программа различает без прозы."""

    yaml = ListingYamlTest.yaml

    async def test_read_file_data(self):
        self.put('r.txt', 'one\r\ntwo\r\n')
        data = await self.yaml('read_file', path=self.rel('r.txt'))
        self.assertEqual(data['text'], 'one\r\ntwo\r\n', 'текст как в файле, без номеров строк')
        self.assertEqual((data['encoding'], data['newline'], data['bom'], data['truncated']), ('utf-8', 'crlf', False,
                                                                                               False))
        self.assertEqual(data['size'], 10)
        self.assertRegex(data['stamp'], r'^\d+:10$')
        self.assertIn('modified', data)
        cut = await self.yaml('read_file', path=self.rel('r.txt'), max_len='3')
        self.assertEqual((cut['text'], cut['truncated']), ('one', True))

    async def test_binary_file_is_a_not_text_refusal(self):
        self.put('b.bin', bytes(range(256)) * 4)
        data = await self.yaml('read_file', path=self.rel('b.bin'), mode='text')
        self.assertTrue(data['not_text'])
        self.assertIn('refused', data)

    async def test_write_file_data_and_changed(self):
        self.put('w.txt', 'old\n')
        stamp = (await self.yaml('read_file', path=self.rel('w.txt')))['stamp']
        written = await self.yaml('write_file', path=self.rel('w.txt'), text='new text\n', expect=stamp)
        self.assertEqual(written['size'], 9)
        self.assertNotEqual(written['stamp'], stamp)
        stale = await self.yaml('write_file', path=self.rel('w.txt'), text='lost\n', expect=stamp)
        self.assertTrue(stale['changed'])
        self.assertEqual((stale['stamp'], stale['size']), (written['stamp'], 9))
        self.assertIn('refused', stale)
        self.assertEqual(self.get('w.txt'), 'new text\n', 'файл не тронут')

    async def test_write_file_takes_one_chunk_or_text(self):
        chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            'большой текст\n'.encode('utf-8'), type_hint='text/plain', extension='txt')
        await self.call('write_file', path=self.rel('c.txt'), content=[chunk])
        self.assertEqual(self.get('c.txt'), 'большой текст\n')
        both = await self.call('write_file', path=self.rel('c.txt'), text='x', content=[chunk])
        self.assertIn('content', both)
        self.assertEqual(self.get('c.txt'), 'большой текст\n')


class ReadingTest(ToolsCase):
    async def test_read_file_with_numbers_and_limit(self):
        self.put('a.txt', 'one\ntwo\nthree\n')
        answer = await self.call('read_file', path=self.rel('a.txt'))
        self.assertEqual(answer, '   1→one\n   2→two\n   3→three')
        plain = await self.call('read_file', path=self.rel('a.txt'), line_numbers='false')
        self.assertEqual(plain, 'one\ntwo\nthree')
        cut = await self.call('read_file', path=self.rel('a.txt'), max_len='5')
        self.assertIn('read_file with a larger max_len', cut, 'дальше — тем же тулом (ТЗ контракта вызова §8.2)')
        self.assertNotIn('read_file_lines', cut, 'не имя тула, которого у агента может не быть')
        self.assertNotIn('three', cut)

    async def test_read_file_similar_name_is_named_not_read(self):
        self.put('config.yaml', 'key: 1\n')
        answer = await self.call('read_file', path=self.rel('confg.yaml'))
        self.assertIn('confg.yaml', answer)
        self.assertIn('«config.yaml»', answer)
        self.assertNotIn('key: 1', answer)

    async def test_missing_without_similar(self):
        self.put('a.txt', 'a')
        answer = await self.call('read_file', path=self.rel('zzzzzzzz.bin'))
        self.assertIn('zzzzzzzz.bin', answer)

    async def test_stamp_and_encodings(self):
        self.put('cp.txt', 'привет мир, это проверка кодировки\r\n'.encode('cp1251') * 3)
        answer = await self.call('read_file', path=self.rel('cp.txt'), stamp='true')
        self.assertIn('привет мир', answer)
        self.assertIn('crlf', answer)
        self.put('bom.txt', '﻿текст'.encode('utf-8'))
        bom = await self.call('read_file', path=self.rel('bom.txt'), stamp='true', line_numbers='false')
        self.assertTrue(bom.endswith('\nтекст'), bom)
        forced = await self.call('read_file', path=self.rel('cp.txt'), encoding='latin-1', line_numbers='false')
        self.assertNotIn('привет', forced)
        wrong = await self.call('read_file', path=self.rel('cp.txt'), encoding='no-such-codec')
        self.assertIn('no-such-codec', wrong)

    async def test_binary_file_is_refused_with_advice(self):
        self.put('img.bin', b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR' + bytes(64))
        answer = await self.call('read_file', path=self.rel('img.bin'), mode='text')
        self.assertIn('read_binary_file', answer)

    async def test_folder_is_refused(self):
        self.put('d/x.txt', 'x')
        answer = await self.call('read_file', path=self.rel('d'))
        self.assertIn('d', answer)
        self.assertNotIn('→', answer)

    async def test_read_file_lines_pairs(self):
        self.put('l.txt', ''.join(f'line{i}\n' for i in range(1, 11)))
        middle = await self.call('read_file_lines', path=self.rel('l.txt'), from_line='3', to_line='4')
        self.assertIn('   3→line3\n   4→line4', middle)
        self.assertNotIn('line5', middle)
        tail = await self.call('read_file_lines', path=self.rel('l.txt'), from_line='-2')
        self.assertIn('   9→line9\n  10→line10', tail)
        zero_based = await self.call('read_file_lines', path=self.rel('l.txt'), offset='0', limit='1')
        self.assertIn('   1→line1', zero_based)
        self.assertNotIn('line2', zero_based)
        alias = await self.call('read_file_lines', path=self.rel('l.txt'), start_line='10')
        self.assertIn('  10→line10', alias)
        both = await self.call('read_file_lines', path=self.rel('l.txt'), from_line='1', offset='2')
        self.assertIn('offset', both)
        both = await self.call('read_file_lines', path=self.rel('l.txt'), to_line='3', limit='2')
        self.assertIn('offset', both)
        beyond = await self.call('read_file_lines', path=self.rel('l.txt'), from_line='50')
        self.assertIn('10', beyond)

    async def test_read_file_part_skips_split_character(self):
        self.put('u.txt', 'я' * 1000)
        answer = await self.call('read_file_part', path=self.rel('u.txt'), from_percent='50', len_percent='1')
        body = answer.splitlines()[-1]
        self.assertTrue(body)
        self.assertEqual(set(body), {'я'})

    async def test_markdown_toc_and_sections(self):
        self.put('doc.md', MARKDOWN)
        toc = await self.call('get_markdown_toc', path=self.rel('doc.md'))
        self.assertIn('# Введение', toc)
        self.assertIn('### Linux', toc)
        short = await self.call('get_markdown_toc', path=self.rel('doc.md'), max_level='2')
        self.assertNotIn('Linux', short)
        section = await self.call('read_markdown_section', path=self.rel('doc.md'), section='установка')
        self.assertIn('Установка', section)
        self.assertIn('apt install', section)
        self.assertIn('скачать', section)
        self.assertNotIn('Запуск', section)
        nested = await self.call('read_markdown_section', path=self.rel('doc.md'), section='Установка > Windows')
        self.assertIn('скачать', nested)
        self.assertNotIn('apt install', nested)
        marked = await self.call('read_markdown_section', path=self.rel('doc.md'), section='Использование')
        self.assertIn('Запуск', marked)
        typo = await self.call('read_markdown_section', path=self.rel('doc.md'), section='Устоновка')
        self.assertIn('%', typo)
        self.assertIn('apt install', typo)
        missing = await self.call('read_markdown_section', path=self.rel('doc.md'), section='Совсем другое')
        self.assertIn('Совсем другое', missing)

    async def test_read_multiple_files_survives_failures(self):
        self.put('a.txt', 'AAA')
        self.put('b.txt', 'BBB')
        answer = await self.call('read_multiple_files',
                                 paths=f'{self.rel("a.txt")};{self.rel("nothing_like_it.qq")}\n{self.rel("b.txt")}')
        self.assertIn('AAA', answer)
        self.assertIn('BBB', answer)
        self.assertEqual(answer.count('==='), 6)

    async def test_read_multiple_files_stops_at_the_total_answer_limit(self):
        self.put('first big.txt', 'A' * 12000)
        self.put('second big.txt', 'B' * 12000)
        self.put('last.txt', 'Not reached')
        paths = '\r\n'.join(map(self.rel, ('first big.txt', 'second big.txt', 'last.txt')))
        answer = await self.call('read_multiple_files', paths=paths, max_len_each='10000')
        self.assertLessEqual(len(answer), 16384)
        self.assertIn('first big.txt', answer)
        self.assertIn('second big.txt', answer)
        self.assertNotIn('last.txt', answer)
        self.assertIn('file #2', answer)
        answer = await self.call('read_multiple_files', paths=';'.join(['first big.txt'] * 9))
        self.assertIn('8', answer)
        self.assertNotIn('AAAA', answer)

    async def test_diff_files(self):
        self.put('x.txt', 'a\nb\nc\n')
        self.put('y.txt', 'a\nB\nc\n')
        diff = await self.call('diff_files', path=self.rel('x.txt'), other_path=self.rel('y.txt'))
        self.assertIn('-b', diff)
        self.assertIn('+B', diff)
        same = await self.call('diff_files', path=self.rel('x.txt'), text='a\nb\nc\n')
        self.assertNotIn('@@', same)
        both = await self.call('diff_files', path=self.rel('x.txt'))
        self.assertIn('other_path', both)

    async def test_hashes(self):
        data = bytes(range(256)) * 50
        self.put('h.bin', data)
        sha = await self.call('calculate_file_hash', path=self.rel('h.bin'))
        self.assertIn(hashlib.sha256(data).hexdigest(), sha)
        crc = await self.call('calculate_file_hash', path=self.rel('h.bin'), algorithm='crc32')
        self.assertIn(f'{zlib.crc32(data):08x}', crc)
        bad = await self.call('calculate_file_hash', path=self.rel('h.bin'), algorithm='rot13')
        self.assertIn('rot13', bad)

    async def test_encoding_answer(self):
        self.put('e.txt', 'обычный русский текст для проверки'.encode('utf-8'))
        self.put('e.bin', bytes(range(256)))
        text = await self.call('get_file_encoding', path=self.rel('e.txt'))
        self.assertIn('utf', text.lower())
        binary = await self.call('get_file_encoding', path=self.rel('e.bin'))
        self.assertIn('binary', binary)

    async def test_settings_file_is_refused(self):
        module = self.kernel.modules.kernel_get_module_info_atomic('files') if hasattr(
            self.kernel.modules, 'kernel_get_module_info_atomic') else None
        path = (module.path if module is not None else
                importlib.import_module('modules.files').__path__[0]).replace('\\', '/') + '/settings.toml'
        answer = await self.call('read_file', path=path)
        self.assertIn('read_settings', answer)

    async def test_the_user_settings_folder_is_refused(self):
        """Папка настроек пользователя — текущие файлы, защищённые хранилища, главный ключ: тулам файлов её нет
        (ТЗ `TZ_kernel_settings_storage_and_timers` §1); настройки — тулами read_settings / write_settings."""
        current = os.path.join(self.settings_dir, 'modules', 'files', 'settings.toml')
        os.makedirs(os.path.dirname(current), exist_ok=True)
        with open(current, 'w', encoding='utf-8') as stream:
            stream.write('# 1992\n')
        for path in (current, os.path.join(self.settings_dir, 'modules', 'files', 'settings.bin'), self.settings_dir):
            with self.subTest(path=path):
                answer = await self.call('read_file', path=path.replace('\\', '/'))
                self.assertIn('read_settings', answer)
        holder = os.path.dirname(self.settings_dir).replace('\\', '/')
        refused = await self.call('delete_file', path=holder, recursive='true')
        self.assertIn('settings', refused)
        self.assertTrue(os.path.exists(current), 'папка с настройками не удалена')

    async def test_the_kernel_defaults_file_is_refused(self):
        from kernel.settings import KERNEL_DEFAULTS_PATH
        answer = await self.call('read_file', path=KERNEL_DEFAULTS_PATH.replace('\\', '/'))
        self.assertIn('read_settings', answer)


class VirtualTwinTest(ToolsCase):
    async def test_twin_does_not_see_real_disks(self):
        self.put('r.txt', 'real')
        real = await self.call('read_file', path=self.rel('r.txt'))
        self.assertIn('real', real)
        twin = await self.call('virt_read_file', path=self.rel('r.txt'))
        self.assertNotIn('real', twin)


class RestoreTest(ToolsCase):
    async def test_restart_repeats_and_abort_explains(self):
        snapshot = importlib.import_module('modules.files.snapshot')
        common = importlib.import_module('modules.files.tools.common')
        self.put('s.txt', 'snap')

        class Activity:
            def __init__(self, name, arguments):
                self.tool_name = name
                self.arguments = arguments

        restart = snapshot.restore_body(Activity('read_file', (('path', self.workspace + '/' + self.rel('s.txt')),
                                                               ('line_numbers', 'false'))))
        value, error, _feed = await self.in_tool(restart)
        self.assertIsNone(error)
        self.assertEqual(value, 'snap')
        contracts = dict(self.module_state.TOOL_CONTRACTS)
        aborted = {name for name, contract in contracts.items() if contract == common.ABORT}
        self.assertEqual(aborted, {'append_to_file', 'append_markdown_section', 'move_file', 'append_binary_file',
                                   'apply_diff', 'apply_patch', 'insert_into_file', 'edit_file'})
        abort = snapshot.restore_body(Activity('virt_move_file', (('source', 'a'), ('destination', 'b'))))
        value, error, _feed = await self.in_tool(abort)
        self.assertIsNone(error)
        self.assertIn('state load', value)
