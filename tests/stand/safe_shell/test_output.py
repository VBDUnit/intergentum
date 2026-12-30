# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""A real shell worker and receiver. Observe messages before the tool disappears."""
from unittest.mock import patch

from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from tests._support.frames import as_module
from tests.stand.safe_shell._support import ShellStandCase


class OutputTest(ShellStandCase):
    def items(self, key='forward_group'):
        return [c for m in self.messages if self.meta_of(m, key) for c in m.chunks]

    def bodies(self, key='forward_group'):
        return [bytes(c.try_read(0, c.size)) if isinstance(c, BinaryChunk) else c.text for c in self.items(key)]

    def attach(self, *values):
        with as_module('tester'):
            items = tuple(self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
                v, extension='dat', id_tail='sample') if isinstance(v, bytes) else TextChunk(v) for v in values)
            self.kernel.activities.kernel_add_message_atomic(self.root, Message(items, author=self.root))
        return items

    async def test_empty_missing_partial_negative_and_hidden_error(self):
        self.put('good', b'alpha\n')
        self.put('empty', b'')
        for line, expected in (
                ('cat empty', [b'']), ('cat missing', []), ('cat good missing', []),
                ('cat good missing | cat', []), ('grep absent good', [b'']),
                ('grep -s alpha missing | wc -c', []), ('grep -s alpha good missing', []),
                ('grep absent good | wc -c', [b'0\n']), ('cat missing 2>&1 | cat', []),
                ('cat good > /dev/null', []), ('cat good', [b'alpha\n'])):
            with self.subTest(line=line):
                reply = await self.call(f'cd {self.work} && {line} | publish_result --name out.bin',
                                        'cd, cat, grep, wc, publish_result', f'{self.work} rw')
                self.assertEqual(self.bodies(), expected, self.text_of(reply))
                self.assertEqual(self.meta_of(reply, 'safe_shell.exit_code'), 0 if expected else 1)

    async def test_single_file_declaration_and_shell_start_directory(self):
        self.put('white.txt', b'White')
        with as_module('tester'):
            self.kernel.globals.kernel_global_set_atomic('working_dir', self.work)
        for operand in ('white.txt', f'{self.work}/white.txt'):
            reply = await self.call(f'pwd && publish_result --file "{operand}"', 'pwd, publish_result',
                                    'white.txt r')
            exit_code = self.meta_of(reply, 'safe_shell.exit_code')
            if operand == 'white.txt':
                self.assertNotEqual(exit_code, 0, self.text_of(reply))
                self.assertEqual(self.bodies(), [])
            else:
                self.assertEqual(exit_code, 0, self.text_of(reply))
                self.assertEqual(self.bodies(), [b'White'])

    async def test_direct_and_converted_selected_input(self):
        one, empty, note = self.attach(b'plain utf8', b'', 'строка')
        selected = (one, empty, one, note)
        reply = await self.call('echo --input 1; publish_result --input 1; publish_result --input 3; '
                                'publish_result --input 2; publish_result --input 4; '
                                'echo --input 1 | publish_result --name sample.txt',
                                'echo, publish_result', attachments=selected)
        self.assertEqual(self.bodies('no_forward'), [b'plain utf8'], self.text_of(reply))
        self.assertEqual(self.bodies(), [b'plain utf8', b'plain utf8', b'', 'строка', b'plain utf8'])
        first, second = self.items()[:2]
        self.assertEqual(first.body_token, one.body_token)
        self.assertEqual(second.body_token, one.body_token)
        self.assertEqual(len({one.id, first.id, second.id, self.items('no_forward')[0].id}), 4)
        self.assertFalse(any(k.area == AREA_GLOBAL for k in first.meta.keys()))
        self.assertEqual(self.script_output(reply, 'stdout'), [])

    async def test_text_selection_and_no_duplicate_output(self):
        data = b'\x00\xff\n' * 400000
        inputs = self.attach(data, '', 'я💡' * 280000)
        for i, original in enumerate((data, b'', ('я💡' * 280000).encode()), 1):
            with self.subTest(position=i):
                reply = await self.call(f'echo --input {i} > {self.work}/out; publish_result --file {self.work}/out',
                                        'echo, publish_result', f'{self.work} rw', attachments=inputs)
                self.assertEqual(self.bodies('no_forward'), [])
                self.assertEqual(self.read('out'), original)
                self.assertEqual([len(c) for c in self.bodies()], [len(original)], self.text_of(reply))
                self.assertEqual(self.bodies()[0], original)
        reply = await self.call('echo report.zip; echo -n "next"; echo --input 2 | wc -c; '
                                'publish_result --text "Done"', 'echo, wc, publish_result', attachments=inputs)
        self.assertEqual(self.bodies('no_forward'), ['report.zip\n', 'next'])
        self.assertEqual(self.bodies(), ['Done'])
        self.assertEqual(self.script_output(reply, 'stdout'), ['0\n'])

    async def test_incomplete_stream_and_failure_keep_completed_messages(self):
        self.put('a', b'\0')
        line = (f'cd {self.work} && publish_result --text before; cat a missing | wc -c | '
                'publish_result --name bad || publish_result --text fallback; publish_result --file missing')
        reply = await self.call(line, 'cd, cat, wc, publish_result', f'{self.work} r')
        self.assertEqual(self.bodies(), ['before', 'fallback'], self.text_of(reply))
        self.assertIn('Incomplete input from cat', self.text_of(reply))
        self.assertEqual(self.meta_of(reply, 'safe_shell.exit_code'), 1)
        self.assertEqual(self.items()[0].text, 'before')

    async def test_no_implicit_authority_from_positions_or_commands(self):
        self.put('private', b'private')
        for line, allowed in ((f'publish_result --file {self.work}/private', 'publish_result'),
                              ('echo --input 1', 'echo'), ('publish_result --input 0', 'publish_result'),
                              ('echo --input 2 | publish_result --name x', 'echo, publish_result'),
                              ('publish_result --name foo', 'publish_result'),
                              ('publish_result --text x', 'echo')):
            with self.subTest(line=line):
                reply = await self.call(line, allowed, paths='')
                self.assertEqual(self.bodies(), [], self.text_of(reply))
                self.assertNotEqual(self.meta_of(reply, 'safe_shell.exit_code'), 0)

    async def test_cold_input_and_empty_selection(self):
        item, = self.attach(b'\xff\0hello')
        with as_module('tester'):
            await item.request_cool_async()
        answer = await self.call('echo --input 1 | publish_result --name copy.dat',
                                 'echo,publish_result', attachments=(item,))
        self.assertEqual(self.bodies(), [b'\xff\0hello'], self.text_of(answer))
        answer = await self.call('echo --input 1', 'echo', attachments=())
        self.assertEqual(self.bodies('no_forward'), [])
        self.assertIn('attachments', self.text_of(answer))

    async def test_no_preview_from_substitution_or_pipeline(self):
        answer = await self.call('echo "$(echo nested)" | publish_result --name words.txt; '
                                 'echo -- --input 2; echo done 2> /dev/null', 'echo,publish_result')
        self.assertEqual(self.bodies(), [b'nested\n'], self.text_of(answer))
        self.assertEqual(self.bodies('no_forward'), ['--input 2\n', 'done\n'])

    async def test_input_redirection_distinguishes_eof_from_no_input(self):
        answer = await self.call('publish_result --name zero < /dev/null', 'publish_result')
        self.assertEqual(self.bodies(), [b''], self.text_of(answer))
        answer = await self.call('publish_result --name missing', 'publish_result')
        self.assertFalse(self.bodies())
        self.assertIn('No input stream', self.text_of(answer))

    async def test_limits_are_independent_and_large_text_is_not_truncated(self):
        from modules.safe_shell import output
        limits = self.module_state.SETTINGS.limits
        with patch.object(limits, 'max_console_chars', 2):
            answer = await self.call('echo -n яя; publish_result --text 💡a; publish_result --text яя; echo 冬',
                                     'echo,publish_result')
            self.assertEqual(self.bodies(), ['💡a', 'яя'.encode()], self.text_of(answer))
            self.assertEqual(self.bodies('no_forward'), ['яя', '冬\n'.encode()])
            self.assertEqual(self.items()[1].type_hint, 'text/plain')
        self.put('five', b'12345')
        with patch.object(output, 'MAX_ITEM', 4), patch.object(output, 'MAX_TOTAL', 6):
            answer = await self.call(f'cd {self.work}; publish_result --text four; publish_result --file five; '
                                     'publish_result --text abc', 'cd,publish_result', f'{self.work} r')
            self.assertEqual(self.bodies(), ['four'])
            self.assertIn('per-object', self.text_of(answer))
            self.assertIn('Run output limit', self.text_of(answer))
