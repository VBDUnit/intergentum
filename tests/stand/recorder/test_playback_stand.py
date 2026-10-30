# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля записи: просмотр окнами gui, удаление, «Вернуться сюда» (ТЗ `TZ_module_recorder` §13, п. 5–8, 10)."""
import os

from kernel.entities.message import Message
from kernel.serialization.format import EMPTY_MAGIC
from tests.stand.recorder._support import MODULE, RecorderStandCase, as_module

OTHER = {'gui': 'gui_test', 'session': 'window-2', 'language': 'en'}


class PlaybackTest(RecorderStandCase):
    async def open(self, recording, position=None, window=None):
        args = {'recording': recording} if position is None else {'recording': recording, 'position': position}
        return await self.tab('play_open', args, window)

    async def test_open_stops_recording_and_answers_playback(self):
        recording = await self.record_some(('a',))
        live = await self.call('recorder_start_recording')
        shown = await self.open(recording)
        self.assertIsNone(self.state.RECORDING.get(), 'вход в просмотр останавливает запись')
        self.assertTrue(os.listdir(os.path.join(self.root_dir, live)))
        playback = shown['playback']
        self.assertEqual(playback['recording'], recording)
        count = len(self.files(recording))
        self.assertEqual(playback['position'], {'at': count - 1, 'epoch': 0})
        self.assertEqual(shown['frame']['count'], count)
        self.assertEqual(set(playback['title']), {'ru', 'en'})

    async def test_frames_reset_forward_backward_and_ping(self):
        recording = await self.record_some()
        count = len(self.files(recording))
        target = (await self.open(recording, count - 1))['playback']['position']
        first = await self.call('gui_playback_frames', recording, None, target, self.window)
        self.assertTrue(first['reset'])
        self.assertFalse(first['more'])
        self.assertIn(EMPTY_MAGIC, first['frames'], 'пропуски пустых кадров заполнены пустышками')
        self.assertGreater(len(first['frames']), count)
        ping = await self.call('gui_playback_frames', recording, first['cursor'], target, self.window)
        self.assertEqual(ping['frames'], [])
        back = (await self.tab('play_seek', {'position': 1}))['playback']['position']
        backward = await self.call('gui_playback_frames', recording, first['cursor'], back, self.window)
        self.assertTrue(backward['reset'], 'назад — заново от I')
        forward = await self.call('gui_playback_frames', recording, backward['cursor'], target, self.window)
        self.assertFalse(forward['reset'], 'вперёд в той же группе — только P')
        self.assertEqual(forward['cursor'], target)

    async def test_frames_are_loadable_by_the_kernel(self):
        recording = await self.record_some(('один', 'два'))
        count = len(self.files(recording))
        target = (await self.open(recording, count - 1))['playback']['position']
        answer = await self.call('gui_playback_frames', recording, None, target, self.window)
        with as_module(MODULE):
            world = await self.kernel.snapshots.kernel_materialize_snapshot_async(answer['frames'][0],
                                                                                 tuple(answer['frames'][1:]))
        self.assertTrue(world.activities)

    async def test_answer_limit_gives_more(self):
        recording = await self.record_some()
        count = len(self.files(recording))
        target = (await self.open(recording, count - 1))['playback']['position']
        self.state.SETTINGS.playback.max_response_bytes = 1
        part = await self.call('gui_playback_frames', recording, None, target, self.window)
        self.assertTrue(part['more'])
        self.assertEqual(len(part['frames']), 1, 'один кадр больше предела — отдаётся один')
        rest = await self.call('gui_playback_frames', recording, part['cursor'], target, self.window)
        self.assertFalse(rest['reset'])

    async def test_windows_are_independent_and_forgotten(self):
        recording = await self.record_some()
        await self.open(recording, 0)
        await self.open(recording, 2, OTHER)
        step = await self.tab('play_step', {'delta': 1})
        self.assertEqual(step['playback']['position']['at'], 1)
        other = await self.tab('play_step', {'delta': -1}, OTHER)
        self.assertEqual(other['playback']['position']['at'], 1)
        watching = self.module('model').get('watching')
        self.assertEqual(watching, {'gui_test/window-1': {'recording': recording, 'at': 1},
                                    'gui_test/window-2': {'recording': recording, 'at': 1}})
        self.assertEqual(await self.tab('whoami', None, OTHER), {'window': 'gui_test/window-2'})
        await self.tab('gui.window_gone', None, OTHER)
        self.assertNotIn('gui_test/window-2', self.module('model').get('watching'), 'ушедшее окно — из модели вон')
        with self.assertRaises(ValueError):
            await self.tab('play_step', {'delta': 1}, OTHER)
        self.assertIsNone(await self.tab('gui.something_new'))
        self.assertEqual(await self.tab('play_close'), {'playback': None})

    async def test_body_window(self):
        recording = await self.call('recorder_start_recording')
        session = self.state.RECORDING.get()
        data = b'\x89PNG' + bytes(range(256)) * 20
        with as_module('tester'):
            chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint='image/png')
            self.acts.kernel_add_message_atomic(self.root, Message((chunk,)))
        await self.wait_for(lambda: session.frames >= 2, 5)
        await self.call('recorder_stop_recording')
        token = os.listdir(os.path.join(self.root_dir, recording, 'bodies'))[0][:-len('.body')]
        window = await self.call('gui_playback_body', recording, token, 4, 10, self.window)
        self.assertEqual(window, data[4:14])
        self.assertIsNone(await self.call('gui_playback_body', recording, 'nope', 0, 10, self.window))
        with self.assertRaises(ValueError):
            await self.call('gui_playback_body', recording, '../x', 0, 10, self.window)

    async def test_bad_args_are_refused_with_text(self):
        with self.assertRaises(ValueError):
            await self.tab('play_open', {'recording': 'nope'})
        with self.assertRaises(ValueError):
            await self.tab('play_seek', {'position': 'x'})
        with self.assertRaises(ValueError):
            await self.tab('recordings', {'from': -1})
        with self.assertRaises(ValueError):
            await self.tab('no_such_op')
        with self.assertRaises(ValueError):
            await self.call('gui_custom_tab_call', 'other_tab', 'pause', None, self.window)


