# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Реальные рабочие процессы Heavy, включая границу вызова экспортёра."""
import importlib

from tests.stand.typhon_heavy._support import HeavyStandCase


class OutputPartsTest(HeavyStandCase):
    async def test_declared_export_and_guest_tuple_are_different(self):
        await self.catalog_ready()
        script = '''print("preview", stamp, sep=":", end="")
publish_result("label", stamp, b"raw", b"", sep=" ", end="!")
publish_result((b"literal", "image/png", "png"), end="")
publish_result(str(stamp), f"{stamp}", [stamp], sep="", end="")
stamp.as_mode("mapping")
publish_result(stamp, end="")
"done"'''
        messages, answer = await self.call(script=script, packages='FileProbe')
        self.assertEqual(self.script_output(answer, 'value'), ['done'], self.text_of(answer))
        self.assertEqual(self.contents(self.local_prints(messages)), ['preview', ':', b'PNGDATA'])
        chunks = self.published(messages)
        self.assertEqual(self.contents(chunks[:8]), ['label', ' ', b'PNGDATA', ' ', b'raw', ' ', b'', '!'])
        self.assertEqual((chunks[2].type_hint, chunks[2].extension), ('image/png', 'png'))
        self.assertEqual(len(chunks[8:]), 3)
        self.assertIn('literal', chunks[8].text)
        self.assertTrue(all(c.text for c in chunks[9:]))
        self.assertEqual(chunks[-1].text, "{'size': 7}")

    async def test_custom_tail_preserves_the_exporter_format(self):
        await self.catalog_ready()
        script = 'publish_result(stamp, id_tail="Обложка", end="")'
        messages, answer = await self.call(script=script, packages='FileProbe')
        chunks = self.published(messages)
        self.assertEqual(self.contents(chunks), [b'PNGDATA'], self.text_of(answer))
        self.assertEqual((chunks[0].visible_name, chunks[0].type_hint), ('Обложка.png', 'image/png'))
        messages, answer = await self.call(script='publish_result(stamp, extension="jpg")', packages='FileProbe')
        self.assertEqual(self.published(messages), [])
        self.assertIn('extension', self.text_of(answer))

    async def test_program_files_only_show_an_untagged_size(self):
        await self.catalog_ready()
        for last, size in (('exit(stamp)', 7), ('stamp', 7), ('[stamp, stamp]', 7),
                           ('{"a": [stamp], "b": b"xx"}', 9), ('b""', 0),
                           ('b"x" * 1234567', 1234567), ('(b"literal", "image/png", "png")', 7)):
            with self.subTest(last=last):
                messages, answer = await self.call(script=last, packages='FileProbe')
                text = self.text_of(answer)
                texts = importlib.import_module('modules.typhon_heavy.texts')
                self.assertEqual(text.split('\n\n', 1)[0], texts.text('value_header') + '\n' +
                                 texts.text('binary_value', size=size))
                self.assertNotIn('PNGDATA', text)
                self.assertFalse(self.script_output(answer, 'value'))
                self.assertFalse(self.published(messages))
        _, answer = await self.call(script='stamp.as_mode("mapping")\n[stamp,stamp]', packages='FileProbe')
        self.assertEqual(self.script_output(answer, 'value'), ["[{'size': 7}, {'size': 7}]"])

    async def test_only_the_program_text_can_be_a_graph_reply(self):
        from types import SimpleNamespace
        from modules.graphs.tools.node import _Node, SCRIPT_KIND
        await self.catalog_ready()
        node = _Node(None, SimpleNamespace(kind=SCRIPT_KIND), None)
        for statement, expected in [('exit(stamp)', None), ('exit(None)', None),
                                    ('exit("")', ''), ('"return to sender"', 'return to sender')]:
            with self.subTest(statement=statement):
                script = 'print(stamp, end="")\n' + statement
                messages, answer = await self.call(script=script, packages='FileProbe')
                self.assertEqual(self.contents(self.local_prints(messages)), [b'PNGDATA'])
                self.assertFalse(self.published(messages))
                self.assertEqual(node.output_of(answer), expected)

    async def test_program_refusal_keeps_the_facade_reason(self):
        await self.catalog_ready()
        for expr in ('exit(stamp)', '[stamp]'):
            messages, answer = await self.call(script='stamp.as_mode("refuse")\n' + expr, packages='FileProbe')
            self.assertIn('choose another format', self.text_of(answer))
            self.assertFalse(self.script_output(answer, 'value'))
            self.assertFalse(self.published(messages))

    def test_summary_handles_cycles_and_binary_keys_before_formatting(self):
        runner = importlib.import_module('modules.typhon_heavy.tools.run_python')
        value = []
        value.append(value)
        self.assertIsNone(runner._binary_size(value))
        value.append({b"key": (b"", b"ab")})
        for _ in range(35):
            value = [value, value]
        self.assertEqual(runner._binary_size(value), 5)
        self.assertEqual(runner._binary_size(value, inline_limit=20000), 5)
        self.assertIsNone(runner._binary_size([b'abc'], inline_limit=13))
        self.assertEqual(runner._binary_size([b'abc'], inline_limit=12), 3)

    async def test_pure_text_fields_remain_one_record_including_separator_and_ending(self):
        messages, answer = await self.call(script='publish_result("item", 7, True, sep=" / ", end="!\\n")')
        self.assertEqual(self.contents(self.published(messages)), ['item / 7 / True!\n'], self.text_of(answer))

    async def test_recoverable_export_preserves_argument_positions(self):
        await self.catalog_ready()
        messages, answer = await self.call(packages='FileProbe', script='''stamp.as_mode("refuse")
publish_result(stamp, b"one", stamp, "two", stamp, sep="|", end="")
stamp.as_mode("image")
publish_result(stamp, end="")
"done"''')
        self.assertEqual(self.script_output(answer, 'value'), ['done'], self.text_of(answer))
        items = self.contents(self.published(messages))
        self.assertEqual(items[1:4], ['|', b'one', '|'])
        self.assertEqual(items[5:8], ['|', 'two', '|'])
        for index in (0, 4, 8):
            self.assertIn('Export error (argument %d, Image)' % (index // 2 + 1), items[index])
            self.assertIn('choose another format', items[index])
        self.assertEqual(items[9:], [b'PNGDATA'])

    async def test_contract_violations_stop_after_already_completed_parts(self):
        await self.catalog_ready()
        for mode in ('invalid', 'fail', 'unpaid'):
            with self.subTest(mode=mode):
                messages, answer = await self.call(packages='FileProbe', script=f'''stamp.as_mode("{mode}")
try:
    publish_result(b"before", stamp, b"after", sep="", end="")
except BaseException:
    publish_result("caught")
"done"''')
                self.assertEqual(self.contents(self.published(messages)), [b'before'], self.text_of(answer))
                self.assertEqual(self.script_output(answer, 'value'), [])
                self.assertNotIn('private detail', self.text_of(answer))

    async def test_file_uses_script_permissions_and_has_no_implicit_newline(self):
        path = self.work.replace('\\', '/') + '/input.csv'
        self.put('input.csv', b'a,b\r\n')
        script = f'publish_result("{path}", end="")\npublish_result(file="{path}")\n42'
        messages, answer = await self.call(script=script, paths=f'{self.work} r')
        parts = self.published(messages)
        self.assertEqual(self.contents(parts), [path, b'a,b\r\n'], self.text_of(answer))
        self.assertEqual((parts[1].custom_tail, parts[1].extension, parts[1].visible_name),
                         ('input', 'csv', 'input.csv'))
        messages, answer = await self.call(script=script, paths='')
        self.assertEqual(self.contents(self.published(messages)), [path])
        self.assertEqual(self.script_output(answer, 'value'), [])
        settings = self.module_state.SETTINGS.scripts
        self.addCleanup(setattr, settings, 'files', settings.files)
        settings.files = False
        messages, answer = await self.call(script=script, paths=f'{self.work} r')
        self.assertEqual(self.contents(self.published(messages)), [path])
        self.assertIn('restricted', self.text_of(answer))

    async def test_republishing_after_a_write_preserves_both_versions(self):
        self.put('Report.csv', b'report')
        path = self.work.replace('\\', '/') + '/Report.csv'
        script = f'''path = {path!r}
publish_result(file=path)
with open(path, 'wb') as out:
    out.write(b'edited')
publish_result(file=path)
publish_result(b'raw', end="")'''
        messages, answer = await self.call(script=script, paths=f'{self.work} rw')
        parts = self.published(messages)
        self.assertEqual(self.contents(parts), [b'report', b'edited', b'raw'], self.text_of(answer))
        self.assertEqual([c.custom_tail for c in parts], ['Report', 'Report', None])
        self.assertEqual(len({c.id for c in parts}), 3)

    async def test_named_file_header_checks_the_leaf_before_accepting_data(self):
        output = importlib.import_module('modules.typhon_heavy.output')
        receiver = output.OutputReceiver(None, (), 100, None, None)
        for name in ('', None, 1, 'a/b.txt', 'a\\b.txt', 'a./csv', '..', 'a__b.txt', 'a.b__c', 'я' * 128):
            with self.subTest(name=name), self.assertRaises(OSError):
                receiver.receive('piece', (True, True, 'file', name, None, 3), b'ab', False)
            self.assertIsNone(receiver.pending)
        for header in ((False, True, 'file', 'a.csv', None, 0), (True, True, 'file', 'a.csv', 'png', 0)):
            with self.assertRaises(PermissionError):
                receiver.receive('piece', header, b'', True)
        self.assertFalse(receiver.published)

    async def test_text_windows_and_cumulative_display_limit(self):
        self.module_state.SETTINGS.limits.max_console_chars = 5
        size = 262143
        messages, answer = await self.call(script=f'''print("12345", end="")
publish_result("ЖЖ", end="")
publish_result("ЖЖЖ", end="")
publish_result("🌱", end="")
publish_result("A" * {size} + "😀🍏", end="")
publish_result(b"plain utf-8", end="")
42''')
        self.assertEqual(self.script_output(answer, 'value'), ['42'], self.text_of(answer))
        self.assertEqual(self.contents(self.local_prints(messages)), ['12345'])
        parts = self.published(messages)
        self.assertEqual(self.contents(parts), ['ЖЖ', 'ЖЖЖ', '🌱'.encode(), ('A' * size + '😀🍏').encode(), b'plain utf-8'])
        self.assertEqual([(c.type_hint, c.extension) for c in parts[2:]],
                         [('text/plain', 'txt'), ('text/plain', 'txt'), (None, 'bin')])

    async def test_rejected_frame_never_commits_the_incomplete_body(self):
        output = importlib.import_module('modules.typhon_heavy.output')
        receiver = output.OutputReceiver(None, (), 100, None, None)
        receiver.receive('piece', (True, True, 'bytes', None, 'png', 10), b'abc', False)
        for args in ((None, b'', True), (None, b'12345678', True),
                     ((True, True, 'bytes', None, '../file', 0), b'', True),
                     ((True, True, 'attachment', 0, None, 1), b'', True),
                     ((True, True, 'bytes', None, 'bin', 2**40), b'', True)):
            with self.assertRaises(PermissionError):
                receiver.receive('piece', *args)
        receiver.close()
        self.assertIsNone(receiver.message)
        self.assertIsNone(receiver.pending)
        self.assertFalse(receiver.published)
