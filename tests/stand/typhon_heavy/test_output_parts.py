# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Реальные рабочие процессы Heavy, включая границу вызова экспортёра."""
import importlib

from kernel.entities.chunks import BinaryChunk
from tests.stand.typhon_heavy._support import HeavyStandCase


class OutputPartsTest(HeavyStandCase):
    def published(self, messages):
        return [c for m in messages if self.meta_of(m, 'forward_group') for c in m.chunks]

    def contents(self, chunks):
        return [bytes(c.try_read(0, c.size)) if isinstance(c, BinaryChunk) else c.text for c in chunks]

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
        self.assertEqual(parts[1].extension, 'csv')
        messages, answer = await self.call(script=script, paths='')
        self.assertEqual(self.contents(self.published(messages)), [path])
        self.assertEqual(self.script_output(answer, 'value'), [])
        settings = self.module_state.SETTINGS.scripts
        self.addCleanup(setattr, settings, 'files', settings.files)
        settings.files = False
        messages, answer = await self.call(script=script, paths=f'{self.work} r')
        self.assertEqual(self.contents(self.published(messages)), [path])
        self.assertIn('restricted', self.text_of(answer))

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
