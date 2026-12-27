# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля `typhon_heavy` (навык `modules` §13): настоящее ядро, настоящий модуль, настоящий процесс-песочница
библиотеки; в наборе — заглушка модуля изображений с фасадом Pillow в `.facades`.

Проверяет: регистрации и тишину; выгрузку без автоснятий; значение и печать скрипта с меткой `import`; что тексты
ошибок свои, а не библиотеки; каталог пакетов по `.facades` чужого модуля и тулы каталога; загрузку фасада в воркере
по объявленному пакету (фасад сам находит свою либу); отказы по аргументам; файловый путь «ядро ФС песочницы →
канал → обработчик модуля → акты» под правилами доступа; обрыв и рестарт по снимку."""
import asyncio
import dataclasses
import importlib
import os
import unittest

from kernel.entities.chunks import TextChunk
from kernel.render import TEMPLATE_ONLY
from tests._support.frames import as_module

from tests.stand.typhon_heavy._support import HAS_IMAGES, MODULE, TOOL, HeavyStandCase



class RegistrationsTest(HeavyStandCase):
    async def test_registrations_follow_the_canon(self):
        info = self.kernel.tools.kernel_get_tool_info_atomic(TOOL)
        self.assertTrue(info.external and info.required)
        meta = dict(info.meta)
        self.assertEqual(tuple(meta['auto_export_mark']), ('process', 'filesystem'))
        self.assertNotIn('only_direct_resolution', meta)
        self.assertTrue(meta['additionalmessages'])
        self.assertEqual(info.default_timeout, 600, 'сроки — таймаут тула (механика ядра)')
        lib = importlib.import_module(f'modules.{MODULE}.lib.typhon_heavy')
        self.assertGreater(lib.get_configuration()['task_timeout'], 3e9, 'своего предела у библиотеки фактически нет')
        for name in ('list_packages', 'describe_package'):
            tool = self.kernel.tools.kernel_get_tool_info_atomic(name)
            self.assertFalse(tool.external or tool.required)
            self.assertEqual(tool.group, 'python')
        functions = self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)
        self.assertEqual({f.name for f in functions}, {'get_tool_description_variable_value'})
        await self.catalog_ready()
        self.assert_no_warnings(self.kernel)

    async def test_unload_leaves_no_registrations_behind(self):
        await self.catalog_ready()
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())


class RunTest(HeavyStandCase):
    async def test_selected_inputs_without_files(self):
        _, answer = await self.call(script='attachments')
        self.assertEqual(self.script_output(answer, 'value'), ['[]'])
        item = TextChunk('one\ntwo')
        _, answer = await self.call(script='[item["text"] for item in attachments]', attachments=(item, item))
        self.assertEqual(self.script_output(answer, 'value'), [repr([item.text, item.text])])
        with as_module('tester'):
            binary = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'')
        _, answer = await self.call(script='print("unexpected")', attachments=(item, binary))
        self.assertIn('Files cannot report', self.text_of(answer))
        self.assertFalse(self.script_output(answer, 'stdout'))

    async def test_value_and_print(self):
        messages, answer = await self.call(script='print("HELLO")\nx = 40\nx + 2')
        text = self.text_of(answer)
        self.assertIn('42', text)
        self.assertNotIn('HELLO', text)
        self.assertIn('forbidden', text, 'напоминание о разрешённой части языка: «запрещено всё, кроме …»')
        self.assertEqual(self.meta_of(answer, 'import'), MODULE)
        streamed = [m for m in messages[1:-1] if 'HELLO' in self.text_of(m)]
        self.assertTrue(streamed, 'печать пришла в ленту тула по ходу')
        self.assertTrue(all(self.meta_of(m, 'import') == MODULE for m in streamed))
        self.assert_no_warnings(self.kernel)

    async def test_program_text_reaches_the_recipient_before_its_own_length_check(self):
        for expression, expected in (('""', ['']), ('None', []), ('"Ж" * 10000', ['Ж' * 10000]),
                                     ('"Ж" * 16000', ['Ж' * 16000]), ('"Ж" * 16001', ['Ж' * 16001])):
            for script in (expression, f'exit({expression})'):
                with self.subTest(script=script):
                    _, answer = await self.call(script=script)
                    self.assertEqual(self.script_output(answer, 'value'), expected)

    async def test_script_output_value_is_independent_of_print(self):
        messages, answer = await self.call(script='print("HELLO")\n"a\\nb"')
        self.assertEqual(self.script_output(answer, 'value'), ['a\nb'])
        self.assertEqual(self.script_output(answer, 'stdout'), [])
        self.assertEqual([c.text for c in self.local_prints(messages)], ['HELLO\n'])
        self.assertNotIn('HELLO', self.text_of(answer))
        for chunk in answer.chunks:
            if chunk.text != 'a\nb':
                self.assertFalse(chunk.meta.pairs())
        _, answer = await self.call(script='x = [1, "y"]\nx')
        self.assertEqual(self.script_output(answer, 'value'), ["[1, 'y']"])
        for script in ('x = 1', 'b"\\x00"', '1 / 0'):
            _, answer = await self.call(script=script)
            self.assertEqual(self.script_output(answer, 'value'), [], script)
            self.assertEqual(self.script_output(answer, 'stdout'), [], script)

    async def test_large_print_is_a_complete_local_text_file(self):
        self.module_state.SETTINGS.limits.max_console_chars = 10
        messages, answer = await self.call(script='print("x" * 50)\n1')
        chunk, = self.local_prints(messages)
        self.assertEqual((chunk.type_hint, chunk.extension), ('text/plain', 'txt'))
        self.assertEqual(bytes(chunk.try_read(0, chunk.size)), b'x' * 50 + b'\n')
        self.assertEqual(self.script_output(answer, 'stdout'), [])
        self.assertEqual(self.script_output(answer, 'value'), ['1'])

    async def test_inputs_arrive_as_variables_unspoiled(self):
        text = "message: |-\n  раз\n  'два' \"три\"\n  «ёлочки»\nsender: agt_1\nn: 21\n"
        _, answer = await self.call(script='f"{sender}|{message}|{n * 2}"', inputs=text)
        self.assertEqual(self.script_output(answer, 'value'), ['agt_1|раз\n\'два\' "три"\n«ёлочки»|42'])
        for inputs, marker in (('x: [1, 2', 'YAML'), ('- 1', 'mapping'), ('2x: 1', '2x'), ('x: !tag y', "'x'")):
            _, answer = await self.call(script='print("ran")\n1', inputs=inputs)
            text = self.text_of(answer)
            self.assertIn('inputs', text)
            self.assertIn(marker, text)
            self.assertNotIn('ran', text, 'при отказе скрипт не запускается')

    async def test_errors_carry_the_library_reason(self):
        """Ошибка скрипта — с текстом самой библиотеки (решение владельца 10.11: её тексты нейтральны и пишутся для
        модели; трасса `shepherd` 09.11 — общая фраза «an invalid value» не давала агенту ничего). Лексема и позиция —
        наши; оператору — та же причина оповещением."""
        _, answer = await self.call(script='x = 1\ny = (')
        text = self.text_of(answer)
        self.assertIn('Error while running `(` (line 2, column 5)', text)
        self.assertIn('never closed', text)
        _, answer = await self.call(script='f = lambda x: x')
        self.assertIn('Error while running `lambda` (line 1, column 5)', self.text_of(answer))
        _, answer = await self.call(script='x = 1\ny = undefined_name + 1')
        text = self.text_of(answer)
        self.assertIn('Error while running `undefined_name` (line 2, column 5): could not execute', text)
        self.assertIn("name 'undefined_name' is not defined", text)
        self.assertNotIn('line 2: name', text, 'приставка позиции библиотеки срезана: позицию называем сами')
        notes = self.notifications(self.kernel, code='typhon_heavy.script_error')
        self.assertTrue(any('undefined_name' in note.payload['detail'] for note in notes))

    async def test_runaway_is_stopped_with_a_neutral_text(self):
        # Запас — малый: тест о тексте остановки, а не о размере запаса (умолчание 10⁹ — решение владельца 12.11 —
        # бесконечный цикл тратит минуты).
        self.module_state.SETTINGS.limits.serotonin = 20_000_000
        _, answer = await self.call(script='while True:\n    pass')
        text = self.text_of(answer)
        self.assertIn('too much work', text)
        for word in ('serotonin', 'cortisol', 'budget', 'limit', 'burnout'):
            self.assertNotIn(word, text.lower())
        self.assertIs(self.meta_of(answer, 'typhon_heavy.stopped_by_guard'), True)
        self.assertTrue(self.notifications(self.kernel, code='typhon_heavy.script_stopped'))

    async def test_what_the_warbler_agent_wrote_now_runs(self):
        """Трасса warbler 12.11 (TyphonHeavy 0.11.1): `return a, b` без скобок, генератор с кортежем в скобках как целью
        цикла внутри вызова, `%`-форматирование строки — так, как пишет модель."""
        script = ('def bounds(cells):\n'
                  '    rows = [r for (r, c) in cells]\n'
                  '    return min(rows), max(rows)\n'
                  'cells = [(1, 2), (3, 4), (2, 5)]\n'
                  'low, high = bounds(cells)\n'
                  'taken = set((r, c) for (r, c) in cells)\n'
                  'print("%s-%d rows, %5.2f filled" % ("grid", high - low, len(taken) / 4))\n'
                  '"%(n)d cells" % {"n": len(taken)}')
        messages, answer = await self.call(script=script)
        text = self.text_of(answer)
        self.assertEqual([c.text for c in self.local_prints(messages)], ['grid-2 rows,  0.75 filled\n'])
        self.assertIn('3 cells', text, text)
        self.assertNotIn('Error while running', text, text)


@unittest.skipUnless(HAS_IMAGES, 'модуль изображений не внесён в репозиторий')
class CatalogTest(HeavyStandCase):
    async def test_facade_of_another_module_is_in_the_catalog(self):
        catalog = await self.catalog_ready()
        package = catalog.find('pillow')
        self.assertIsNotNone(package)
        self.assertEqual(package.module, 'images')
        # Видимые имена — как у настоящей библиотеки (библиотека 0.11, канон v26.195): ни «subset», ни имён устройства.
        self.assertIn('Image', package.types)
        self.assertIn(('Image', 'PilImageModule'), package.entries)
        _, answer = await self.call('list_packages')
        self.assertIn('Pillow (module images)', self.text_of(answer))
        _, answer = await self.call('describe_package', package='Pillow')
        described = self.text_of(answer)
        self.assertIn('new(mode: str', described)
        for word in ('subset', 'facade', 'typhon', 'sandbox'):
            self.assertNotIn(word, described.lower())
        self.assert_no_warnings(self.kernel)

    async def test_two_packages_with_a_class_of_the_same_name_run_together(self):
        """Класс `Image` есть у Pillow и у щупа стенда. Тело тула называет тип парой «пакет/класс» (библиотека 0.11):
        с голым именем класса прогон с обоими пакетами — ошибка настройки до старта (так Pillow и Documents не
        работали вместе из-за `Font`)."""
        await self.catalog_ready()
        script = ('from PIL import Image\n'
                  'picture = Image.new("RGB", (4, 3), "white")\n'
                  'f"{stamp.word()} {picture.size[0]}x{picture.size[1]}"')
        _, answer = await self.call(script=script, packages='FileProbe;Pillow')
        text = self.text_of(answer)
        self.assertIn('stamp 4x3', text)
        self.assertFalse(self.notifications(self.kernel, code='typhon_heavy.host_setup'), text)
        self.assert_no_warnings(self.kernel)

    async def test_sections_of_a_package(self):
        catalog = await self.catalog_ready()
        groups = dict(catalog.find('Pillow').groups)
        self.assertIn('vector', groups)
        _, answer = await self.call('describe_package', package='Pillow', section='vector')
        self.assertIn('open_vector', self.text_of(answer))
        _, answer = await self.call('describe_package', package='Pillow', section='no_such')
        self.assertIn('has no section', self.text_of(answer))

    async def test_declared_package_loads_in_the_sandbox(self):
        await self.catalog_ready()
        _, answer = await self.call(script='1 + 1', packages='Pillow')
        self.assertIn('2', self.text_of(answer))
        self.assertNotIn('could not be loaded', self.text_of(answer))
        self.assert_no_warnings(self.kernel)

    async def test_pillow_entry_point_draws_and_saves(self):
        """Точка входа `Image` фасада Pillow модуля images: скрипт создаёт картинку и сохраняет её в объявленный путь —
        через ядро ФС песочницы, канал и акты."""
        catalog = await self.catalog_ready()
        self.assertIn('Image', dict(catalog.find('Pillow').entries))
        script = (f'img = Image.new("RGB", (4, 3), (255, 0, 0))\n'
                  f'img.save("{self.work}/red.png")\n'
                  f'(img.width, img.height)')
        _, answer = await self.call(script=script, packages='Pillow', paths=f'{self.work} rw')
        self.assertIn('(4, 3)', self.text_of(answer))
        self.assertEqual(self.read('red.png')[:8], b'\x89PNG\r\n\x1a\n')
        self.assert_no_warnings(self.kernel)

    async def test_unknown_package_is_refused_with_the_list(self):
        await self.catalog_ready()
        _, answer = await self.call(script='1', packages='Pillow; numpy')
        text = self.text_of(answer)
        self.assertIn('numpy', text)
        self.assertIn('Pillow', text)

    async def test_resolver_gives_package_list(self):
        await self.catalog_ready()
        api = importlib.import_module(f'modules.{MODULE}.public.api')
        values = api.get_tool_description_variable_value(('package_list', 'package_count'), TOOL, None, None)
        self.assertEqual(values['package_count'], 2)          # Pillow модуля images и щуп стенда
        self.assertIn('Pillow', values['package_list'])

    async def test_description_carries_the_language_by_detail(self):
        """Описание `run_python` (решение владельца 10.11; трассы `obsidian`/`shepherd` 09.11 — агент не знал языка и
        искал `import`, `open`, `dir()`): полная подробность — языковой текст библиотеки целиком, остальные — выжимка.
        TyphonHeavy 0.9.0: текст языка и ветки описания — по флагу файлов скрипта (`[scripts].files`)."""
        await self.catalog_ready()
        api = importlib.import_module(f'modules.{MODULE}.public.api')
        tool = importlib.import_module(f'modules.{MODULE}.tools.run_python')
        settings = self.module_state.SETTINGS.scripts
        self.addCleanup(setattr, settings, 'files', settings.files)
        for files in (True, False):
            settings.files = files
            language = self.module_state.LANGUAGE_PROMPTS[files]
            self.assertIn('import', language)
            self.assertEqual('no open()' in language, not files, files)
            rendered = {}
            for lod in (1.0, 0.5, 0.0):
                options = dataclasses.replace(TEMPLATE_ONLY, lod=lod)
                template = self.kernel.kernel_parse_text_template_non_atomic(tool.DESCRIPTION['en'], options)
                keys = self.kernel.kernel_get_template_data_names_non_atomic(template)
                values = api.get_tool_description_variable_value(keys, TOOL, None, None)
                rendered[lod] = await self.kernel.kernel_render_text_async(template, dict(values), options)
                self.assertEqual('open(path, newline="")' in rendered[lod], files, (files, lod))
                self.assertIn('Use `import re` at module level', rendered[lod])
            self.assertIn(language.strip()[:200], rendered[1.0])
            self.assertNotIn(language.strip()[:200], rendered[0.0])
            self.assertIn("`import` works for `math`, `re`, `tre` and the declared packages' modules", rendered[0.0])
            self.assertEqual('Files: open(), with, os, os.path' in rendered[0.0], files, files)
            self.assertEqual('No open()' in rendered[0.0], not files, files)
            self.assertNotIn('There is no `import`', rendered[1.0])


class ScriptFilesTest(HeavyStandCase):
    """TyphonHeavy 0.9.0, решение владельца 10.11: скрипт сам работает с файлами (`open`, `with`, `os`) в разрешённых
    ему папках; `import` того, что есть, принимается (с 0.11.1 — без заметки)."""

    async def test_open_with_and_os_inside_the_run_folders(self):
        """Файл, записанный скриптом в объявленную папку, лежит на диске; чтение, `os.makedirs`, `os.path` — там же.
        (На стенде модуля файлов нет — папок /mnt/* тоже: папка скрипта — аргументом paths.)"""
        root = self.work.replace('\\', '/')
        script = (f'with open("{root}/a.txt", "w") as f:\n'
                  '    f.write("строка один\\n")\n'
                  f'os.makedirs("{root}/d/e", exist_ok=True)\n'
                  f'with open("{root}/a.txt") as f:\n'
                  '    text = f.read()\n'
                  f'[text, os.path.exists("{root}/a.txt"), os.path.isdir("{root}/d/e"), sorted(os.listdir("{root}"))]')
        _, answer = await self.call(script=script, paths=f'{self.work} rw')
        said = self.text_of(answer)
        self.assertIn('строка один', said)
        self.assertIn("True, True, ['a.txt', 'd']", said)
        with open(os.path.join(self.work, 'a.txt'), encoding='utf-8') as stream:
            self.assertEqual(stream.read(), 'строка один\n')

    async def test_makedirs_creates_a_missing_declared_root(self):
        with as_module('tester'):
            self.kernel.globals.kernel_global_set_atomic('working_dir', self.work)
        script = ('import os\n'
                  'os.makedirs("drafts/word/_rels", exist_ok=True)\n'
                  'os.makedirs("drafts/word/_rels", exist_ok=True)\n'
                  'os.path.isdir("drafts/word/_rels")')
        _, answer = await self.call(script=script, paths='drafts rw')
        self.assertEqual(self.script_output(answer, 'value'), ['True'])
        self.assertTrue(os.path.isdir(os.path.join(self.work, 'drafts', 'word', '_rels')))
        _, answer = await self.call(script='os.makedirs("drafts/word/_rels")', paths='drafts rw')
        self.assertIn('FileExistsError', self.text_of(answer))

    async def test_makedirs_keeps_parent_and_target_checks(self):
        with as_module('tester'):
            self.kernel.globals.kernel_global_set_atomic('working_dir', self.work)
        self.put('occupied', b'preserve')
        cases = (('missing/child', 'missing/child rw', 'FileNotFoundError'),
                 ('read-only', 'read-only r', 'PermissionError'),
                 ('occupied', 'occupied rw', 'NotADirectoryError'))
        for path, paths, outcome in cases:
            with self.subTest(path=path):
                _, answer = await self.call(script=f'os.makedirs({path!r}, exist_ok=True)', paths=paths)
                self.assertIn(outcome, self.text_of(answer))
        self.assertFalse(os.path.exists(os.path.join(self.work, 'missing')))
        self.assertFalse(os.path.exists(os.path.join(self.work, 'read-only')))
        self.assertEqual(self.read('occupied'), b'preserve')

    async def test_missing_file_is_a_python_error_with_the_script_path(self):
        missing = self.work.replace('\\', '/') + '/нет.txt'
        _, answer = await self.call(script=f'open("{missing}").read()', paths=f'{self.work} r')
        said = self.text_of(answer)
        self.assertIn('No such file or directory', said)
        self.assertIn(f"'{missing}'", said)                 # путь — как написал скрипт

    async def test_writing_outside_the_declared_folder_is_refused(self):
        _, answer = await self.call(script='open("/etc/x.txt", "w")', paths=f'{self.work} rw')
        self.assertIn('Error', self.text_of(answer))
        self.assertFalse(os.path.exists('/etc/x.txt'))

    async def test_files_off_keeps_open_blocked(self):
        settings = self.module_state.SETTINGS.scripts
        self.addCleanup(setattr, settings, 'files', settings.files)
        settings.files = False
        target = self.work.replace('\\', '/') + '/x.txt'
        _, answer = await self.call(script=f'open("{target}", "w")', paths=f'{self.work} rw')
        self.assertNotIn('No such file', self.text_of(answer))
        self.assertIn('open', self.text_of(answer))
        self.assertFalse(os.path.exists(os.path.join(self.work, 'x.txt')))

    async def test_import_of_what_is_here_is_accepted_and_of_the_rest_is_explained(self):
        _, answer = await self.call(script='import math\nmath.floor(2.5)')
        said = self.text_of(answer)
        self.assertIn('2', said)
        # Библиотека 0.11.1: после импорта того, что есть, — тишина (заметка «import is not needed» сбивала модель).
        self.assertNotIn('import is not needed', said)
        _, answer = await self.call(script='import json\n1')
        self.assertIn("module 'json' is not available here", self.text_of(answer))


class ArgumentsTest(HeavyStandCase):

    async def test_bad_paths_are_refused(self):
        _, answer = await self.call(script='1', paths='/tmp/.. rw')
        self.assertIn('not run', self.text_of(answer))
        _, answer = await self.call(script='1', paths=f'{self.work} rw\n{self.work} r')
        self.assertIn('has conflicting access modes', self.text_of(answer))

    async def test_repeated_path_with_the_same_mode_can_be_read(self):
        self.put('example.txt', b'repeated access rule')
        root = self.work.replace('\\', '/')
        paths = '\n'.join((f'{root} r', f'{root}/ r', f'{root} r', f'{root} r'))
        _, answer = await self.call(script=f'open("{root}/example.txt").read()', paths=paths)
        self.assertEqual(self.script_output(answer, 'value'), ['repeated access rule'])



class FileChannelTest(HeavyStandCase):
    """Файловый путь целиком через настоящий тул `run_python`: точка входа фасада-щупа из каталога, ядро ФС песочницы,
    канал, обработчик модуля в контексте тела тула, акты `fs.*`, слой правил библиотеки. `lstat` — базовым
    актом ядра `fs.file.link_info`."""

    async def run_probe(self, script, paths):
        await self.catalog_ready()
        _, answer = await self.call(script=script, packages='FileProbe', paths=paths)
        return self.text_of(answer)

    async def test_inputs_key_clashing_with_a_package_entry_is_refused(self):
        await self.catalog_ready()
        _, answer = await self.call(script='print("ran")\n1', packages='FileProbe', inputs='probe: 1')
        text = self.text_of(answer)
        self.assertIn("'probe'", text)
        self.assertNotIn('ran', text, 'при отказе скрипт не запускается')
        self.assert_no_warnings(self.kernel)

    async def test_read_write_list_under_rules(self):
        self.put('in.txt', b'payload')
        text = await self.run_probe(f'probe.write("{self.work}/out.txt", probe.read("{self.work}/in.txt") + b"!")\n'
                                    f'probe.names("{self.work}")', f'{self.work} rw')
        self.assertEqual(self.read('out.txt'), b'payload!')
        self.assertIn("['in.txt', 'out.txt']", text)
        self.assert_no_warnings(self.kernel)

    async def test_closed_path_is_not_found(self):
        self.put('secret.txt', b'x')
        text = await self.run_probe(f'probe.read("{self.work}/secret.txt")', f'{self.work}/open r')
        self.assertIn('Error while running', text)
        self.assertNotIn('Result:', text)

    async def test_large_file_is_read_in_windows(self):
        data = bytes(range(256)) * (3 * 1024 * 1024 // 256 + 7)
        self.put('big.bin', data)
        text = await self.run_probe(f'len(probe.read("{self.work}/big.bin"))', f'{self.work} r')
        self.assertIn(str(len(data)), text)


class SnapshotTest(HeavyStandCase):

    async def test_run_python_aborts_and_catalog_tools_restart(self):
        snapshot = importlib.import_module(f'modules.{MODULE}.snapshot')

        class Activity:
            def __init__(self, tool_name, arguments):
                self.tool_name = tool_name
                self.arguments = arguments

        text = await snapshot.restore_body(Activity(TOOL, (('script', '1'),)))()
        self.assertIn('restart', text)
        await self.catalog_ready()
        message = await snapshot.restore_body(Activity('list_packages', ()))()
        if HAS_IMAGES:
            self.assertIn('Pillow (module images)', self.text_of(message))


class DoorWaitTest(HeavyStandCase):
    """Ожидание с пределом двери хоста — в задаче вызывающего, срок стережёт сторож хоста (выгружающемуся модулю ядро
    новых задач не даёт)."""

    async def test_deadline_raises_timeout_and_the_task_lives_on(self):
        door = self.module_state.HOST
        with self.assertRaises(TimeoutError):
            await door.wait_for(door.sleep(30), 1)
        await asyncio.sleep(0)                      # отмена снята: следующая точка ожидания не падает
        self.assertEqual(asyncio.current_task().cancelling(), 0)
        self.assertEqual(await door.wait_for(asyncio.sleep(0, result='done'), 5), 'done')

    async def test_parallel_waits_keep_their_own_deadlines(self):
        door = self.module_state.HOST

        async def short():
            with self.assertRaises(TimeoutError):
                await door.wait_for(door.sleep(30), 1)
            return 'short'

        async def long():
            return await door.wait_for(door.sleep(2), 20)

        self.assertEqual(await asyncio.gather(short(), long()), ['short', None])
        self.assert_no_warnings(self.kernel)

    async def test_shutdown_after_a_call_is_quiet(self):
        await self.catalog_ready()
        await self.call(script='1 + 1')
        await self.kernel.kernel_shutdown_async(0)
        self.assert_no_warnings(self.kernel)



class WindowsPathTest(HeavyStandCase):
    """Рабочая папка и пути перечня с диском Windows — абсолютные (дверь ядра `kernel_is_absolute_path_atomic`;
    было «начинается с /»: на Windows рабочая папка молча не подхватывалась, трасса durban)."""

    async def test_windows_working_dir_is_taken_and_a_relative_path_is_joined_to_it(self):
        access = importlib.import_module(f'modules.{MODULE}.access')
        with as_module('tester'):
            self.kernel.globals.kernel_global_set_atomic('working_dir', 'C:\\Users\\user\\Documents')
        base = access.working_dir()
        self.assertEqual(base, 'C:\\Users\\user\\Documents')
        for paths, folder, expected in (
            ('notes rw', base, ('C:/Users/user/Documents/notes', 'rw')),
            ('D:\\data r', None, ('D:/data', 'ro')),
            ('D:/ rw', None, ('D:/', 'rw')),
        ):
            self.assertEqual([(rule.path, rule.mode) for rule in access._declared(paths, folder).values()], [expected])
        with self.assertRaisesRegex(ValueError, 'UNC'):
            access._declared(r'\\server\share r', None)


if __name__ == '__main__':
    unittest.main()
