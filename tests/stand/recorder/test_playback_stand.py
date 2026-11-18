# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля записи: просмотр окнами gui, удаление, «Вернуться сюда» (ТЗ `TZ_module_recorder` §13, п. 5–8, 10)."""
import os
from pathlib import Path
from unittest.mock import patch

from kernel.entities.message import Message
from kernel.serialization.format import EMPTY_MAGIC
from tests.stand.recorder._support import MODULE, RecorderStandCase, as_module

OTHER = {'gui': 'gui_test', 'session': 'window-2', 'language': 'en'}


class PlaybackTest(RecorderStandCase):
    async def open(self, recording, position=None, window=None):
        args = {'recording': recording} if position is None else {'recording': recording, 'position': position}
        return await self.tab('play_open', args, window)

    async def test_open_stops_recording_and_answers_world_view(self):
        recording = await self.record_some(('a',))
        live = await self.call('recorder_start_recording')
        shown = await self.open(recording)
        self.assertIsNone(self.state.RECORDING.get(), 'вход в просмотр останавливает запись')
        self.assertTrue(os.listdir(os.path.join(self.root_dir, live)))
        view = shown['world_view']
        self.assertEqual(view['source'], recording)
        count = len(self.files(recording))
        self.assertEqual(view['position'], {'at': count - 1, 'epoch': 0})
        self.assertEqual(shown['frame']['count'], count)
        self.assertEqual(set(view['banner']), {'ru', 'en'})
        self.assertIn(f'запись {recording}', view['banner']['ru'])
        self.assertIn(f'кадр {count} из {count}', view['banner']['ru'])
        self.assertEqual(view['button'], {'ru': 'К живому миру', 'en': 'To the live world'})

    async def test_frames_reset_forward_backward_and_ping(self):
        recording = await self.record_some()
        count = len(self.files(recording))
        target = (await self.open(recording, count - 1))['world_view']['position']
        first = await self.call('gui_world_view_frames', recording, None, target, self.window)
        self.assertTrue(first['reset'])
        self.assertFalse(first['more'])
        self.assertIn(EMPTY_MAGIC, first['frames'], 'пропуски пустых кадров заполнены пустышками')
        self.assertGreater(len(first['frames']), count)
        ping = await self.call('gui_world_view_frames', recording, first['cursor'], target, self.window)
        self.assertEqual(ping['frames'], [])
        back = (await self.tab('play_seek', {'position': 1}))['world_view']['position']
        backward = await self.call('gui_world_view_frames', recording, first['cursor'], back, self.window)
        self.assertTrue(backward['reset'], 'назад — заново от I')
        forward = await self.call('gui_world_view_frames', recording, backward['cursor'], target, self.window)
        self.assertFalse(forward['reset'], 'вперёд в той же группе — только P')
        self.assertEqual(forward['cursor'], target)

    async def test_frames_are_loadable_by_the_kernel(self):
        recording = await self.record_some(('один', 'два'))
        count = len(self.files(recording))
        target = (await self.open(recording, count - 1))['world_view']['position']
        answer = await self.call('gui_world_view_frames', recording, None, target, self.window)
        with as_module(MODULE):
            world = await self.kernel.snapshots.kernel_materialize_snapshot_async(answer['frames'][0],
                                                                                 tuple(answer['frames'][1:]))
        self.assertTrue(world.activities)

    async def test_answer_limit_gives_more(self):
        recording = await self.record_some()
        count = len(self.files(recording))
        target = (await self.open(recording, count - 1))['world_view']['position']
        self.state.SETTINGS.playback.max_response_bytes = 1
        part = await self.call('gui_world_view_frames', recording, None, target, self.window)
        self.assertTrue(part['more'])
        self.assertEqual(len(part['frames']), 1, 'один кадр больше предела — отдаётся один')
        rest = await self.call('gui_world_view_frames', recording, part['cursor'], target, self.window)
        self.assertFalse(rest['reset'])

    async def test_windows_are_independent_and_forgotten(self):
        recording = await self.record_some()
        await self.open(recording, 0)
        await self.open(recording, 2, OTHER)
        step = await self.tab('play_step', {'delta': 1})
        self.assertEqual(step['world_view']['position']['at'], 1)
        other = await self.tab('play_step', {'delta': -1}, OTHER)
        self.assertEqual(other['world_view']['position']['at'], 1)
        watching = self.module('model').get('watching')
        self.assertEqual(watching, {'gui_test/window-1': {'recording': recording, 'at': 1},
                                    'gui_test/window-2': {'recording': recording, 'at': 1}})
        self.assertEqual(await self.tab('whoami', None, OTHER), {'window': 'gui_test/window-2'})
        await self.tab('gui.window_gone', None, OTHER)
        self.assertNotIn('gui_test/window-2', self.module('model').get('watching'), 'ушедшее окно — из модели вон')
        with self.assertRaises(ValueError):
            await self.tab('play_step', {'delta': 1}, OTHER)
        self.assertIsNone(await self.tab('gui.something_new'))
        self.assertEqual(await self.tab('play_close'), {'world_view': None})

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
        window = await self.call('gui_world_view_body', recording, token, 4, 10, self.window)
        self.assertEqual(window, data[4:14])
        self.assertIsNone(await self.call('gui_world_view_body', recording, 'nope', 0, 10, self.window))
        with self.assertRaises(ValueError):
            await self.call('gui_world_view_body', recording, '../x', 0, 10, self.window)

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
    def recording_contents(self, name):
        folder = Path(self.root_dir, name)
        return {path.relative_to(folder): path.read_bytes() for path in folder.rglob('*') if path.is_file()}

    async def test_delete_refuses_running_and_makes_watchers_gone(self):
        recording = await self.record_some(('a',))
        target = (await self.tab('play_open', {'recording': recording}))['world_view']['position']
        running = await self.call('recorder_start_recording')
        with self.assertRaises(RuntimeError):
            await self.tab('recording_delete', {'recording': running})
        await self.call('recorder_stop_recording')
        await self.tab('recording_delete', {'recording': recording})
        self.assertFalse(os.path.exists(os.path.join(self.root_dir, recording)))
        gone = await self.call('gui_world_view_frames', recording, None, target, self.window)
        self.assertEqual(gone, {'gone': True})
        listed = await self.tab('recordings')
        self.assertEqual([item['id'] for item in listed['items']], [running])

    async def test_return_here_rewinds_world_and_keeps_the_entire_recording(self):
        bp = await self.call('recorder_set_breakpoint', {'kind': 'agent_gone'})
        recording = await self.record_some(('раз', 'два', 'три'))
        files = self.files(recording)
        contents = self.recording_contents(recording)
        position = len(files) - 2
        other = (await self.tab('play_open', {'recording': recording, 'position': position}, OTHER))['world_view']
        opened = await self.tab('play_open', {'recording': recording, 'position': position})
        self.say('после записи')
        answer = await self.tab('play_return_here', window=dict(self.window, world_view_shown=opened['world_view']))
        self.assertIsNone(answer['world_view'])
        self.assertEqual(answer['seek']['dropped'], 0)
        self.assertEqual(self.texts(self.kernel, self.root), ['раз', 'два'])
        self.assertTrue(self.paused(), 'мир остаётся на паузе')
        self.assertEqual(self.recording_contents(recording), contents)
        self.assertIn('frames', await self.call('gui_world_view_frames', recording, None, other['position'], OTHER))
        with as_module(MODULE):
            await self.module('storage').scan()
        self.assertEqual((await self.tab('play_open', {'recording': recording}))['frame']['count'], len(files))
        self.assertIsNone(self.state.RECORDING.get())
        listed = await self.call('recorder_list_breakpoints')
        self.assertEqual([item['id'] for item in listed], [bp], 'точки перемотку пережили')
        self.assertFalse(listed[0]['hit'], 'снос мира при вливании точку «исчез агент» не будит')
        self.assertTrue(self.notifications(self.kernel, code='recorder.seek_performed'))
        self.resume()

    async def test_return_to_active_or_other_recording_finalizes_current_recording(self):
        target = await self.record_some(('состояние в записи',))
        original = self.recording_contents(target)
        for seek_active in (True, False):
            with self.subTest(seek_active=seek_active):
                active = await self.call('recorder_start_recording')
                session = self.state.RECORDING.get()
                with as_module('tester'):
                    self.kernel.globals.kernel_pause_world_atomic()
                old_files = self.recording_contents(active)
                self.say('сообщение для финального кадра')
                await self.call('recorder_seek', active if seek_active else target, 0)
                self.assertTrue(session.done.is_set())
                self.assertIsNone(self.state.RECORDING.get())
                self.assertTrue(self.paused())
                self.assertEqual(self.recording_contents(target), original)
                new_files = self.recording_contents(active)
                self.assertEqual({path: new_files[path] for path in old_files}, old_files)
                self.assertGreater(len(new_files), len(old_files), 'финальный кадр сохранён')
                self.resume()
                self.assertIsNone(self.state.RECORDING.get())
        self.assertNotEqual(await self.call('recorder_start_recording'), active)

    async def test_corrupt_target_does_not_pause_or_stop_recording(self):
        target = await self.record_some(('состояние в записи',))
        Path(self.root_dir, target, self.files(target)[0]).write_bytes(b'invalid frame')
        await self.call('recorder_start_recording')
        session = self.state.RECORDING.get()
        with self.assertRaisesRegex(RuntimeError, 'чтение кадров записи'):
            await self.call('recorder_seek', target, 0)
        self.assertIs(self.state.RECORDING.get(), session)
        self.assertFalse(session.stop.is_set())
        self.assertFalse(self.paused())

    async def test_failed_finalization_does_not_apply_snapshot(self):
        target = await self.record_some(('состояние в записи',))
        with as_module('tester'):
            self.kernel.globals.kernel_pause_world_atomic()
        self.say('живой мир перед переходом')
        await self.call('recorder_start_recording')

        async def fail_write(_session, frame):
            frame.release()
            raise OSError('ошибка записи')

        with patch.object(self.module('recording'), 'write', fail_write):
            with self.assertRaisesRegex(RuntimeError, 'завершение текущей записи'):
                await self.call('recorder_seek', target, 0)
        self.assertIn('живой мир перед переходом', self.texts(self.kernel, self.root))
        self.assertIsNone(self.state.RECORDING.get())

    async def test_return_here_refuses_an_unshown_target(self):
        recording = await self.record_some(('раз', 'два'))
        before = self.files(recording)
        opened = await self.tab('play_open', {'recording': recording, 'position': 0})
        with self.assertRaisesRegex(ValueError, 'ещё не показан'):
            await self.tab('play_return_here')
        await self.tab('play_seek', {'position': len(before) - 1})
        with self.assertRaisesRegex(ValueError, 'ещё не показан'):
            await self.tab('play_return_here', window=dict(self.window, world_view_shown=opened['world_view']))
        self.assertEqual(self.files(recording), before, 'отказ не обрезает запись')


