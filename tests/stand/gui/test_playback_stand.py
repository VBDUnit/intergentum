# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui: события вкладки и окна, воспроизведение записи модуля в окне (решения владельца 30.10).

Все вызовы — от gui к модулю: события — служебными `op` `gui.*` функции вкладки; включить запись — ключ `playback` в
ответе вкладки; кадры и тела gui тянет у модуля (`gui_playback_frames`, `gui_playback_body`); вывести окно — ответ
`gone`. Кадры записи пробника — настоящие кадры мира, снятые своим контекстом захвата."""
from kernel.snapshots.settings import CaptureSettings
from tests.stand.gui._support import PROBE, as_module
from tests.stand.gui.test_actions_stand import ActionsCase
from tests.stand.gui.test_stream_stand import NOTICE, records


class PlaybackCase(ActionsCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.windows = self.server.windows
        # GUI стенда — корень вложенной комнаты (под корнем стенда), не главной: зона первой версии не вся. Правило
        # зоны проверяет ZoneTest; здесь — GUI, чья зона весь мир (как у GUI старта системы).
        self.windows.in_zone = lambda: True

    def notices(self, kind):
        return [r.fields[3] for r in records(bytes(self.stream.body), NOTICE) if r.fields[2] == kind]

    def calls(self, op):
        return [item for item in self.probe.TAB_CALLS if item[1] == op]

    def record(self, count):
        """Запись пробника: I и `count - 1` P настоящих кадров мира (между кадрами в мире что-то меняется)."""
        with as_module('tester'):
            context = self.kernel.snapshots.kernel_create_capture_context_atomic(CaptureSettings(bodies='skip'))
        frames = []
        try:
            for index in range(count):
                if index:
                    self.agent()                                  # мир изменился — P не пустой
                frame = context.capture_frame() if index == 0 else context.try_capture_p_frame()
                frames.append(bytes(frame.bytes))
                frame.release()
        finally:
            with as_module('tester'):
                self.kernel.snapshots.kernel_release_capture_context_atomic(context)
        return frames

    async def watch(self, recording, position):
        return await self.done('custom_tab_call', module=PROBE, tab='counter', op='watch',
                               args={'recording': recording, 'position': position})

    async def wait_notice(self, kind, count):
        self.assertTrue(await self.wait_for(lambda: len(self.notices(kind)) >= count, 5), f'нет уведомления {kind}')
        return self.notices(kind)[count - 1]


class TabEventsTest(PlaybackCase):
    async def test_tab_events_reach_the_module_as_reserved_ops(self):
        for event in ('opened', 'shown', 'hidden', 'closed'):
            self.assertEqual(await self.done('custom_tab_event', module=PROBE, tab='counter', event=event), {})
        self.assertTrue(await self.wait_for(lambda: len(self.calls('gui.closed')) == 1, 5))
        ops = [item[1] for item in self.probe.TAB_CALLS]
        self.assertEqual(ops, ['gui.opened', 'gui.shown', 'gui.hidden', 'gui.closed'])
        tab, _, args, context = self.probe.TAB_CALLS[0]
        self.assertEqual((tab, args, context['session'], context['gui']), ('counter', None, self.session, self.activity_id.value))

    async def test_window_cannot_send_reserved_ops(self):
        status, reason, _, _ = await self.intent('custom_tab_call', module=PROBE, tab='counter', op='gui.closed')
        self.assertEqual((status, reason), ('refused', 'bad_command'))
        status, reason, _, _ = await self.intent('custom_tab_event', module=PROBE, tab='counter', event='boom')
        self.assertEqual((status, reason), ('refused', 'bad_command'))

    async def test_bye_tells_touched_modules_the_window_is_gone(self):
        await self.done('custom_tab_event', module=PROBE, tab='counter', event='opened')
        await self.done('bye')
        self.assertTrue(await self.wait_for(lambda: self.calls('gui.window_gone'), 5))
        self.assertEqual(self.calls('gui.window_gone')[0][3]['session'], self.session)

    async def test_window_without_stream_is_gone_after_the_term(self):
        await self.done('custom_tab_event', module=PROBE, tab='counter', event='opened')
        found, session = self.broadcaster.sessions.try_get(self.session)
        self.broadcaster.detach(session, session.outbox)                 # поток оборвался и не вернулся
        self.state.SETTINGS.stream.window_gone_s = 1
        try:
            self.windows.tick()
            self.assertFalse(self.calls('gui.window_gone'), 'срок ещё не вышел')
            self.assertTrue(await self.wait_for(lambda: (self.windows.tick(), bool(self.calls('gui.window_gone')))[1], 5))
        finally:
            self.state.SETTINGS.stream.window_gone_s = 30


class PlaybackTest(PlaybackCase):
    async def test_answer_switches_the_window_and_frames_come_from_the_module(self):
        self.probe.RECORDINGS['r1'] = self.record(4)
        await self.watch('r1', 1)
        notice = await self.wait_notice('playback', 1)
        self.assertEqual((notice['module'], notice['recording'], notice['position']), (PROBE, 'r1', 1))
        value = await self.done('playback_frames', fresh=True)
        self.assertEqual((value['reset'], len(value['frames']), value['more']), (True, 2, False), 'I и один P')
        self.assertEqual(value['frames'][0], self.probe.RECORDINGS['r1'][0])
        value = await self.done('playback_frames')
        self.assertEqual((value['reset'], value['frames']), (False, []), 'стоим на месте — пусто («жива ли»)')
        await self.watch('r1', 3)
        value = await self.done('playback_frames')
        self.assertEqual((value['reset'], len(value['frames'])), (False, 2), 'вперёд — только недостающие P')
        await self.watch('r1', 0)
        value = await self.done('playback_frames')
        self.assertEqual((value['reset'], len(value['frames'])), (True, 1), 'назад — с I заново')
        self.assertEqual(self.probe.FRAME_CALLS[-1], ('r1', 3, 0), 'курсор держит gui')

    async def test_more_when_frames_do_not_fit(self):
        self.probe.RECORDINGS['r1'] = self.record(3)
        self.probe.FRAMES_PER_ANSWER[0] = 2
        await self.watch('r1', 2)
        first = await self.done('playback_frames', fresh=True)
        second = await self.done('playback_frames')
        self.assertEqual((first['more'], len(first['frames']), second['more'], len(second['frames'])), (True, 2, False, 1))

    async def test_gone_returns_the_window_to_the_live_world(self):
        self.probe.RECORDINGS['r1'] = self.record(2)
        await self.watch('r1', 1)
        await self.done('playback_frames', fresh=True)
        del self.probe.RECORDINGS['r1']
        self.assertEqual(await self.done('playback_frames'), {'gone': True})
        self.assertIsNone(await self.wait_notice('playback', 2), 'окну — живой мир')
        self.assertTrue(await self.wait_for(lambda: self.calls('gui.playback_ended'), 5))
        self.assertEqual(self.calls('gui.playback_ended')[0][2], {'recording': 'r1', 'reason': 'gone'})
        status, reason, _, _ = await self.intent('playback_frames')
        self.assertEqual((status, reason), ('refused', 'no_playback'))

    async def test_module_answer_none_and_leave_button(self):
        self.probe.RECORDINGS['r1'] = self.record(2)
        await self.watch('r1', 0)
        await self.done('custom_tab_call', module=PROBE, tab='counter', op='stop')
        self.assertIsNone(await self.wait_notice('playback', 2))
        self.assertFalse(self.calls('gui.playback_ended'), 'выход по ответу модуля — без события')
        await self.watch('r1', 0)
        await self.done('playback_leave')
        self.assertIsNone(await self.wait_notice('playback', 4))
        self.assertTrue(await self.wait_for(lambda: self.calls('gui.playback_ended'), 5))
        self.assertEqual(self.calls('gui.playback_ended')[0][2]['reason'], 'user')

    async def test_out_of_zone_is_refused(self):
        self.windows.in_zone = lambda: False                          # GUI не главной комнаты (вложенная)
        self.probe.RECORDINGS['r1'] = self.record(2)
        await self.watch('r1', 0)
        self.assertTrue(await self.wait_for(lambda: self.calls('gui.playback_ended'), 5))
        self.assertEqual(self.calls('gui.playback_ended')[0][2]['reason'], 'out_of_zone')
        self.assertEqual(self.notices('playback'), [], 'окно не переключено')

    async def test_window_gone_ends_playback(self):
        self.probe.RECORDINGS['r1'] = self.record(2)
        await self.watch('r1', 0)
        await self.done('bye')
        self.assertTrue(await self.wait_for(lambda: self.calls('gui.window_gone'), 5))
        self.assertEqual(self.calls('gui.playback_ended')[0][2]['reason'], 'window_gone')

    async def test_body_of_the_recording(self):
        self.probe.RECORDINGS['r1'] = self.record(1)
        self.probe.BODIES['tok1'] = bytes(range(256)) * 300
        await self.watch('r1', 0)
        headers = {'X-Token': self.token, 'X-Session': self.session}
        response = await self.request('GET', '/api/playback/body/tok1?hint=image/png', headers)
        self.assertEqual((response.status, bytes(response.body)), (200, self.probe.BODIES['tok1']))
        missing = await self.request('GET', '/api/playback/body/nope', headers)
        self.assertEqual(missing.status, 404)
        anonymous = await self.request('GET', '/api/playback/body/tok1', {'X-Session': self.session})
        self.assertEqual(anonymous.status, 401)


class ZoneTest(PlaybackCase):
    async def test_zone_is_the_main_room_only(self):
        del self.windows.in_zone                                      # настоящее правило
        self.assertFalse(self.windows.in_zone(), 'GUI вложенной комнаты — не вся зона')
        ctx = self.windows._ctx
        ctx.kernel_get_main_room_atomic = lambda: self.gui_room      # GUI старта системы — корень главной комнаты
        try:
            self.assertTrue(self.windows.in_zone(), 'GUI главной комнаты — весь мир')
        finally:
            del ctx.kernel_get_main_room_atomic
