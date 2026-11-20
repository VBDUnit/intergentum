# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настоящие файлы и пересылка: чтения заполняют слоты, цель получает бинарные чанки."""
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from kernel.entities.message import Message
from tests._support import world
from tests._support.module_packages import load_modules
from tests.stand.recognizer._support import A, RecognizerStandCase, TESTER, as_module, paths_module_set


class PathsFilesTest(RecognizerStandCase):
    def load_modules(self):
        folder, self.workspace = paths_module_set()
        load_modules(self.kernel, folder, {name: {'critical': True} for name in ('recognizer', 'files', 'forwarding')})

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.code('state').SETTINGS.attachments.allow_paths_instead_of_chunks = True
        self.agent_id = self.agent()
        self.got = []

        async def show(files):
            self.got.append(tuple([bytes(await chunk.read_all_async()) for chunk in files]))
            return 'target finished'
        self.register_tool('show', show, arguments=(A('files', 'chunks'),), external=True)
        self.right(self.agent_id, 'show')
        self.right(self.agent_id, 'read_binary_file')

    async def test_exact_feed_path_and_regular_file_share_one_call(self):
        with as_module(TESTER):
            exact = self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                b'from feed', extension='bin', identifier=new_identifier_with_custom_tail(ChunkId, 'one'))
            self.acts.kernel_add_message_atomic(self.agent_id, Message((exact,), author=self.root))
        world.write_bytes(self.workspace + '/one.bin', b'from disk')
        path = f'/mnt/attachments_in_feed_as_files/{self.agent_id.value}/one.bin'
        self.say(self.agent_id, f'tool: show\nfiles: ["{path}", "{self.workspace}/one.bin"]')
        self.assertTrue(await self.wait_for(lambda: bool(self.got)))
        self.assertEqual(self.got, [(b'from feed', b'from disk')])
        answers = [m for m in self.feed(self.agent_id) if self.meta_of(m).get('answer')]
        self.assertEqual([self.meta_of(m)['recognizer.tool'] for m in answers], ['read_binary_file', 'show'])
        self.assert_no_warnings(self.kernel)

    async def test_two_real_files_and_target_all_use_slots(self):
        world.write_bytes(self.workspace + '/one.bin', b'one')
        world.write_bytes(self.workspace + '/two.bin', b'two')
        self.say(self.agent_id, 'tool: show\nfiles: ["one.bin", "two.bin"]')
        self.assertTrue(await self.wait_for(lambda: bool(self.got)))
        self.assertEqual(self.got, [(b'one', b'two')])
        self.assertTrue(await self.wait_for(lambda: any('target finished' in self.text_of(m)
                                                        for m in self.feed(self.agent_id))))
        answers = [m for m in self.feed(self.agent_id) if self.meta_of(m).get('answer')]
        self.assertEqual([self.meta_of(m)['recognizer.tool'] for m in answers],
                         ['read_binary_file', 'read_binary_file', 'show'])
        self.assertTrue(all(m.chunks for m in answers))
        self.assertTrue(all(not self.meta_of(m).get('compress.disable') for m in answers))
        self.assert_no_warnings(self.kernel)

    async def test_delimited_list_still_passes_through_count_constraints(self):
        with as_module(TESTER):
            chunks = tuple(TextChunk(stem, identifier=new_identifier_with_custom_tail(ChunkId, stem))
                           for stem in ('one', 'two'))
            self.acts.kernel_add_message_atomic(self.agent_id, Message(chunks, author=self.root))
        self.right(self.agent_id, 'show', extra=(
            'arguments:\n  files:\n    constraint: |\n      assert: chunk.each_asserts\n'
            '      min: 1\n      max: 1\n      inner:\n        assert: const.true\n'))
        self.say(self.agent_id, 'tool: show\nfiles: one.txt; two.txt')
        self.assertTrue(await self.wait_for(lambda: any(
            'argument «files» failed' in self.text_of(slot) for slot in self.feed(self.agent_id)
            if self.meta_of(slot).get('answer'))))
        answers = [m for m in self.feed(self.agent_id) if self.meta_of(m).get('answer')]
        self.assertEqual([self.meta_of(m)['recognizer.tool'] for m in answers], ['show'])
        self.assertFalse(self.got)
        self.assert_no_warnings(self.kernel)

    async def test_missing_file_does_not_start_target(self):
        self.say(self.agent_id, 'tool: show\nfiles: missing.bin')
        self.assertTrue(await self.wait_for(lambda: any(self.meta_of(m).get('answer') and m.chunks
                                                       for m in self.feed(self.agent_id))))
        self.assertEqual(self.got, [])
        self.assertFalse(any(self.meta_of(m).get('recognizer.path_pending') for m in self.feed(self.agent_id)))
        self.assertFalse(any('tool: show' in self.text_of(m) for m in self.feed(self.agent_id)
                             if self.meta_of(m).get('type') != 'tool'))
        self.assert_no_warnings(self.kernel)

    async def test_path_constraint_is_checked_by_normal_read_pipeline(self):
        world.write_bytes(self.workspace + '/denied.bin', b'must not reach target')
        self.right(self.agent_id, 'read_binary_file', extra='arguments:\n  path:\n    constraint: |\n      assert: const.false\n')
        self.say(self.agent_id, 'tool: show\nfiles: denied.bin')
        self.assertTrue(await self.wait_for(lambda: any(self.meta_of(m).get('answer') and m.chunks
                                                       for m in self.feed(self.agent_id))))
        self.assertEqual(self.got, [])
        answers = [m for m in self.feed(self.agent_id) if self.meta_of(m).get('answer')]
        self.assertEqual(len(answers), 1)
        self.assertTrue(all(m.chunks for m in answers))
        self.assertIn('constraint', self.text_of(answers[0]).lower())
        self.assertFalse(any(self.meta_of(m).get('recognizer.path_pending') for m in self.feed(self.agent_id)))
        self.assert_no_warnings(self.kernel)

    async def test_placeholder_as_read_path_is_refused_before_filesystem(self):
        stub = self.code('launch.attachments').pending_placeholder(1)
        for value in (stub, '<pending attachment 1>'):
            self.say(self.agent_id, f'tool: read_binary_file\npath: {value}')
            answer = self.feed(self.agent_id)[-1]
            self.assertTrue(self.meta_of(answer).get('recognizer.refused'))
            self.assertIn('not a file path or attachment ID', self.text_of(answer))
            self.assertNotIn('OSError', self.text_of(answer))
        self.assert_no_warnings(self.kernel)

    async def test_list_dir_dot_stays_a_path_with_option_on_and_off(self):
        world.makedirs(self.workspace + '/nested', exist_ok=True)
        world.write_bytes(self.workspace + '/nested/marker.txt', b'marker')
        constraints = self.always_true('list_dir').replace(
            '  path:\n    constraint: |\n      assert: const.true\n',
            '  path:\n    constraint: |\n      assert: path.inside\n      dir: "{{global.working_dir}}"\n')
        self.right(self.agent_id, 'list_dir', extra=constraints)
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                self.code('state').SETTINGS.attachments.allow_paths_instead_of_chunks = enabled
                message_id = self.say(self.agent_id, 'tool: list_dir\npath: .\nmax_depth: 3\nformat: yaml')
                def answer():
                    feed = self.feed(self.agent_id)
                    position = next(i for i, message in enumerate(feed) if message.id == message_id)
                    return feed[position + 1]
                self.assertTrue(await self.wait_for(lambda: bool(answer().chunks)))
                text = self.text_of(answer())
                self.assertIn(self.workspace.replace('\\', '/'), text)
                self.assertIn('marker.txt', text)
                self.assertFalse(self.meta_of(answer()).get('recognizer.refused'))
                self.assertFalse(any(self.meta_of(m).get('recognizer.path_read') for m in self.feed(self.agent_id)))
        self.assert_no_warnings(self.kernel)
