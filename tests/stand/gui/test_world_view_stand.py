# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui: подмена мира окна модулем (решение владельца 30.10).

Все вызовы — от gui к модулю: подменить — ключ `world_view` в ответе вкладки (надпись плашки и кнопку задаёт модуль);
кадры и тела gui тянет у модуля (`gui_world_view_frames`, `gui_world_view_body`); вернуть окно — ответ `gone`. Кадры
пробника — настоящие кадры мира, снятые своим контекстом захвата."""
import asyncio
import gc
import importlib
import threading
import tomllib
from pathlib import Path
from unittest.mock import patch

from kernel.entities.activity import AgentActivityParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.serialization import kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from kernel.serialization.record import Record
from kernel.snapshots.settings import CaptureSettings
from tests.stand.gui.test_viewers_stand import VIEWER_CALL
from tests.base import ROOT
from tests.stand.gui._support import PROBE, as_module
from tests.stand.gui.test_actions_stand import ActionsCase
from tests.stand.gui.test_stream_stand import NOTICE, records


class WorldViewCase(ActionsCase):
    WITH_POSITION_READER = True

    async def asyncSetUp(self):
        with (Path(ROOT) / 'modules_table.toml').open('rb') as table:
            self.TABLE = {**self.TABLE, 'recorder': {'critical': True}, 'basic_tools': tomllib.load(table)['basic_tools']}
        await super().asyncSetUp()
        self.windows = self.server.windows
        # GUI стенда — корень вложенной комнаты (под корнем стенда), не главной: зона первой версии не вся. Правило
        # зоны проверяет ZoneTest; здесь — GUI, чья зона весь мир (как у GUI старта системы).
        self.windows.in_zone = lambda: True

    def notices(self, kind):
        return [r.fields[3] for r in records(bytes(self.stream.body), NOTICE) if r.fields[2] == kind]

    def calls(self, op):
        return [item for item in self.probe.TAB_CALLS if item[1] == op]

    def frames_of(self, count, *, change=None, module_state=True):
        """Кадры пробника: I и `count - 1` P настоящих кадров мира (между кадрами в мире что-то меняется)."""
        with as_module('tester'):
            context = self.kernel.snapshots.kernel_create_capture_context_atomic(
                CaptureSettings(bodies='skip', module_state=module_state))
        frames = []
        try:
            for index in range(count):
                if index:
                    (change or self.agent)()                       # мир изменился — P не пустой
                frame = context.capture_frame() if index == 0 else context.try_capture_p_frame()
                frames.append(bytes(frame.bytes))
                frame.release()
        finally:
            with as_module('tester'):
                self.kernel.snapshots.kernel_release_capture_context_atomic(context)
        return frames

    async def watch(self, source, position):
        return await self.done('custom_tab_call', module=PROBE, tab='counter', op='watch',
                               args={'source': source, 'position': position})

    async def wait_notice(self, kind, count):
        self.assertTrue(await self.wait_for(lambda: len(self.notices(kind)) >= count, 5), f'нет уведомления {kind}')
        return self.notices(kind)[count - 1]


class WorldViewTest(WorldViewCase):
    async def test_archive_cannot_cancel_a_live_generation(self):
        self.probe.SOURCES['r1'] = self.frames_of(1)
        await self.watch('r1', 0)
        await self.wait_notice('world_view', 1)
        reply = await self.intent('stop_generation', activity=self.agent_id.value)
        self.assertEqual(reply[:2], ('refused', 'world_view'))

    async def test_answer_switches_the_window_and_frames_come_from_the_module(self):
        self.probe.SOURCES['r1'] = self.frames_of(4)
        await self.watch('r1', 1)
        notice = await self.wait_notice('world_view', 1)
        self.assertEqual((notice['module'], notice['source'], notice['position']), (PROBE, 'r1', 1))
        value = await self.done('world_view_frames', fresh=True)
        self.assertEqual((value['reset'], len(value['frames']), value['more']), (True, 2, False), 'I и один P')
        self.assertEqual(value['frames'][0], self.probe.SOURCES['r1'][0])
        value = await self.done('world_view_frames')
        self.assertEqual((value['reset'], value['frames']), (False, []), 'стоим на месте — пусто («жива ли»)')
        await self.watch('r1', 3)
        value = await self.done('world_view_frames')
        self.assertEqual((value['reset'], len(value['frames'])), (False, 2), 'вперёд — только недостающие P')
        await self.watch('r1', 0)
        value = await self.done('world_view_frames')
        self.assertEqual((value['reset'], len(value['frames'])), (True, 1), 'назад — с I заново')
        self.assertEqual(self.probe.FRAME_CALLS[-1], ('r1', 3, 0), 'курсор держит gui')

    async def test_more_when_frames_do_not_fit(self):
        self.probe.SOURCES['r1'] = self.frames_of(3)
        self.probe.FRAMES_PER_ANSWER[0] = 2
        await self.watch('r1', 2)
        first = await self.done('world_view_frames', fresh=True)
        second = await self.done('world_view_frames')
        self.assertEqual((first['more'], len(first['frames']), second['more'], len(second['frames'])), (True, 2, False, 1))

    async def test_gone_returns_the_window_to_the_live_world(self):
        self.probe.SOURCES['r1'] = self.frames_of(2)
        await self.watch('r1', 1)
        await self.done('world_view_frames', fresh=True)
        del self.probe.SOURCES['r1']
        self.assertEqual(await self.done('world_view_frames'), {'gone': True})
        self.assertNotIn('module', await self.wait_notice('world_view', 2), 'окну — живой мир')
        self.assertTrue(await self.wait_for(lambda: self.calls('gui.world_view_ended'), 5))
        self.assertEqual(self.calls('gui.world_view_ended')[0][2], {'source': 'r1', 'reason': 'gone'})
        status, reason, _, _ = await self.intent('world_view_frames')
        self.assertEqual((status, reason), ('refused', 'no_world_view'))

    async def test_module_answer_none_and_leave_button(self):
        self.probe.SOURCES['r1'] = self.frames_of(2)
        await self.watch('r1', 0)
        await self.done('custom_tab_call', module=PROBE, tab='counter', op='stop')
        self.assertNotIn('module', await self.wait_notice('world_view', 2))
        self.assertFalse(self.calls('gui.world_view_ended'), 'выход по ответу модуля — без события')
        await self.watch('r1', 0)
        await self.done('world_view_leave')
        self.assertNotIn('module', await self.wait_notice('world_view', 4))
        self.assertTrue(await self.wait_for(lambda: self.calls('gui.world_view_ended'), 5))
        self.assertEqual(self.calls('gui.world_view_ended')[0][2]['reason'], 'user')

    async def test_out_of_zone_is_refused(self):
        self.windows.in_zone = lambda: False                          # GUI не главной комнаты (вложенная)
        self.probe.SOURCES['r1'] = self.frames_of(2)
        await self.watch('r1', 0)
        self.assertTrue(await self.wait_for(lambda: self.calls('gui.world_view_ended'), 5))
        self.assertEqual(self.calls('gui.world_view_ended')[0][2]['reason'], 'out_of_zone')
        self.assertEqual(self.notices('world_view'), [], 'окно не переключено')

    async def test_window_gone_ends_world_view(self):
        self.probe.SOURCES['r1'] = self.frames_of(2)
        await self.watch('r1', 0)
        await self.done('bye')
        self.assertTrue(await self.wait_for(lambda: self.calls('gui.window_gone'), 5))
        self.assertEqual(self.calls('gui.world_view_ended')[0][2]['reason'], 'window_gone')

    async def test_body_of_the_module_world(self):
        self.probe.SOURCES['r1'] = self.frames_of(1)
        self.probe.BODIES['tok1'] = bytes(range(256)) * 300
        await self.watch('r1', 0)
        headers = {'X-Token': self.token, 'X-Session': self.session}
        response = await self.request('GET', '/api/world_view/body/tok1?hint=image/png', headers)
        self.assertEqual((response.status, bytes(response.body)), (200, self.probe.BODIES['tok1']))
        missing = await self.request('GET', '/api/world_view/body/nope', headers)
        self.assertEqual(missing.status, 404)
        anonymous = await self.request('GET', '/api/world_view/body/tok1', {'X-Session': self.session})
        self.assertEqual(anonymous.status, 401)


class OrderTest(WorldViewCase):
    """Ответы и события приходят в порядке готовности, а не отправки: решает состояние и номера (30.10)."""

    # Модуль gui стенд грузит копией: его пакеты — только после загрузки (импорт из репо занял бы имя `modules.gui`)
    def command(self):
        _, session = self.broadcaster.sessions.try_get(self.session)
        return importlib.import_module('modules.gui.server.commands').CommandContext(session, None, 'ru', 0)

    def entry(self):
        return self.windows._control(self.session).view

    async def test_historical_facts_are_lazy_and_work_from_an_old_position_is_discarded(self):
        self.probe.SOURCES['r1'] = self.frames_of(3)
        recorder = importlib.import_module('modules.recorder.state')
        cache = recorder.POSITION_CACHE
        prepare = cache.prepare
        started, release = threading.Event(), threading.Event()

        def delayed(frames, *, progress):
            if not started.is_set():
                started.set()
                if not release.wait(5):
                    raise TimeoutError('стенд не сменил позицию')
            return prepare(frames, progress=progress)

        async def show(position):
            await self.watch('r1', position)
            entry = self.entry()
            await self.done('world_view_frames', revision=entry.revision)
            proof = {'revision': entry.revision, 'intent': entry.intent}
            await self.done('world_view_shown', **proof)
            return proof

        with patch.object(cache, 'prepare', side_effect=delayed) as prepare_call:
            first = await show(1)
            prepare_call.assert_not_called()
            old = asyncio.create_task(self.intent('message_targets', world_view_shown=first))
            try:
                self.assertTrue(await self.wait_for(started.is_set, 3))
                await show(0)
                await show(2)
                latest = await show(0)
            finally:
                release.set()
                answer = await old
            self.assertEqual(answer[:2], ('refused', 'stale_world_view'))
            value = await self.done('message_targets', world_view_shown=latest)
            self.assertIn(self.agent_id.value, value['rights'])

    async def test_message_targets_use_the_confirmed_view_of_the_requesting_window(self):
        self.probe.SOURCES['r1'] = self.frames_of(2, module_state=False)
        live_session = self.hello_of(await self.open_stream())['session']
        await self.watch('r1', 0)
        entry = self.entry()
        proof = {'revision': entry.revision, 'intent': entry.intent}
        args = {'activities': [self.agent_id.value]}
        self.assertEqual((await self.intent('message_targets', **args))[:2], ('refused', 'stale_world_view'))
        self.assertEqual((await self.intent('message_targets', world_view_shown=proof, **args))[:2],
                         ('refused', 'stale_world_view'))
        await self.done('world_view_frames', fresh=True, revision=entry.revision)
        await self.done('world_view_shown', **proof)
        self.assertEqual((await self.intent('message_targets', world_view_shown=proof, **args))[:2],
                         ('refused', 'unavailable'))
        await self.watch('r1', 1)
        self.assertEqual((await self.intent('message_targets', world_view_shown=proof, **args))[:2],
                         ('refused', 'stale_world_view'))
        self.session = live_session
        self.assertIn(self.agent_id.value, (await self.done('message_targets', **args))['rights'])
        self.assertEqual((await self.intent('message_targets', world_view_shown=proof, **args))[:2],
                         ('refused', 'stale_world_view'))

    async def test_message_targets_follow_recorded_rights_across_windows_and_seeks(self):
        sender = self.agent_id
        peer = self.agent()
        def grant(tool, recipient):
            text = (f'tool: {tool}\narguments:\n  target_activity_id:\n    constraint: |\n'
                    f'      assert: str.starts_with\n      prefix: "{recipient.value}"\n')
            message = Message((TextChunk(text),), author=self.activity_id)
            message.meta.set(AREA_GLOBAL, 'type', 'tool')
            self.kernel.activities.kernel_add_message_atomic(sender, message)
            return message.id

        with as_module('tester'):
            room = self.kernel.activities.kernel_create_agent_room_atomic(sender, AgentActivityParams())
            cross = self.kernel.activities.kernel_get_activity_info_atomic(room).root_activity_id
            grant('send_message_interroom', cross)
            right = grant('send_message', peer)

        def revoke():
            with as_module('tester'):
                self.kernel.activities.kernel_remove_message_atomic(sender, right)

        self.probe.SOURCES['r1'] = self.frames_of(2, change=revoke)
        with as_module('tester'):
            self.kernel.activities.kernel_delete_room_long_atomic(room)
        first_session = self.session
        second_session = self.hello_of(await self.open_stream())['session']
        live_session = self.hello_of(await self.open_stream())['session']
        args = {'activities': [sender.value]}

        async def show(position, *, fresh=False):
            await self.watch('r1', position)
            entry = self.entry()
            await self.done('world_view_frames', fresh=fresh, revision=entry.revision)
            proof = {'revision': entry.revision, 'intent': entry.intent}
            await self.done('world_view_shown', **proof)
            return proof

        async def targets(proof):
            value = await self.done('message_targets', world_view_shown=proof, **args)
            rights = value['rights'][sender.value]
            self.assertEqual(rights['cross'], [cross.value], 'включён адресат из комнаты, оставшейся только в записи')
            return rights['targets']

        first = await show(0, fresh=True)
        self.assertIn(peer.value, await targets(first))
        self.session = second_session
        second = await show(1, fresh=True)
        self.assertNotIn(peer.value, await targets(second))
        self.session = live_session
        live = await self.done('message_targets', **args)
        self.assertNotIn(peer.value, live['rights'][sender.value]['targets'])
        self.assertEqual(live['rights'][sender.value]['cross'], [])
        self.session = first_session
        self.assertIn(peer.value, await targets(first))
        self.assertNotIn(peer.value, await targets(await show(1)))
        self.assertIn(peer.value, await targets(await show(0)))

    async def test_archive_attachment_uses_the_confirmed_window_and_recorded_body(self):
        data = b'PRB1' + bytes(range(256)) * 400
        with as_module('tester'):
            chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint='text/x-probe')
        message_id = self.say(self.agent_id, 'recorded attachment', chunk)
        with as_module('tester'):
            message = self.kernel.activities.kernel_get_message_atomic(self.agent_id, message_id)
            payload = message.chunks_non_atomic()[-1]
        with as_module('tester'):
            payload.meta.set(AREA_GLOBAL, 'archive-marker', 7)
        chunk_id = payload.id.value
        token = str(payload.body_token[1])
        self.probe.SOURCES['attachment'] = self.frames_of(1)
        self.probe.BODIES[token] = data
        with as_module('tester'):
            self.kernel.activities.kernel_remove_message_atomic(self.agent_id, message_id)
        del message, chunk, payload
        gc.collect()
        await self.watch('attachment', 0)
        entry = self.entry()
        source = f'archive:{entry.revision}:{entry.intent}:{chunk_id}'
        await self.done('world_view_frames', fresh=True)
        self.assertEqual((await self.intent('content_detect', source=source, ticket='early'))[:2],
                         ('refused', 'not_found'))
        proof = {'revision': entry.revision, 'intent': entry.intent}
        await self.done('world_view_shown', **proof)
        detected = await self.done('content_detect', source=source, ticket='recorded')
        self.assertEqual(detected['size'], len(data))
        lease = await self.done('content_preview_begin', source=source)
        headers = {'X-Token': self.token, 'X-Session': self.session, 'X-Preview': lease['token']}
        call = Record(VIEWER_CALL, (1, 7, source, 'gui.body', {}))
        response = await self.request('POST', f'/api/viewer/{PROBE}.probe_view/call', headers,
                                      kernel_serialize_non_atomic((call,)))
        self.assertEqual((response.status, response.body), (200, data))
        for op, expected in (('chunk', {'same': True, 'size': len(data)}), ('meta', {'meta': {'archive-marker': 7}})):
            call = Record(VIEWER_CALL, (1, 7, source, op, {}))
            response = await self.request('POST', f'/api/viewer/{PROBE}.fn_view/call', headers,
                                          kernel_serialize_non_atomic((call,)))
            self.assertEqual(response.status, 200)
            self.assertEqual(kernel_deserialize_non_atomic(response.body)[0][0].fields[2], expected)
        path = f"/api/world_view/body/{token}?revision={proof['revision']}&intent={proof['intent']}"
        download = await self.request('GET', path, headers)
        self.assertEqual((download.status, download.body), (200, data))
        await self.watch('attachment', 0)
        next_entry = self.entry()
        await self.done('world_view_frames', fresh=True)
        await self.done('world_view_shown', revision=next_entry.revision, intent=next_entry.intent)
        self.assertEqual((await self.intent('content_preview_begin', source=source))[:2], ('refused', 'not_found'))
        authorized = f'archive:{next_entry.revision}:{next_entry.intent}:{chunk_id}'
        self.assertEqual((await self.done('content_detect', source=authorized, ticket='next'))['size'], len(data))
        first_session = self.session
        self.session = self.hello_of(await self.open_stream())['session']
        self.assertEqual((await self.intent('content_detect', source=authorized, ticket='other'))[:2],
                         ('refused', 'not_found'))
        self.session = first_session
        await self.done('world_view_leave')
        self.assertEqual((await self.intent('content_preview_begin', source=source))[:2], ('refused', 'not_found'))

    async def test_shown_requires_complete_current_revision(self):
        self.probe.SOURCES['r1'] = self.frames_of(3)
        await self.done('custom_tab_call', module=PROBE, tab='counter', op='watch',
                        args={'source': 'r1', 'position': 1}, world_view_intent=10)
        proof = {'revision': self.entry().revision, 'intent': 10}
        status, reason, _, _ = await self.intent('world_view_shown', **proof)
        self.assertEqual((status, reason), ('refused', 'stale_world_view'), 'не загружена цепочка')
        await self.done('world_view_frames', fresh=True, revision=proof['revision'])
        await self.done('world_view_shown', **proof)
        self.assertTrue(self.entry().shown)
        self.assertEqual(self.windows.shown_context(self.command(), proof, PROBE)['position'], 1)
        await self.watch('r1', 2)
        status, reason, _, _ = await self.intent('world_view_shown', **proof)
        self.assertEqual((status, reason), ('refused', 'stale_world_view'), 'старый ack не включает новую цель')

    async def test_pending_new_intent_rejects_old_module_answer(self):
        self.probe.SOURCES['r1'] = self.frames_of(2)
        old = self.windows.ticket(self.session, 10)
        self.windows.ticket(self.session, 11)  # ответ ещё не пришёл
        self.windows.apply_answer(PROBE, 'counter', {'world_view': {'source': 'r1', 'position': 0}}, self.command(), old, 10)
        self.assertIsNone(self.entry())

    async def test_older_leave_and_gone_do_not_cancel_new_intent(self):
        self.probe.SOURCES['r1'] = self.frames_of(2)
        await self.done('custom_tab_call', module=PROBE, tab='counter', op='watch',
                        args={'source': 'r1', 'position': 0}, world_view_intent=10)
        old = self.entry()
        await self.done('world_view_leave', intent=9)
        self.assertIs(self.entry(), old)
        self.windows.ticket(self.session, 11)
        self.windows._end(self.command().session, old, 'gone', self.windows._contracts.context(self.command()))
        self.assertIs(self.entry(), old, 'gone старой цели не отменяет уже поступившее намерение')
        await self.done('world_view_leave', intent=12)
        self.assertIsNone(self.entry())

    async def test_close_reopen_same_source_rejects_old_frame_result(self):
        self.probe.SOURCES['r1'] = self.frames_of(4)
        await self.watch('r1', 1)
        original, changed = self.windows._contracts.call, []

        async def call(module, name, *args, **kwargs):
            answer = await original(module, name, *args, **kwargs)
            if name == 'gui_world_view_frames' and not changed:
                changed.append(True)
                await self.done('world_view_leave')
                await self.watch('r1', 3)
            return answer
        self.windows._contracts.call = call
        try:
            answer = await self.done('world_view_frames', fresh=True)
        finally:
            self.windows._contracts.call = original
        self.assertTrue(answer['stale'])
        self.assertIsNone(self.entry().cursor)
        next_answer = await self.done('world_view_frames', fresh=True)
        self.assertEqual(len(next_answer['frames']), 4)

    async def test_late_answer_does_not_override_a_newer_one(self):
        self.probe.SOURCES['r1'] = self.frames_of(3)
        old = self.windows.ticket(self.session)                       # вызов «сдвинь на 0» начат первым
        await self.watch('r1', 2)                                     # а этот — позже и ответил раньше
        self.windows.apply_answer(PROBE, 'counter', {'world_view': {'source': 'r1', 'position': 0}}, self.command(), old)
        self.assertEqual(self.entry().position, 2, 'поздний ответ старого вызова не применён')

    async def test_older_seek_does_not_reach_the_module(self):
        self.probe.SOURCES['r1'] = self.frames_of(2)
        args = {'module': PROBE, 'tab': 'counter', 'op': 'watch'}
        await self.done('custom_tab_call', **args, world_view_intent=2, args={'source': 'r1', 'position': 1})
        before = len(self.calls('watch'))
        reply = await self.intent('custom_tab_call', **args, world_view_intent=1, args={'source': 'r1', 'position': 0})
        self.assertEqual(reply[:2], ('refused', 'stale_world_view'))
        self.assertEqual(len(self.calls('watch')), before)
        self.assertEqual(self.entry().position, 1)

    async def test_late_answer_after_leave_does_not_return_the_window(self):
        self.probe.SOURCES['r1'] = self.frames_of(2)
        await self.watch('r1', 0)
        seek = self.windows.ticket(self.session)                      # «сдвинь» в пути…
        await self.done('world_view_leave')                             # …а человек нажал «К живому миру»
        self.windows.apply_answer(PROBE, 'counter', {'world_view': {'source': 'r1', 'position': 1}}, self.command(), seek)
        self.assertIsNone(self.entry(), 'окно осталось в живом мире')

    async def test_shift_during_frames_rejects_the_old_cursor(self):
        """Отброшенные байты не продвигают курсор новой цели; клиент начинает с I."""
        self.probe.SOURCES['r1'] = self.frames_of(4)
        await self.watch('r1', 1)
        original, shifted = self.windows._contracts.call, []

        async def call(module, name, *args, **kwargs):
            answer = await original(module, name, *args, **kwargs)
            if name == 'gui_world_view_frames' and not shifted:
                shifted.append(True)
                await self.watch('r1', 3)                       # сдвиг, пока ответ ещё не вернулся окну
            return answer
        self.windows._contracts.call = call
        try:
            first = await self.done('world_view_frames', fresh=True)
            self.assertTrue(first['stale'])
            second = await self.done('world_view_frames')
        finally:
            self.windows._contracts.call = original
        self.assertEqual(self.probe.FRAME_CALLS[-1], ('r1', None, 3), 'отброшенная порция не продвинула курсор')
        self.assertEqual((second['reset'], len(second['frames'])), (True, 4), 'новая цель целиком с I')

    async def test_stale_gone_does_not_end_the_new_source(self):
        self.probe.SOURCES['r1'] = self.frames_of(2)
        self.probe.SOURCES['r2'] = self.frames_of(2)
        await self.watch('r1', 0)
        old = self.entry()
        await self.watch('r2', 0)
        before = len(self.notices('world_view'))
        self.windows._end(self.command().session, old, 'gone', self.windows._contracts.context(self.command()))
        self.assertEqual(self.entry().source, 'r2', 'окно показывает новый источник')
        self.assertEqual(len(self.notices('world_view')), before, 'окну ничего не послано')

    async def test_resumed_stream_gets_lost_results_and_world_view_again(self):
        self.probe.SOURCES['r1'] = self.frames_of(2)
        await self.watch('r1', 1)
        await self.wait_notice('world_view', 1)
        _, session = self.broadcaster.sessions.try_get(self.session)
        position = self.broadcaster.position
        self.broadcaster.detach(session, session.outbox)                  # поток оборвался
        channel = importlib.import_module('modules.gui.server.channel')
        self.broadcaster.send_result(session, 77, channel.notice(None, 'command_result', {
            'request': 77, 'status': 'done', 'reason': None, 'text': '', 'value': None}))
        again = await self.open_stream(f'?session={self.session}&from={position}')
        kinds = lambda: [(r.fields[2], r.fields[3]) for r in records(bytes(again.body), NOTICE)]
        self.assertTrue(await self.wait_for(lambda: any(k == 'command_result' for k, _ in kinds()), 5),
                        'итог команды, отправленный без потока, пришёл после подключения')
        self.assertIn(77, [v['request'] for k, v in kinds() if k == 'command_result'])
        shown = [v for k, v in kinds() if k == 'world_view']
        self.assertTrue(shown and shown[-1]['source'] == 'r1', 'окну заново — что оно показывает')


class ZoneTest(WorldViewCase):
    async def test_zone_is_the_main_room_only(self):
        del self.windows.in_zone                                      # настоящее правило
        self.assertFalse(self.windows.in_zone(), 'GUI вложенной комнаты — не вся зона')
        ctx = self.windows._ctx
        ctx.kernel_get_main_room_atomic = lambda: self.gui_room      # GUI старта системы — корень главной комнаты
        try:
            self.assertTrue(self.windows.in_zone(), 'GUI главной комнаты — весь мир')
        finally:
            del ctx.kernel_get_main_room_atomic
