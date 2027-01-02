# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настоящие файлы и пересылка: чтения заполняют слоты, цель получает бинарные чанки."""
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.events import FORM_SYNC
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import ChunkId
from kernel.entities.message import Message
from tests._support import world
from tests._support.module_packages import load_modules
from tests.stand.recognizer._support import A, RecognizerStandCase, TESTER, as_activity, as_module, paths_module_set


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

    async def test_unknown_reference_does_not_read_an_identically_named_file(self):
        missing = f'{ChunkId.generate().value}.bin'
        world.write_bytes(self.workspace + '/' + missing, b'disk copy')
        for auto in (True, False):
            self.code('state').SETTINGS.attachments.allow_paths_instead_of_chunks = auto
            self.say(self.agent_id, f'tool: show\nfiles: {missing}')
            answers = [m for m in self.feed(self.agent_id) if self.meta_of(m).get('answer')]
            self.assertIn('full attachment ID', self.text_of(answers[-1]))
            self.assertFalse(any(self.meta_of(m).get('recognizer.tool') == 'read_binary_file' for m in answers))
            self.assertEqual(self.got, [])

    async def test_async_probe_matches_launch_with_relative_paths(self):
        async def collect(paths):
            self.got.append(paths)
            return 'permitted'

        self.register_tool('collect', collect, arguments=(A('paths'),), external=True)
        self.right(self.agent_id, 'collect', extra=(
            'arguments:\n  paths:\n    constraint: |\n      assert: path.each_access\n      inner:\n'
            '        assert: bool.all\n        inners:\n'
            '          - assert: dict.value_asserts\n            key: path\n            inner:\n'
            f'              assert: path.inside\n              dir: {self.workspace}/allowed\n'
            '          - assert: dict.value_asserts\n            key: mode\n            inner:\n'
            '              assert: str.value_in\n              values: ["r"]\n'))
        # Внешний потребитель пробы закрепил другую папку. Новый collect получит базу рабочего мира.
        current = self.acts.kernel_find_activity_atomic(self.root)
        with as_module(TESTER):
            current.meta.set(AREA_SEMILOCAL, 'path_access.working_dir', self.workspace + '/other')
        before = self.feed(self.agent_id)
        cases = [('allowed/item rw', False), ('allowed/item r', True), ('outside r', False),
                 ('allowed/item:r', True), ('allowed/item\tw', False), ('allowed/item\nr', True),
                 ('outside:r', False), ('allowed/item:r\noutside\tr', False),
                 ('allowed/item:r\nallowed/other', False), ('allowed/item r\nw', False)]
        for paths, allowed in cases:
            with as_activity(TESTER, self.root):
                result = await self.kernel.modules.kernel_call_module_function_async(
                    'recognizer', 'recognizer_check_tool_call_async', self.agent_id, 'collect', {'paths': paths})
            self.assertTrue(result['checked'], result)
            self.assertIs(result['allowed'], allowed, result)
            self.assertEqual(result['reason'], 'allowed' if allowed else 'constraint')
            self.assertEqual(len(self.feed(self.agent_id)), len(before))
            call = self.kernel.kernel_generate_tool_call_text_atomic('collect', (('paths', paths),))
            self.say(self.agent_id, call)
            self.assertTrue(await self.wait_for(lambda: self.feed(self.agent_id)[-1].chunks))
            answer = self.text_of(self.feed(self.agent_id)[-1])
            self.assertIn('permitted' if allowed else 'constraint', answer.lower())
            before = self.feed(self.agent_id)
        self.assertEqual(self.got, [paths for paths, allowed in cases if allowed])

    async def test_probe_from_running_tool_uses_its_pinned_directory(self):
        pinned = self.workspace + '/fixed'

        def bind(payload):
            activity = self.acts.kernel_get_activity_atomic(payload.activity_id)
            if activity.tool_name == 'collect':
                activity.meta.set(AREA_SEMILOCAL, 'path_access.working_dir', pinned)

        async def collect(path):
            result = await self.kernel.modules.kernel_call_module_function_async(
                'recognizer', 'recognizer_check_tool_call_async', self.agent_id, 'collect', {'path': path})
            self.got.append(result)
            return 'done'

        self.register_tool('collect', collect, arguments=(A('path'),), external=True)
        self.right(self.agent_id, 'collect', extra='arguments:\n  path:\n    constraint: |\n'
                   f'      assert: path.inside\n      dir: {pinned}\n')
        with as_module(TESTER):
            self.kernel.events.kernel_subscribe_atomic('after_kernel_create_tool_activity_atomic', bind, FORM_SYNC)
        self.say(self.agent_id, 'tool: collect\npath: item')
        self.assertTrue(await self.wait_for(lambda: bool(self.got)))
        self.assertEqual(self.got, [dict(checked=True, allowed=True, reason='allowed', text='')])

    async def test_exact_feed_path_and_regular_file_share_one_call(self):
        with as_module(TESTER):
            exact = self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                b'from feed', extension='bin', id_tail='one')
            self.acts.kernel_add_message_atomic(self.agent_id, Message((exact,), author=self.root))
        world.write_bytes(self.workspace + '/one.bin', b'from disk')
        path = f'/mnt/attachments_in_feed_as_files/{self.agent_id.value}/one.bin'
        self.say(self.agent_id, f'tool: show\nfiles: ["{path}", "{self.workspace}/one.bin"]')
        self.assertTrue(await self.wait_for(lambda: bool(self.got)))
        self.assertEqual(self.got, [(b'from feed', b'from disk')])
        answers = [m for m in self.feed(self.agent_id) if self.meta_of(m).get('answer')]
        self.assertEqual([self.meta_of(m)['recognizer.tool'] for m in answers], ['read_binary_file', 'read_binary_file', 'show'])
        self.assert_no_warnings(self.kernel)

    async def test_two_real_files_and_target_all_use_slots(self):
        world.write_bytes(self.workspace + '/one.bin', b'one')
        world.write_bytes(self.workspace + '/two.bin', b'two')
        self.say(self.agent_id, 'tool: show\nfiles: ["./one.bin", "./two.bin"]')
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
            chunks = tuple(TextChunk(stem, id_tail=stem)
                           for stem in ('one', 'two'))
            self.acts.kernel_add_message_atomic(self.agent_id, Message(chunks, author=self.root))
        self.right(self.agent_id, 'show', extra=(
            'arguments:\n  files:\n    constraint: |\n      assert: chunk.each_asserts\n'
            '      min: 1\n      max: 1\n      inner:\n        assert: const.true\n'))
        self.say(self.agent_id, 'tool: show\nfiles: ' + '; '.join(c.attachment_reference for c in chunks))
        self.assertTrue(await self.wait_for(lambda: any(
            'argument «files» failed' in self.text_of(slot) for slot in self.feed(self.agent_id)
            if self.meta_of(slot).get('answer'))))
        answers = [m for m in self.feed(self.agent_id) if self.meta_of(m).get('answer')]
        self.assertEqual([self.meta_of(m)['recognizer.tool'] for m in answers], ['show'])
        self.assertFalse(self.got)
        self.assert_no_warnings(self.kernel)

    async def test_missing_file_does_not_start_target(self):
        self.say(self.agent_id, 'tool: show\nfiles: ./missing.bin')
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
        self.say(self.agent_id, 'tool: show\nfiles: ./denied.bin')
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
            self.assertIn('contains a system placeholder', self.text_of(answer))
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