class InterfaceTest(RecorderStandCase):
    """Справка фронтенду: есть ли в мире кадра хоть одна GUI-активность (тул `launch_gui`) — окну есть куда сесть
    после «Вернуться сюда», в том числе в запись другого запуска (решение владельца 04.11). Бекенд не запрещает."""

    async def record_birth(self):
        import asyncio

        async def launch_gui():                                 # подставной сервер окна: живёт, пока его не снесут
            await asyncio.sleep(60)
        self.register(self.kernel, 'launch_gui', launch_gui)
        recording = await self.call('recorder_start_recording')
        session = self.state.RECORDING.get()
        await self.wait_for(lambda: False, 0.3)
        node = self.launch(self.kernel, self.root, 'launch_gui')  # GUI-активность рождается посреди записи
        await self.wait_for(lambda: session.frames >= 3, 5)
        self.say('после рождения ноды')
        before = session.frames
        await self.wait_for(lambda: session.frames > before, 5)
        await self.call('recorder_stop_recording')
        return recording, node

    async def test_flag_is_about_any_gui_activity(self):
        recording, node = await self.record_birth()
        first = await self.tab('play_open', {'recording': recording, 'position': 0}, self.window)
        self.assertEqual(first['interface'], {'exists': False})
        last = await self.tab('play_open', {'recording': recording}, self.window)
        self.assertEqual(last['interface'], {'exists': True}, 'чужая GUI-активность — тоже место окну')

    async def test_flag_from_frames_on_disk(self):
        recording, node = await self.record_birth()
        _, index = self.state.INDEXES.try_get(recording)
        for entry in index.snapshot():
            entry.delta = None                                  # как у записи, поднятой сканом с диска
        self.assertTrue((await self.tab('play_open', {'recording': recording}, self.window))['interface']['exists'])
        self.assertFalse((await self.tab('play_step', {'delta': -100}, self.window))['interface']['exists'])

    async def test_agent_is_not_an_interface(self):
        recording = await self.call('recorder_start_recording')
        session = self.state.RECORDING.get()
        self.agent(self.kernel, self.room_id)
        await self.wait_for(lambda: session.frames >= 2, 5)
        await self.call('recorder_stop_recording')
        self.assertFalse((await self.tab('play_open', {'recording': recording}, self.window))['interface']['exists'])

    async def test_backend_still_rewinds_before_the_node_existed(self):
        recording, node = await self.record_birth()
        summary = await self.call('recorder_seek', recording, 0)
        self.assertEqual(summary['position'], 0)
        with as_module('tester'):
            self.assertFalse(self.acts.kernel_activity_exists_atomic(node), 'бекенд перемотку не запрещает')


