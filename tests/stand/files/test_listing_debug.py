# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Диагностика реального list_dir: своя лента, границы операций и неизменный итог."""
import dataclasses

from tests.stand.files._support import BEFORE_DELETE, FilesStandCase


class ListingDebugTest(FilesStandCase):
    def enable(self):
        settings = self.module_state.SETTINGS
        self.module_state.SETTINGS = dataclasses.replace(
            settings, tools=dataclasses.replace(settings.tools, list_debug=True))

    async def captured(self, **arguments):
        messages = []
        launched = []

        def grab(payload):
            if launched and payload.activity_id == launched[0]:
                feed = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(payload.activity_id)
                messages.extend(''.join(chunk.text for chunk in item.chunks if hasattr(chunk, 'text'))
                                for item in feed.messages)

        self.subscribe(self.kernel, BEFORE_DELETE, grab, module='capture-list-debug')
        launched.append(self.launch(self.kernel, self.root, 'list_dir', tuple(arguments.items())))
        await self.wait_gone(self.kernel, launched[0], seconds=60)
        self.assert_no_warnings(self.kernel)
        return messages

    async def test_disabled_and_enabled_have_identical_result(self):
        self.write('debug-tree/sub/a.txt', 'a')
        self.write('debug-tree/.folder.toml', '[folder]\nsealed = true\n')
        arguments = dict(path='debug-tree', max_depth='3', format='yaml')
        ordinary = await self.captured(**arguments)
        self.assertFalse(any(text.startswith('[list_dir #') for text in ordinary))
        self.enable()
        messages = await self.captured(**arguments)
        self.assertEqual(messages[-1], ordinary[-1])
        diagnostic = [text for text in messages if text.startswith('[list_dir #')]
        self.assertTrue(diagnostic)
        for number, text in enumerate(diagnostic, 1):
            self.assertTrue(text.startswith(f'[list_dir #{number} +'), text)
        for step in ('resolve', 'root_info', 'enumerate', 'descriptor', 'select', 'entry_info', 'result'):
            self.assertTrue(any('BEGIN ' + step in text for text in diagnostic), step)
            self.assertTrue(any('END ' + step in text for text in diagnostic), step)
        self.assertTrue(any('sealed=True' in text for text in diagnostic))
        self.assertTrue(any('depth=2 stack_size=2' in text and 'enter' in text for text in diagnostic))
        self.assertIn('END result', diagnostic[-1])

    async def test_failed_resolution_keeps_begin_and_final_refusal(self):
        self.enable()
        messages = await self.captured(path='missing-debug-folder/not-here', format='yaml')
        self.assertTrue(any('BEGIN resolve' in text for text in messages))
        self.assertFalse(any('END resolve' in text for text in messages))
        result = self.kernel.kernel_load_yaml_non_atomic(messages[-1])
        self.assertIn('refused', result)

    async def test_pruned_folders_never_reach_enumeration(self):
        self.write('debug-prune/recordings/.folder.toml', '[folder]\nexclude_from_file_search = true\n')
        self.write('debug-prune/recordings/recorded.txt', 'a')
        self.enable()
        messages = await self.captured(path='debug-prune', max_depth='2', format='yaml')
        diagnostics = [message for message in messages if message.startswith('[list_dir #')]
        self.assertTrue(any('excluded_from_search' in message and '/recordings' in message for message in diagnostics))
        self.assertFalse(any('BEGIN enumerate' in message and '/recordings' in message for message in diagnostics))
        self.assertNotIn('recorded.txt', messages[-1])

    async def test_empty_text_result_is_after_diagnostics(self):
        self.write('debug-empty/a.txt', 'a')
        self.enable()
        messages = await self.captured(path='debug-empty', filter='*.none')
        self.assertIn('END result', messages[-2])
        self.assertFalse(messages[-1].startswith('[list_dir #'))
