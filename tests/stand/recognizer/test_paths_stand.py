# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Автозамена путей: история, штатные права и слоты, закрытие подготовки при восстановлении."""
from tests._support.chunk_records import recorded_chunk
import json

from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import ChunkId
from kernel.entities.message import Message
from tests.stand.recognizer._support import A, RecognizerStandCase, as_module, TESTER


class PathsTest(RecognizerStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.code('state').SETTINGS.attachments.allow_paths_instead_of_chunks = True
        self.agent_id = self.agent()
        self.got = []

        async def target(**arguments):
            self.got.append(arguments)
            return 'done'
        self.register_tool('show', target, arguments=(A('files', 'chunks'), A('password', optional=True, secret=True)))
        self.register_tool('read_binary_file')
        self.right(self.agent_id, 'show')
        self.right(self.agent_id, 'read_binary_file')

    def calls(self):
        return [m for m in self.feed(self.agent_id) if self.meta_of(m).get('type') != 'tool']

    def reads(self):
        return [m for m in self.calls() if self.meta_of(m).get('recognizer.tool') == 'read_binary_file']

    def deliver(self, slot, data=b'file'):
        with as_module(TESTER):
            chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(data, extension='bin')
            self.acts.kernel_replace_message_content_atomic(self.agent_id, slot.id, Message((chunk,)), 'keep_meta')
        return chunk

    def attach(self, stem):
        with as_module(TESTER):
            chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'image', extension='jpg',
                                                                           id_tail=stem)
            self.acts.kernel_add_message_atomic(self.agent_id, Message((chunk,), author=self.root))
        return chunk

    def structured(self, value):
        call = json.dumps({'name': 'show', 'arguments': {'files': value}}, ensure_ascii=False)
        self.say(self.agent_id, f'<tool_call>{call}</tool_call>')

    async def test_kernel_printed_chunks_roundtrip_with_exact_bytes(self):
        with as_module(TESTER):
            sources = [self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                data, extension='bin', id_tail='sample')
                for data in (b'first', b'second')]
            note = TextChunk('text content', id_tail='notes')
            message_id = self.acts.kernel_add_message_atomic(self.agent_id, Message((*sources, note), author=self.root))
            message = next(m for m in self.feed(self.agent_id) if m.id == message_id)
            first, second, note = message.chunks
            chosen = (second, note, first, second)
            printed = self.kernel.kernel_generate_tool_call_text_atomic('show', (('files', chosen),))
        self.say(self.agent_id, printed)
        self.assertTrue(await self.wait_for(lambda: bool(self.got)))
        received = self.got[0]['files']
        self.assertEqual(received, chosen)
        self.assertEqual([bytes(c.try_read_all()) for c in (received[0], received[2], received[3])],
                         [b'second', b'first', b'second'])
        self.assertEqual(received[1].text, 'text content')
        self.assertFalse(self.reads())

    async def test_only_exact_name_suggestions_and_repeated_unicode_references(self):
        name = "План 1.2,;%'"
        one, two = TextChunk('one', id_tail=name), TextChunk('two', id_tail=name)
        near = TextChunk('near', id_tail='Супер' + name)
        forbidden = TextChunk('hidden', id_tail=name)
        with as_module(TESTER):
            self.acts.kernel_add_message_atomic(self.agent_id, Message((one, near, two, one), author=self.root))
            self.acts.kernel_add_message_atomic(self.root, Message((forbidden,)))
        self.structured([one.visible_name.swapcase()])
        answer = self.text_of(self.calls()[-1])
        self.assertIn('__План%201.2%2C%3B%25%27.txt', one.attachment_reference)
        self.assertEqual(answer.count(one.attachment_reference), 1)
        self.assertEqual(answer.count(two.attachment_reference), 1)
        self.assertLess(answer.index(one.attachment_reference), answer.index(two.attachment_reference))
        self.assertNotIn(near.attachment_reference, answer)
        self.assertNotIn(forbidden.attachment_reference, answer)
        self.assertFalse(self.got)
        self.assertFalse(self.reads())
        self.structured([one.attachment_reference, two.attachment_reference, one.attachment_reference])
        self.assertTrue(await self.wait_for(lambda: bool(self.got)))
        self.assertEqual(self.got[0]['files'], (one, two, one))

    async def test_full_ids_and_marker_preserve_order_and_bytes(self):
        image = self.attach('image')
        other = self.attach('other')
        first = f'{image.id.value}.jpg'
        second = f'{other.id.value}.jpg'
        self.structured([first.swapcase(), f'attachment id={second}', 'some literal', first])
        self.assertTrue(await self.wait_for(lambda: bool(self.got)))
        parts = self.got[0]['files']
        self.assertEqual(parts[:2], (image, other))
        self.assertEqual(parts[2].text, 'some literal')
        self.assertIs(parts[3], image)
        self.assertFalse(self.reads())

    async def test_full_ids_delimited_and_resumed_after_auto_read(self):
        image, other = self.attach('image'), self.attach('second')
        first, second = f'{image.id.value}.jpg', f'{other.id.value}.jpg'
        self.structured(f'{first}; attachment id={second}')
        self.assertTrue(await self.wait_for(lambda: len(self.got) == 1))
        self.assertEqual(self.got[0]['files'], (image, other))
        self.structured([f'attachment id={first.swapcase()}', './data.bin'])
        binary = self.deliver(self.reads()[0])
        self.assertTrue(await self.wait_for(lambda: len(self.got) == 2))
        self.assertEqual(self.got[1]['files'], (image, binary))

    def test_missing_id_is_terminal_in_both_modes(self):
        missing = f'{ChunkId.generate().value}.pdf'
        for auto in (True, False):
            self.code('state').SETTINGS.attachments.allow_paths_instead_of_chunks = auto
            for value in (missing, f'attachment id={missing}', ['./data.bin', missing]):
                self.structured(value)
                message = self.text_of(self.calls()[-1])
                self.assertIn('show', message)
                self.assertIn('files[2]' if isinstance(value, list) else 'files', message)
                self.assertIn('full attachment ID', message)
                self.assertFalse(self.reads())
                self.assertFalse(self.got)

    def test_distinct_canonical_ids_with_the_same_spelling_refuse(self):
        head = ChunkId.generate().value
        with as_module(TESTER):
            chunks = tuple(recorded_chunk(self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                data, extension='bin'), ChunkId(head + '__' + suffix))
                for suffix, data in (('QUFB', b'one'), ('QUFb', b'two')))
            self.acts.kernel_add_message_atomic(self.agent_id, Message(chunks, author=self.root))
        self.structured(['a literal', f'{chunks[0].id.value}.bin'])
        message = self.text_of(self.calls()[-1])
        self.assertIn('multiple attachments', message)
        self.assertIn('files[2]', message)
        first = self.attach('first').attachment_reference
        self.structured(f'{first}; {chunks[0].id.value}.bin, {first}')
        self.assertIn('multiple attachments', self.text_of(self.calls()[-1]))
        self.assertFalse(self.reads())
        self.assertFalse(self.got)

    async def test_full_id_has_priority_over_another_visible_name(self):
        with as_module(TESTER):
            first = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'first', extension='jpg')
            self.acts.kernel_add_message_atomic(self.agent_id, Message((first,), author=self.root))
        self.attach(first.id.value)
        self.structured(first.id.value + '.jpg')
        self.assertTrue(await self.wait_for(lambda: bool(self.got)))
        self.assertEqual(self.got[0]['files'], (first,))

    async def test_full_ids_in_yaml_keep_the_extension(self):
        for extension in ('7z', '__missing_extension__', 'мой тип-1'):
            with as_module(TESTER):
                chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'bytes', extension=extension)
                self.acts.kernel_add_message_atomic(self.agent_id, Message((chunk,), author=self.root))
            self.say(self.agent_id, f'tool: show\nfiles: ATTACHMENT ID={chunk.id.value}.{extension.upper()}')
            self.assertTrue(await self.wait_for(lambda: self.got and self.got[-1]['files'] == (chunk,)))
            self.assertFalse(self.reads())

    def test_secret_missing_reference_redacts_the_source(self):
        self.register_tool('private_input', arguments=(A('data', 'chunks', secret=True),))
        self.right(self.agent_id, 'private_input')
        missing = f'{ChunkId.generate().value}.secret'
        self.say(self.agent_id, f'tool: private_input\ndata: attachment id={missing}')
        self.assertIn('full attachment ID', self.text_of(self.calls()[-1]))
        self.assertNotIn(missing, repr(self.calls()))
        self.assertFalse(self.reads())

    def test_short_binary_name_is_refused_in_both_modes(self):
        chunk = self.attach('chunk_report')
        for mode in (False, True):
            self.code('state').SETTINGS.attachments.allow_paths_instead_of_chunks = mode
            self.structured(chunk.visible_name)
            self.assertIn('full attachment ID', self.text_of(self.calls()[-1]))
        self.assertFalse(self.got)
        self.assertFalse(self.reads())

    async def test_text_chunk_legacy_name_and_binary_marker(self):
        text = TextChunk('original')
        with as_module(TESTER):
            self.acts.kernel_add_message_atomic(self.agent_id, Message((text,), author=self.root))
        self.structured(text.visible_name)
        self.assertTrue(await self.wait_for(lambda: bool(self.got)))
        self.assertEqual(self.got[0]['files'], (text,))
        self.structured('attachment id=' + text.visible_name)
        self.assertTrue(await self.wait_for(lambda: len(self.got) == 2))
        self.assertEqual(self.got[1]['files'], (text,))
        self.assertFalse(self.reads())

    async def test_explicit_text_boundaries_and_mixed_read(self):
        image = self.attach('image')
        literal = '# Plan\n\n  Paragraph, with "quotes" and \\slashes.\n'
        self.structured([literal, image.attachment_reference, './data.bin', literal])
        self.assertEqual(len(self.reads()), 1)
        self.attach('image')  # одноимённое вложение появилось за время чтения
        binary = self.deliver(self.reads()[0])
        self.assertTrue(await self.wait_for(lambda: bool(self.got)))
        first, second, third, fourth = self.got[0]['files']
        self.assertIs(second, image)
        self.assertIs(third, binary)
        self.assertEqual((first.text, fourth.text), (literal, literal))

    async def test_escaped_unicode_in_literal_chunk(self):
        self.say(self.agent_id, r'<tool_call>{"name":"show","arguments":{"files":["Launch \ud83d\ude80."]}}</tool_call>')
        self.assertTrue(await self.wait_for(lambda: bool(self.got)))
        self.assertEqual(self.got[0]['files'][0].text, 'Launch 🚀.')

    async def test_free_prose_keeps_terminal_newline(self):
        prose = 'See docs/plan.md for details.\nKeep this line too.\n'
        self.structured(prose)
        self.assertTrue(await self.wait_for(lambda: bool(self.got)))
        self.assertEqual([c.text for c in self.got[0]['files']], [prose])
        self.assertFalse(self.reads())

    def test_ambiguous_values_refuse_before_any_read(self):
        eight = '\n'.join(['./a.bin'] * 8)
        for value in ([''], ['   '], ['./a.bin', ''], 'report.md', ['report.md'],
                      'README', 'Готово', 'План на завтра', 'Heading here.\n# Notes',
                      'One sentence.\nTwo  spaces.', 'One sentence.\n\t\nNext sentence.',
                      'One sentence.\nNext sentence.\n\n', eight + '\n./b.bin',
                      './a.bin\nSome explanatory text.'):
            with self.subTest(value=value):
                self.structured(value)
                self.assertIn('ambiguous', self.text_of(self.calls()[-1]))
                self.assertFalse(self.reads())
                self.assertFalse(self.got)

    async def test_list_spellings_keep_one_multiline_chunk(self):
        literal = 'First line.\n\n  Last line.\n'
        for form in ('[' + json.dumps(literal) + ']', '(' + json.dumps(literal) + ',)',
                     '{' + json.dumps(literal) + ',}', '\n  - |2+\n    First line.\n\n      Last line.\n'):
            with self.subTest(form=form):
                self.got.clear()
                self.say(self.agent_id, 'tool: show\nfiles: ' + form)
                self.assertTrue(await self.wait_for(lambda: bool(self.got)))
                self.assertEqual([chunk.text for chunk in self.got[0]['files']], [literal])
        self.assertFalse(self.reads())

    def test_unconstrained_chunks_fail_before_classifying_or_reading(self):
        agent = self.agent()
        self.right(agent, 'show', extra='arguments: {}')
        self.right(agent, 'read_binary_file')
        for value in ('["./a.bin"]', '|-\n  # Heading\n\n  Draft.'):
            self.say(agent, 'tool: show\nfiles: ' + value)
            answer = self.feed(agent)[-1]
            self.assertIn('no right sets a constraint', self.text_of(answer))
            self.assertFalse(any(self.meta_of(m).get('recognizer.path_read') for m in self.feed(agent)))

    async def test_nine_visible_names_include_the_original_multiline_text_chunk(self):
        chunks = [self.attach('photo-' + str(i)) for i in range(8)]
        with as_module(TESTER):
            chunk = TextChunk('# Heading\n\n  Notes.\n')
            self.acts.kernel_add_message_atomic(self.agent_id, Message((chunk,), author=self.root))
        chunks.append(chunk)
        self.structured('\n'.join(c.attachment_reference if hasattr(c, 'attachment_reference') else c.visible_name
                                    for c in chunks))
        self.assertTrue(await self.wait_for(lambda: bool(self.got)))
        self.assertEqual(self.got[0]['files'], tuple(chunks))
        self.assertFalse(self.reads())

    def test_eight_free_paths_are_accepted(self):
        self.structured('\n'.join('./file-' + str(i) for i in range(8)))
        self.assertEqual(len(self.reads()), 8)

    def test_tool_caller_requires_own_effective_read_right(self):
        self.register_tool('parent', arguments=())
        caller = self.child(self.agent_id, 'parent')
        self.right(caller, 'show')
        self.say(caller, 'tool: show\nfiles: ./sample')
        self.assertIn('cannot call read_binary_file', self.text_of(self.feed(caller)[-1]))
        self.assertFalse(any(self.meta_of(m).get('recognizer.path_read') for m in self.feed(caller)))
        self.right(caller, 'read_binary_file')
        self.say(caller, 'tool: show\nfiles: ./sample')
        self.assertEqual(sum(bool(self.meta_of(m).get('recognizer.path_read')) for m in self.feed(caller)), 1)

    def test_wrapper_argument_without_constraint_prevents_child_read(self):
        self.register_tool('wrap', arguments=(A('label'),), wraps_next_call=True)
        self.right(self.agent_id, 'wrap', extra='arguments: {}')
        self.say(self.agent_id, 'tool: wrap\nlabel: outer\n---\ntool: show\nfiles: ./sample')
        self.assertIn('no right sets a constraint', self.text_of(self.calls()[-1]))
        self.assertFalse(self.reads())

    async def test_secret_literal_stays_out_of_pending_plan(self):
        async def receive(files, private):
            self.got.append(private[0].text)
            return 'received'

        self.register_tool('receive', receive, arguments=(A('files', 'chunks'), A('private', 'chunks', secret=True)))
        self.right(self.agent_id, 'receive')
        self.say(self.agent_id, 'tool: receive\nfiles: ./sample\nprivate: ["private line\\nmore private text"]')
        pending = next(m for m in self.calls() if self.meta_of(m).get('recognizer.path_pending'))
        self.assertNotIn('private line', repr(self.meta_of(pending)))
        self.assertNotIn('private line', self.text_of(pending))
        self.deliver(self.reads()[0])
        self.assertTrue(await self.wait_for(lambda: bool(self.got)))
        self.assertEqual(self.got, ['private line\nmore private text'])

    def test_secret_path_is_not_published_by_a_public_read(self):
        self.register_tool('private_input', arguments=(A('data', 'chunks', secret=True),))
        self.right(self.agent_id, 'private_input')
        self.say(self.agent_id, 'tool: private_input\ndata: ./sensitive-filename')
        self.assertTrue(self.meta_of(self.calls()[-1]).get('recognizer.refused'))
        self.assertNotIn('sensitive-filename', repr(self.calls()))
        self.assertFalse(self.reads())

    async def check_delivery(self, value, expected):
        self.got.clear()
        self.say(self.agent_id, f'tool: show\nfiles: {value}')
        self.assertFalse(self.meta_of(self.calls()[-1]).get('recognizer.refused'), self.text_of(self.calls()[-1]))
        self.assertFalse(self.reads())
        self.assertTrue(await self.wait_for(lambda: bool(self.got)))
        received = self.got[0]['files']
        self.assertEqual(len(received), len(expected))
        for actual, original in zip(received, expected):
            self.assertIs(actual, original)

    async def test_punctuated_lists_use_existing_chunks_in_both_modes(self):
        left = self.attach('image, version; 2')
        right = TextChunk('original text', id_tail='note', extension='txt,md;plain')
        with as_module(TESTER):
            self.acts.kernel_add_message_atomic(self.agent_id, Message((right,), author=self.root))
        a, b = left.attachment_reference, right.attachment_reference
        old = f'attachment id={right.id.value}.{right.extension}'
        pair = (left, right)
        repeat = (*pair, left)
        for enabled in (False, True):
            self.code('state').SETTINGS.attachments.allow_paths_instead_of_chunks = enabled
            for value, expected in (
                    (a, (left,)), (f'{a}; {b}', pair), (f'{a},{b}', pair), (f'"{a}; {b}"', pair),
                    (f'{a}, {b}; {a}', repeat), (f'{a};{b},{a}', repeat),
                    (f'[{a}, {b}]', pair), (f'[{a}; {b}]', pair), (f'[{a},{b};{a}]', repeat),
                    (f'"{a}", "{b}"', pair), (f'["{a}"; "{b}"]', pair), (f'["{a}", "{b}"]', pair),
                    (f'|-\n  {a}\n  {b}', pair), (f'|-\n  {a},\n  {b}; {a}', repeat),
                    (f'\n  - {a}\n  - {b}', pair), (old, (right,)), (f'{a}, {old}; {a}', repeat)):
                with self.subTest(enabled=enabled, value=value):
                    await self.check_delivery(value, expected)
        self.assert_no_warnings(self.kernel)

    async def test_implicit_list_limits_do_not_apply_to_explicit_items(self):
        chunks = tuple(self.attach(str(i)) for i in range(17))
        refs = [c.attachment_reference for c in chunks]
        for auto in (False, True):
            self.code('state').SETTINGS.attachments.allow_paths_instead_of_chunks = auto
            for count in (10, 11, 16):
                await self.check_delivery(','.join(refs[:count]), chunks[:count])
            await self.check_delivery('[' + ';'.join([refs[0]] * 16) + ']', (chunks[0],) * 16)
            for value in (','.join(refs), '[' + ','.join(refs) + ']'):
                self.got.clear()
                self.say(self.agent_id, f'tool: show\nfiles: {value}')
                self.assertIn('JSON', self.text_of(self.calls()[-1]))
                self.assertTrue(self.meta_of(self.calls()[-1]).get('recognizer.refused'))
                self.assertFalse(self.got)
            await self.check_delivery(json.dumps(refs), chunks)
            await self.check_delivery('|-\n  ' + '\n  '.join(refs), chunks)
        self.assert_no_warnings(self.kernel)

    async def test_additional_search_budget_is_shared_by_lines_and_counts_cache_misses(self):
        chunks = tuple(TextChunk(str(i)) for i in range(65))
        with as_module(TESTER):
            self.acts.kernel_add_message_atomic(self.agent_id, Message(chunks, author=self.root))

        def lines(items):
            groups = [';'.join(c.attachment_reference for c in items[i:i + 16]) for i in range(0, len(items), 16)]
            return '|-\n  ' + '\n  '.join(groups)

        repeated = chunks[:64] + chunks[:2]
        await self.check_delivery(lines(repeated), repeated)
        self.got.clear()
        self.say(self.agent_id, 'tool: show\nfiles: ' + lines(chunks + chunks[:1]))
        self.assertTrue(self.meta_of(self.calls()[-1]).get('recognizer.refused'))
        self.assertIn('JSON', self.text_of(self.calls()[-1]))
        self.assertFalse(self.got)
        self.assertFalse(self.reads())
        self.assert_no_warnings(self.kernel)

    def test_bad_reference_list_never_becomes_a_path_or_a_literal(self):
        a = self.attach('item').attachment_reference
        for auto in (False, True):
            self.code('state').SETTINGS.attachments.allow_paths_instead_of_chunks = auto
            for value in ('[attach_missing.jpg,./image.jpg]', f'[{a},./image.jpg]', f'[./file.pdf;{a}]',
                          f'./file.pdf,{a}', f'{a},, {a}', f'{a}; ;{a}', f'{a}, {a};', f'["{a}"; "{a}]',
                          '|-\n  [./file.pdf\n  ./other.bin]', f'[{a},./unclosed.bin',
                          f'[{a},./file.bin]extra', './file.bin,' + 'other,' * 20 + a,
                          f'{a},attach_missing.jpg;{a}', f'{a}; write this sentence.', f'["{a}; {a}"]',
                          f'|-\n  ./other.bin\n  {a}; attach_missing.jpg, {a}'):
                with self.subTest(auto=auto, value=value):
                    self.say(self.agent_id, f'tool: show\nfiles: {value}')
                    self.assertFalse(self.reads())
                    answer = self.calls()[-1]
                    self.assertTrue(self.meta_of(answer).get('recognizer.refused'))
                    self.assertIn('JSON', self.text_of(answer))
                    self.assertFalse(self.got)
        self.assert_no_warnings(self.kernel)

    async def test_punctuation_in_prose_and_in_an_explicit_item(self):
        prose = 'First, do this; then do that.'
        for value in (prose, [prose], ['First, second; third']):
            self.got.clear()
            self.structured(value)
            self.assertTrue(await self.wait_for(lambda: bool(self.got)))
            chunk, = self.got[0]['files']
            self.assertEqual(chunk.text, value[0] if isinstance(value, list) else value)
        self.assertFalse(self.reads())
        self.assert_no_warnings(self.kernel)

    def test_secret_reference_list_is_not_echoed_in_the_error(self):
        self.register_tool('private_input', arguments=(A('data', 'chunks', secret=True),))
        self.right(self.agent_id, 'private_input')
        self.say(self.agent_id, 'tool: private_input\ndata: [attach_private.txt;./secret.dat]')
        self.assertIn('JSON', self.text_of(self.calls()[-1]))
        self.assertNotIn('private.txt', repr(self.calls()))
        self.assertNotIn('secret.dat', repr(self.calls()))
        self.assertFalse(self.reads())
        self.assert_no_warnings(self.kernel)

    async def test_full_reference_preserves_punctuation_in_the_original_filename(self):
        self.attach('photo-a')
        self.attach('photo-b')
        whole = self.attach('photo-a.jpg, photo-b')
        other = self.attach('photo-c')
        self.say(self.agent_id, f'tool: show\nfiles: {whole.attachment_reference}')
        self.assertTrue(await self.wait_for(lambda: len(self.got) == 1))
        self.assertEqual(self.got[0]['files'], (whole,))
        self.say(self.agent_id, f'tool: show\nfiles: ["{whole.attachment_reference}", "{other.attachment_reference}"]')
        self.assertTrue(await self.wait_for(lambda: len(self.got) == 2))
        self.assertEqual(self.got[1]['files'], (whole, other))
        self.assertEqual(self.reads(), [])

    def test_ambiguous_names_require_explicit_boundaries(self):
        for stem in ('a', 'b', 'c', 'a.jpg, b'):
            self.attach(stem)
        self.say(self.agent_id, 'tool: show\nfiles: a.jpg, b.jpg, c.jpg')
        self.assertIn('full attachment ID', self.text_of(self.calls()[-1]))
        self.assertEqual(self.reads(), [])
        self.assertFalse(self.got)

    async def test_visible_list_and_punctuated_file_path_use_ordinary_autoread(self):
        left, right = self.attach('left'), self.attach('right')
        a, b = left.attachment_reference, right.attachment_reference
        self.say(self.agent_id, f'tool: show\nfiles: |-\n  {a}; {b}, {a}\n  /a, b; final.bin')
        slots = self.reads()
        self.assertEqual(len(slots), 1)
        read_call = next(message for message in self.calls() if self.meta_of(message).get('recognizer.path_read'))
        self.assertIn('/a, b; final.bin', self.text_of(read_call))
        self.attach('left')
        read = self.deliver(slots[0])
        self.assertTrue(await self.wait_for(lambda: bool(self.got)))
        self.assertEqual(self.got[0]['files'], (left, right, left, read))
        self.assertEqual(len(self.reads()), 1)

    def test_removed_attachment_cannot_be_substituted_after_reading(self):
        first = self.attach('item')
        original = self.calls()[-1]
        second = self.attach('second')
        a, b = first.attachment_reference, second.attachment_reference
        self.structured(f'{a}; {b}, {a}\n./file.bin')
        slot, = self.reads()
        with as_module(TESTER):
            self.acts.kernel_remove_message_atomic(self.agent_id, original.id)
        self.attach('item')
        self.deliver(slot)
        answer, = [m for m in self.calls() if self.meta_of(m).get('recognizer.tool') == 'show']
        self.assertTrue(self.meta_of(answer).get('recognizer.refused'))
        self.assertIn('files[1]', self.text_of(answer))
        self.assertEqual(len(self.reads()), 1)
        self.assertFalse(self.got)
        self.assert_no_warnings(self.kernel)

    async def test_two_reads_then_target_with_ordinary_slot_and_secret(self):
        self.say(self.agent_id, 'tool: show\nfiles: ["/a.bin", "/b.bin"]\npassword: very-private')
        reads = self.reads()
        self.assertEqual(len(reads), 2)
        self.assertFalse(self.got)
        self.assertNotIn('very-private', repr(self.feed(self.agent_id)))
        first = self.deliver(reads[0])
        self.assertFalse(self.got)
        second = self.deliver(reads[1])
        self.assertTrue(await self.wait_for(lambda: bool(self.got)))
        self.assertEqual(self.got[0]['files'], (first, second))
        self.assertEqual(self.got[0]['password'], 'very-private')
        self.assertEqual(len([m for m in self.calls() if self.meta_of(m).get('recognizer.tool') == 'show']), 1)
        self.assertNotIn('ATTACHMENT PENDING', '\n'.join(self.text_of(m) for m in self.calls()))
        self.assert_no_warnings(self.kernel)

    def test_no_read_right_aborts_target(self):
        other = self.agent()
        self.right(other, 'show')
        self.say(other, 'tool: show\nfiles: /a.bin')
        answers = [m for m in self.feed(other) if self.meta_of(m).get('answer')]
        self.assertEqual(len(answers), 1)
        self.assertTrue(all(self.meta_of(m).get('recognizer.refused') for m in answers))
        self.assertEqual(self.meta_of(answers[0])['recognizer.tool'], 'show')
        self.assertFalse(any(self.meta_of(m).get('recognizer.path_read') for m in self.feed(other)))

    def test_failed_read_removes_target_and_late_success_cannot_launch_it(self):
        from kernel.entities.chunks import TextChunk
        self.say(self.agent_id, 'tool: show\nfiles: ["/a.bin", "/b.bin"]\npassword: private-value')
        reads = self.reads()
        target = next(m for m in self.calls() if self.meta_of(m).get('recognizer.path_pending'))
        self.assertIn('not the argument you supplied', self.text_of(target))
        with as_module(TESTER):
            self.acts.kernel_replace_message_content_atomic(self.agent_id, reads[0].id,
                                                            Message((TextChunk('file missing'),)), 'keep_meta')
        self.assertNotIn(target.id, [m.id for m in self.calls()])
        self.assertEqual(self.code('state').PATH_SECRETS.snapshot(), ())
        self.deliver(reads[1])
        self.assertFalse(self.got)
        self.assertEqual(len(self.reads()), 2)
        self.assertFalse(any(self.meta_of(m).get('recognizer.tool') == 'show' for m in self.calls()))
        self.assert_no_warnings(self.kernel)

    def test_copied_attachment_placeholders_are_refused_without_reading(self):
        attachment = self.code('launch.attachments')
        for enabled in (True, False):
            self.code('state').SETTINGS.attachments.allow_paths_instead_of_chunks = enabled
            for stub in ('<pending attachment 1>', attachment.pending_placeholder(2)):
                self.say(self.agent_id, f'tool: show\nfiles: ["/real.bin", "{stub}"]')
                answer = self.calls()[-1]
                self.assertTrue(self.meta_of(answer).get('recognizer.refused'))
                self.assertIn('contains a system placeholder', self.text_of(answer))
        self.assertEqual(self.reads(), [])
        self.assertFalse(self.got)
        self.assert_no_warnings(self.kernel)

    def test_virtual_path_obeys_explicit_compatibility_setting(self):
        path = f'/mnt/attachments_in_feed_as_files/{self.agent_id.value}/missing.bin'
        self.code('state').SETTINGS.attachments.allow_paths_instead_of_chunks = False
        self.say(self.agent_id, f'tool: show\nfiles: {path}')
        self.assertFalse(self.reads())
        self.assertIn('attachment', self.text_of(self.calls()[-1]))
        self.code('state').SETTINGS.attachments.allow_paths_instead_of_chunks = True
        self.say(self.agent_id, f'tool: show\nfiles: {path}')
        self.assertEqual(len(self.reads()), 1)

    def test_snapshot_closes_pending_even_when_identifiers_survive(self):
        self.say(self.agent_id, 'tool: show\nfiles: /a.bin')
        slot = self.reads()[0]
        paths = self.code('launch.paths')
        with as_module('recognizer'):
            paths.abort_all(self.code('state').CTX, 'paths.restored')
        self.deliver(slot)
        self.assertFalse(self.got)
        self.assertFalse(any(self.meta_of(m).get('recognizer.path_pending') for m in self.calls()))
        self.assertTrue(any(self.meta_of(m).get('recognizer.refused') for m in self.calls()))

    async def test_adjacent_calls_keep_their_secrets_without_exposing_them_on_insert(self):
        from kernel.activities import MESSAGE_ADDED_EVENTS, MESSAGE_CHANGED_EVENTS, added_messages, feed_changes
        from kernel.events import FORM_SYNC
        observed, got = [], []

        async def login(**arguments):
            got.append(arguments['password'])
            return 'ok'
        self.register_tool('login', login, arguments=(A('password', secret=True),))
        self.right(self.agent_id, 'login')

        def inspect(payload):
            changes = feed_changes(payload) if payload.event in MESSAGE_CHANGED_EVENTS else ()
            for caller, message in tuple(added_messages(payload)) if payload.event in MESSAGE_ADDED_EVENTS else ():
                if caller == self.agent_id:
                    observed.append(''.join(c.text for c in message.chunks_non_atomic() if hasattr(c, 'text')))
            for caller, change in changes:
                if caller == self.agent_id and change.message is not None:
                    observed.append(''.join(c.text for c in change.message.chunks_non_atomic() if hasattr(c, 'text')))
        with as_module(TESTER):
            for event in set(MESSAGE_ADDED_EVENTS + MESSAGE_CHANGED_EVENTS):
                self.kernel.events.kernel_subscribe_atomic(event, inspect, FORM_SYNC, priority=-1)
        self.say(self.agent_id, 'tool: login\npassword: before-secret\n\ntool: show\nfiles: /a.bin\n\n'
                               'tool: login\npassword: after-secret')
        self.assertEqual(len(self.reads()), 1)
        self.assertNotIn('before-secret', '\n'.join(observed))
        self.assertNotIn('after-secret', '\n'.join(observed))
        self.assertTrue(await self.wait_for(lambda: len(got) == 2))
        self.assertCountEqual(got, ['before-secret', 'after-secret'])

    async def test_real_snapshot_restore_aborts_pending_call(self):
        from tests.contract.kernel.snapshots._support import _SnapshotsMixin
        from kernel.snapshots import LoadParams
        snapshots = _SnapshotsMixin()
        self.say(self.agent_id, 'tool: show\nfiles: /a.bin\npassword: vanished-secret')
        frame = snapshots.snapshot_i(self.kernel)
        self.assertNotIn('vanished-secret', repr(frame.records))
        await snapshots.load_world(self.kernel, frame, params=LoadParams())
        self.assertFalse(self.got)
        self.assertFalse(any(self.meta_of(m).get('recognizer.path_pending') for m in self.calls()))
        self.assertTrue(any('snapshot restoration' in self.text_of(m) for m in self.calls()))
        self.assertEqual(self.code('state').PATH_SECRETS.snapshot(), ())

    async def test_unload_closes_pending(self):
        self.say(self.agent_id, 'tool: show\nfiles: /a.bin')
        await self.kernel.modules.unload_all_async()
        self.assertFalse(self.got)
        self.assertTrue(any('unloaded' in self.text_of(m) for m in self.calls()))

    async def test_restore_guard_uses_present_secret_not_optional_schema(self):
        from kernel.snapshots.model import ToolRestoringPayload
        from kernel.tools.texts import SECRET_PLACEHOLDER
        handler = self.code('handlers.restore')
        with as_module('recognizer'):
            absent = handler.on_tool_restoring(ToolRestoringPayload(activity_id=self.agent_id, tool_name='show',
                                                                    arguments=()))
            present = handler.on_tool_restoring(ToolRestoringPayload(activity_id=self.agent_id, tool_name='show',
                arguments=(('password', SECRET_PLACEHOLDER['en']),)))
        self.assertIsNone(absent)
        replacements = dict(present.substitutions)
        self.assertTrue(await replacements['launch_check']())
        self.assertIn('intentionally not saved', await replacements['body']())

    def test_deleted_read_slot_closes_preparation(self):
        self.say(self.agent_id, 'tool: show\nfiles: /a.bin')
        with as_module(TESTER):
            self.acts.kernel_remove_message_atomic(self.agent_id, self.reads()[0].id)
        self.assertFalse(any(self.meta_of(m).get('recognizer.path_pending') for m in self.calls()))
        self.assertTrue(any(self.meta_of(m).get('recognizer.refused') for m in self.calls()))

    async def test_mixed_existing_attachment_and_path_keep_order(self):
        with as_module(TESTER):
            existing = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'existing', extension='bin')
            self.acts.kernel_add_message_atomic(self.agent_id, Message((existing,), author=self.root))
        self.say(self.agent_id, f'tool: show\nfiles: ["{existing.visible_name}", "/a.bin"]')
        self.assertEqual(len(self.reads()), 1)
        read = self.deliver(self.reads()[0])
        self.assertTrue(await self.wait_for(lambda: bool(self.got)))
        self.assertEqual(self.got[0]['files'], (existing, read))

    async def test_two_independent_calls_are_both_rewritten(self):
        self.say(self.agent_id, 'tool: show\nfiles: /a.bin\n\ntool: show\nfiles: /b.bin')
        self.assertEqual(len(self.reads()), 2)
        for slot in self.reads():
            self.deliver(slot)
        self.assertTrue(await self.wait_for(lambda: len(self.got) == 2))
        self.assert_no_warnings(self.kernel)

    def test_disabled_option_keeps_path_refusal(self):
        self.code('state').SETTINGS.attachments.allow_paths_instead_of_chunks = False
        self.say(self.agent_id, 'tool: show\nfiles: /a.bin')
        self.assertEqual(self.reads(), [])
        self.assertTrue(any(self.meta_of(m).get('recognizer.refused') for m in self.calls()))

    async def test_wrapped_target_keeps_payload(self):
        wrapped = []

        async def wrap(tool):
            wrapped.append(tool)
            return 'ok'
        self.register_tool('wrap', wrap, arguments=(), wraps_next_call=True)
        self.right(self.agent_id, 'wrap')
        self.say(self.agent_id, 'tool: wrap\n\ntool: show\nfiles: /a.bin')
        self.assertEqual(len(self.reads()), 1)
        chunk = self.deliver(self.reads()[0])
        self.assertTrue(await self.wait_for(lambda: bool(wrapped)))
        self.assertEqual(wrapped[0].tool_name, 'show')
        self.assertEqual(dict(wrapped[0].arguments)['files'], (chunk,))
        self.assert_no_warnings(self.kernel)

    async def test_calls_inside_one_marker_are_not_lost(self):
        self.say(self.agent_id, '<tool_call>[{"name": "show", "arguments": {"files": "/a.bin"}}, '
                               '{"name": "show", "arguments": {"files": "/b.bin"}}]</tool_call>')
        self.assertEqual(len(self.reads()), 2)
        for slot in self.reads():
            self.deliver(slot)
        self.assertTrue(await self.wait_for(lambda: len(self.got) == 2))
        self.assert_no_warnings(self.kernel)

    async def test_restore_guard_also_checks_wrapped_secret(self):
        from kernel.entities.activity import ToolLaunchParams
        from kernel.snapshots.model import ToolRestoringPayload
        from kernel.tools.texts import SECRET_PLACEHOLDER
        self.register_tool('wrap', arguments=(), wraps_next_call=True)
        payload = ToolLaunchParams('show', (('password', SECRET_PLACEHOLDER['en']),))
        with as_module('recognizer'):
            result = self.code('handlers.restore').on_tool_restoring(ToolRestoringPayload(
                activity_id=self.agent_id, tool_name='wrap', arguments=(('tool', payload),)))
        self.assertIn('intentionally not saved', await dict(result.substitutions)['body']())

    def test_structured_values_are_not_converted_to_file_paths(self):
        values = ('{"role":"worker","value":["archive.rar"]}',
                  '["/valid.bin", {"value":"archive.rar"}]',
                  '[["archive.rar"]]', '42', 'true', 'null')
        for enabled in (True, False):
            self.code('state').SETTINGS.attachments.allow_paths_instead_of_chunks = enabled
            for value in values:
                with self.subTest(enabled=enabled, value=value):
                    self.say(self.agent_id, '<tool_call>{"name":"show","arguments":{"files":' +
                             value + '}}</tool_call>')
                    answer = self.calls()[-1]
                    self.assertTrue(self.meta_of(answer).get('recognizer.refused'))
                    self.assertIn('flat list of strings', self.text_of(answer))
                    self.assertEqual(self.reads(), [])
        self.assertFalse(self.got)
        self.assert_no_warnings(self.kernel)

    def test_yaml_and_native_object_text_are_refused_without_rewriting(self):
        calls = ['tool: show\nfiles:\n  role: worker\n  value: ["archive.rar"]',
                 'tool: show\nfiles:\n  - /valid.bin\n  - role: worker\n    value: archive.rar',
                 'tool: show\nfiles:\n  - ["archive.rar"]',
                 'tool: show\nfiles:\n  - - archive.rar']
        with as_module(TESTER):
            calls.append(self.kernel.kernel_generate_tool_call_text_atomic(
                'show', (('files', '{"role":"worker","value":["archive.rar"]}'),)))
            calls.append(self.kernel.kernel_generate_tool_call_text_atomic('show', (('files', '[42]'),)))
            calls.append(self.kernel.kernel_generate_tool_call_text_atomic('show', (('files', '{}'),)))
            calls.append(self.kernel.kernel_generate_tool_call_text_atomic('show', (('files', '[[42]]'),)))
        for text in calls:
            original = self.say(self.agent_id, text)
            source = next(m for m in self.calls() if m.id == original)
            self.assertEqual(self.text_of(source), text)
            self.assertIn('flat list of strings', self.text_of(self.calls()[-1]))
            self.assertEqual(self.reads(), [])
        self.assert_no_warnings(self.kernel)

    def test_bracketed_filename_is_not_mistaken_for_a_list(self):
        self.say(self.agent_id, 'tool: show\nfiles: [draft].pdf')
        self.assertEqual(self.reads(), [])
        self.assertIn('ambiguous', self.text_of(self.calls()[-1]))
        self.assert_no_warnings(self.kernel)

    async def test_multiline_paths_are_still_supported(self):
        self.say(self.agent_id, 'tool: show\nfiles: |-\n  /one.bin\n  /two.bin')
        self.assertEqual(len(self.reads()), 2)
        chunks = tuple(self.deliver(slot) for slot in self.reads())
        self.assertTrue(await self.wait_for(lambda: bool(self.got)))
        self.assertEqual(self.got[0]['files'], chunks)
        self.assert_no_warnings(self.kernel)

    async def test_yaml_list_of_quoted_paths_is_supported(self):
        self.say(self.agent_id, 'tool: show\nfiles:\n  - "/one.bin"\n  - "/two.bin"')
        self.assertEqual(len(self.reads()), 2)
        self.assertTrue(any('path: /one.bin' in self.text_of(m) for m in self.calls()))
        chunks = tuple(self.deliver(slot) for slot in self.reads())
        self.assertTrue(await self.wait_for(lambda: bool(self.got)))
        self.assertEqual(self.got[0]['files'], chunks)
        self.assert_no_warnings(self.kernel)

    async def test_structures_remain_valid_for_text_arguments(self):
        got = []

        async def target(**arguments):
            got.append(arguments)
            return 'done'
        self.register_tool('text_target', target, arguments=(A('data'),))
        self.right(self.agent_id, 'text_target')
        self.say(self.agent_id, 'tool: text_target\ndata:\n  role: worker\n  value: ["archive.rar"]')
        self.assertTrue(await self.wait_for(lambda: bool(got)))
        self.assertEqual(got[0]['data'], '{"role": "worker", "value": ["archive.rar"]}')
        self.assertEqual(self.reads(), [])
        self.assert_no_warnings(self.kernel)