class FilesTreeTest(RecorderStandCase):
    """Щелчок по папке записи в дереве файлов открывает вкладку (письмо сессии gui 30.10)."""

    class Remote:
        def __init__(self):
            self.opened = []

        def open_custom_tab(self, tab, data=None):
            self.opened.append((tab, data))

    async def click(self, names, click='click', kind='d'):
        remote = self.Remote()
        entry = {'id': 7, 'kind': kind, 'name': names[-1], 'sealed': True, 'cut': False, 'names': list(names)}
        self.assertIsNone(await self.module('public.tree').gui_files_tree_click(entry, click, self.window,
                                                                               action=remote))
        return remote.opened

    async def test_single_selects_double_plays(self):
        recording = await self.record_some(('a',))
        single = await self.click(['work', 'recordings', recording])
        double = await self.click(['work', 'recordings', recording], 'double')
        self.assertEqual([(tab, data['recording'], data['play']) for tab, data in single + double],
                         [('timeline', recording, False), ('timeline', recording, True)])
        self.assertLess(single[0][1]['open'], double[0][1]['open'], 'номер «открой» растёт на каждом щелчке')

    async def test_not_ours_is_ignored(self):
        recording = await self.record_some(('a',))
        self.assertEqual(await self.click(['work', 'other', recording]), [], 'не в папке записей')
        self.assertEqual(await self.click(['work', 'recordings', 'nope_20260101_000000']), [], 'записи нет')
        self.assertEqual(await self.click(['work', 'recordings', recording], kind='f'), [], 'не папка')
        self.assertEqual(await self.click([recording]), [], 'без родителя')
        self.assertEqual(await self.click(['work', 'recordings', recording], 'triple'), [])