class DeleteAndSeekTest(RecorderStandCase):
    async def test_delete_refuses_running_and_makes_watchers_gone(self):
        recording = await self.record_some(('a',))
        target = (await self.tab('play_open', {'recording': recording}))['playback']['position']
        running = await self.call('recorder_start_recording')
        with self.assertRaises(RuntimeError):
            await self.tab('recording_delete', {'recording': running})
        await self.call('recorder_stop_recording')
        await self.tab('recording_delete', {'recording': recording})
        self.assertFalse(os.path.exists(os.path.join(self.root_dir, recording)))
        gone = await self.call('gui_playback_frames', recording, None, target, self.window)
        self.assertEqual(gone, {'gone': True})
        listed = await self.tab('recordings')
        self.assertEqual([item['id'] for item in listed['items']], [running])

    async def test_return_here_rewinds_world_and_cuts_the_future(self):
        bp = await self.call('recorder_set_breakpoint', {'kind': 'agent_gone'})
        recording = await self.record_some(('раз', 'два', 'три'))
        files = self.files(recording)
        position = len(files) - 2
        other = (await self.tab('play_open', {'recording': recording, 'position': position}, OTHER))['playback']
        await self.tab('play_open', {'recording': recording, 'position': position})
        self.say('после записи')
        answer = await self.tab('play_return_here')
        self.assertIsNone(answer['playback'])
        self.assertEqual(answer['seek']['dropped'], 1)
        self.assertEqual(self.texts(self.kernel, self.root), ['раз', 'два'])
        self.assertTrue(self.paused(), 'мир остаётся на паузе')
        self.assertEqual(len(self.files(recording)), len(files) - 1, 'будущее стёрто')
        gone = await self.call('gui_playback_frames', recording, None, other['position'], OTHER)
        self.assertEqual(gone, {'gone': True})
        self.assertIsNone(self.state.RECORDING.get())
        listed = await self.call('recorder_list_breakpoints')
        self.assertEqual([item['id'] for item in listed], [bp], 'точки перемотку пережили')
        self.assertFalse(listed[0]['hit'], 'снос мира при вливании точку «исчез агент» не будит')
        self.assertTrue(self.notifications(self.kernel, code='recorder.seek_performed'))
        self.resume()


class InterfaceTest(RecorderStandCase):
    """Справка фронтенду: была ли в кадре нода GUI именно этого окна (решение архитектора 30.10)."""

    async def record_birth(self):
        recording = await self.call('recorder_start_recording')
        session = self.state.RECORDING.get()
        await self.wait_for(lambda: False, 0.3)
        node = self.agent(self.kernel, self.room_id)            # «нода GUI» этого окна рождается посреди записи
        await self.wait_for(lambda: session.frames >= 3, 5)
        self.say('после рождения ноды')
        before = session.frames
        await self.wait_for(lambda: session.frames > before, 5)
        await self.call('recorder_stop_recording')
        return recording, node

    async def test_flag_is_about_this_window_node(self):
        recording, node = await self.record_birth()
        window = {'gui': node.value, 'session': 'w', 'language': 'ru'}
        first = await self.tab('play_open', {'recording': recording, 'position': 0}, window)
        self.assertEqual(first['interface'], {'activity': node.value, 'exists': False})
        last = await self.tab('play_open', {'recording': recording}, window)
        self.assertEqual(last['interface'], {'activity': node.value, 'exists': True})
        other = await self.tab('play_open', {'recording': recording}, self.window)
        self.assertFalse(other['interface']['exists'], 'чужая нода — свой ответ')

    async def test_flag_from_frames_on_disk(self):
        recording, node = await self.record_birth()
        _, index = self.state.INDEXES.try_get(recording)
        for entry in index.snapshot():
            entry.delta = None                                  # как у записи, поднятой сканом с диска
        window = {'gui': node.value, 'session': 'w', 'language': 'ru'}
        self.assertTrue((await self.tab('play_open', {'recording': recording}, window))['interface']['exists'])
        self.assertFalse((await self.tab('play_step', {'delta': -100}, window))['interface']['exists'])

    async def test_backend_still_rewinds_before_the_node_existed(self):
        recording, node = await self.record_birth()
        summary = await self.call('recorder_seek', recording, 0)
        self.assertEqual(summary['position'], 0)
        with as_module('tester'):
            self.assertFalse(self.acts.kernel_activity_exists_atomic(node), 'бекенд перемотку не запрещает')
