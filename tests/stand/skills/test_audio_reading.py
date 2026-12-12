# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Load the stock audio-reading skills and follow their file and media workflow."""
import re
from pathlib import Path

from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from tests.stand.skills._support import COPIES, SkillsStandCase, as_module

GRAPH = 'audio-reading-spectrogram'
TEXT = 'audio-reading-text-spectrogram'


class AudioReadingSkillsTest(SkillsStandCase):
    COPIES = COPIES + ('video_audio', 'images', 'forwarding', 'safe_shell', 'typhon_heavy')

    async def asyncSetUp(self):
        self._tool_feeds = {}
        await super().asyncSetUp()

    def _keep_last(self, payload):
        if payload.last_message is not None:
            self._tool_feeds[payload.activity_id] = self.acts.kernel_get_feed_snapshot_non_atomic(
                payload.activity_id).messages
        return super()._keep_last(payload)

    def make_tools_kernel(self, **options):
        return super().make_tools_kernel(block_header_size=4096, **options)

    async def run_tool(self, agent, name, **args):
        """Submit the real call using an agent-authored message and capture the resulting tool activity."""
        seen = set(self._finished)
        before = {message.id for message in self.acts.kernel_get_feed_messages_non_atomic(agent)}
        with as_module('tester'):
            text = self.kernel.kernel_generate_tool_call_text_atomic(name, tuple(args.items()))
            self.acts.kernel_add_message_atomic(agent, Message((TextChunk(text),), author=agent))
        def refused():
            return [chunk.text for message in self.acts.kernel_get_feed_messages_non_atomic(agent)
                    if message.id not in before and message.meta.try_get(AREA_GLOBAL, 'recognizer.refused') == (True, True)
                    for chunk in message.chunks_non_atomic() if isinstance(chunk, TextChunk)]

        self.assertTrue(await self.wait_for(lambda: set(self._finished) - seen or refused(), 20), text)
        self.assertFalse(refused(), text)
        (child,) = set(self._finished) - seen
        event = self._finished[child]
        if event.error_text:
            detail = '\n'.join(chunk.text for message in self._tool_feeds[child] for chunk in message.chunks
                               if isinstance(chunk, TextChunk))
            self.fail(f'{name}: {event.error_text}\n{detail}')
        result = self._last[child]
        chunks = result.chunks_non_atomic()
        return ('\n'.join(chunk.text for chunk in chunks if isinstance(chunk, TextChunk)),
                [chunk for chunk in chunks if isinstance(chunk, BinaryChunk)])

    async def test_editor_opens_each_atlas_and_renders_the_original_window(self):
        self.allow_loud('roles.unknown_tool_in_role', 'roles.grouping_overflow')
        for name in (GRAPH, TEXT, 'video-audio-basics'):
            await self.wait_skill(name)
        agent = self.agent()
        await self.call_module_async('roles', 'roles_set', agent, 'video_audio.editor')

        def available():
            return set(self.call_module('recognizer', 'recognizer_list_allowed_tools', agent))

        self.assertNotIn('audio_spectrogram', available())
        folders = {}
        for name in (GRAPH, TEXT):
            body, _ = await self.run_tool(agent, 'load_skill', skill_name=name)
            found = re.search(r'^Skill materials folder: ([^\n]+)', body, re.M)
            self.assertIsNotNone(found, body)
            folders[name] = Path(found[1].strip().strip('`'))
            reference, _ = await self.run_tool(agent, 'read_file',
                                              path=str(folders[name] / 'references' / 'atlas.md'))
            self.assertIn('vowel-hiss', reference)
        self.assertNotIn('audio_spectrogram', available())
        self.assertNotIn('write_file', available())

        image_path = folders[GRAPH] / 'assets' / 'stereo-attack.png'
        _, (chart,) = await self.run_tool(agent, 'read_file', path=str(image_path))
        self.assertEqual(chart.type_hint, 'image/png')
        self.assertEqual(bytes(await chart.read_async(0, 8)), b'\x89PNG\r\n\x1a\n')
        text_path = folders[TEXT] / 'assets' / 'tone-glide.txt'
        example, _ = await self.run_tool(agent, 'read_file', path=str(text_path))
        self.assertIn('6 rows of 0.500 s', example)
        self.assertIn('9 9 9 6', example)

        await self.run_tool(agent, 'load_skill', skill_name='video-audio-basics')
        self.assertIn('audio_spectrogram', available())
        _, (original,) = await self.run_tool(agent, 'read_file', path=str(text_path.with_suffix('.wav')))
        _, (png,) = await self.run_tool(agent, 'audio_spectrogram', audio=original.attachment_reference,
                                       **{'from': '24', 'to': '27', 'as': 'png', 'axes': 'true'})
        self.assertEqual(png.type_hint, 'image/png')
        _, (atlas_png,) = await self.run_tool(agent, 'read_file', path=str(image_path.with_name('tone-glide.png')))
        self.assertTrue(bytes(await atlas_png.read_all_async()) == bytes(await png.read_all_async()),
                        'the editor should render the same PNG from the same source interval')

        fresh, _ = await self.run_tool(agent, 'audio_spectrogram', audio=original.attachment_reference,
                                       **{'from': '25.8', 'to': '26.5', 'as': 'text'})
        self.assertIn('0:25.80-0:26.50', fresh)

        right_path = folders[GRAPH] / 'assets' / 'stereo-attack.wav'
        _, (stereo,) = await self.run_tool(agent, 'read_file', path=str(right_path))
        measure, _ = await self.run_tool(agent, 'audio_measure', audio=stereo.attachment_reference, what='envelope',
                                         channel='1', **{'from': '0.48', 'to': '0.58'})
        self.assertIn('envelope', measure.casefold())
