# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui, этап Э5 (ТЗ gui §9.3–§9.4, §17): команды-тулы на настоящей трассе — распознаватель, пересылка,
базовые тулы. Права GUI-активности при старте; печать вызова лентой GUI; итог — `command_result`; отказ
распознавателя; неопознанный вызов; выбор тула пары по `[actions]`; цепочка палитры с `"$N"`; «Попросить закончить»
через контекст действия; ротация хвоста ленты; команда на паузе мира."""
import asyncio
import importlib

from kernel.entities.meta import AREA_GLOBAL
from tests.stand.gui._support import MODULE, PROBE, as_module
from tests.stand.gui.test_contributions_stand import ContributionsCase
from tests.stand.gui.test_stream_stand import NOTICE, records


class ActionsCase(ContributionsCase):
    #: GUI — корень своей комнаты (как у старта системы): права по `room_root` — сильные.
    GUI_ROOT = True

    def results(self):
        # Как браузер, читаем только новые порции. Разбор всех предыдущих полных форм при каждом опросе
        # иначе сам занимает целый квант ожидания и не отдаёт цикл задаче команды.
        if getattr(self, '_result_stream', None) is not self.stream:
            self._result_stream = self.stream
            self._result_offset = 0
            self._results = {}
        tail = bytes(self.stream.body[self._result_offset:])
        self._result_offset += len(tail)
        for record in records(tail, NOTICE):
            if record.fields[2] == 'command_result':
                value = record.fields[3]
                self._results[value['request']] = value
        return self._results

    async def result_of(self, name, /, **args):
        """Команда-тул → `accepted` сразу → итог уведомлением (такты гонит тест)."""
        status, reason, text, value = await self.intent(name, **args)
        self.assertEqual((status, reason), ('accepted', None), text)
        request = self.counter
        for _ in range(200):
            await self.broadcaster.tick()
            if request in self.results():
                return self.results()[request]
            await self.wait_for(lambda: request in self.results(), 0.02)
        self.fail(f'итога команды {name} нет')

    def gui_feed(self):
        return self.kernel.activities.kernel_get_feed_snapshot_non_atomic(self.activity_id).messages

    def calls(self):
        """Сообщения-вызовы GUI-активности: её авторства, текстом эталонного вызова."""
        return [message for message in self.gui_feed() if message.author == self.activity_id
                and message.chunks and getattr(message.chunks[0], 'text', '').startswith('tool: ')]

    def texts_of(self, activity_id):
        return self.texts(self.kernel, activity_id)

    @staticmethod
    def meta(message):
        return {key.name: value for key, value in message.meta}


class RightsTest(ActionsCase):
    async def test_rights_printed_for_registered_own_tools(self):
        rights = [message for message in self.gui_feed() if self.meta(message).get('type') == 'tool']
        heads = sorted(message.chunks[0].text.split('\n')[0] for message in rights)
        self.assertEqual(heads, ['tool: assign_role_interroom', 'tool: block_tools_interroom', 'tool: cancel_wait',
                                 'tool: change_language', 'tool: create_agent', 'tool: delete_message',
                                 'tool: delete_message_interroom', 'tool: edit_message', 'tool: edit_message_interroom',
                                 'tool: read_settings',
                                 'tool: revoke_role_interroom', 'tool: send_message', 'tool: send_message_interroom',
                                 'tool: send_to_all', 'tool: send_to_all_interroom', 'tool: unblock_tools_interroom',
                                 'tool: write_secret_setting', 'tool: write_settings'],
                         'свои тулы GUI ([rights].tools; create_agent — тул модуля ролей), тулы настроек — из '
                         '.gui/rights базовых тулов (решения архитектора 27.10), межкомнатные тулы ролей — из '
                         '.gui/rights ролей (письмо сессии ролей 27.10)')
        emitter = self.kernel.activities.kernel_get_activity_info_atomic(self.activity_id).emitter_id
        self.assertTrue(all(message.author == emitter != self.activity_id for message in rights),
                        'автор права — эмиттер GUI (у корня комнаты — сама комната), не получательница')
        # Права строит настоящий модуль ролей (`roles_build_rights`), в ленту их кладёт gui — автор выше проверен.

    async def test_grant_waits_for_the_gui_scan(self):
        """GUI, поднятая стартом системы, выдаёт себе права раньше, чем кончился скан `.gui`: права модулей из
        `.gui/rights` она обязана дождаться, а не потерять (найдено вживую 27.10: у GUI старта не было прав модулей)."""
        rights = importlib.import_module('modules.gui.server.rights')
        before = len([message for message in self.gui_feed() if self.meta(message).get('type') == 'tool'])
        found = self.state.CONTRIBUTIONS
        self.state.CONTRIBUTIONS = None
        self.state.SCANNED.clear()
        try:
            granting = asyncio.ensure_future(rights.grant(self.state.CTX, self.activity_id))
            await asyncio.sleep(0.2)
            self.assertFalse(granting.done(), 'права выданы до конца скана — права модулей потеряны')
            self.state.CONTRIBUTIONS = found
            self.state.SCANNED.set()
            self.assertEqual(await asyncio.wait_for(granting, 10), before,
                             'после скана — все права: свои и из .gui/rights модулей')
        finally:
            self.state.CONTRIBUTIONS = found
            self.state.SCANNED.set()

    async def test_strength_follows_position_in_the_room(self):
        rights = [message for message in self.gui_feed() if self.meta(message).get('type') == 'tool']
        root = self.kernel.activities.kernel_get_activity_info_atomic(self.activity_id).is_root
        self.assertEqual(any(self.meta(message).get('extended_tool') for message in rights), not root,
                         'room_root: корень комнаты — сильные, иначе — слабые')


class NestedGuiTest(ActionsCase):
    #: GUI, поднятая агентом (не корень комнаты): права слабые — без сильного права выше они не работают.
    GUI_ROOT = False

    async def test_weak_rights_without_a_strong_one_above_refuse(self):
        rights = [message for message in self.gui_feed() if self.meta(message).get('type') == 'tool']
        self.assertTrue(rights and all(self.meta(message).get('extended_tool') for message in rights))
        result = await self.result_of('send_message', activity=self.agent_id.value,
                                      chunks=[{'kind': 'text', 'text': 'не пройдёт'}])
        self.assertEqual((result['status'], result['reason']), ('refused', 'denied'), result)
        self.assertEqual(self.calls()[-1].chunks[0].text.split('\n')[0], 'tool: send_message',
                         'не корень комнаты — обычный тул пары, не межкомнатный')


class SendMessageTest(ActionsCase):
    def assert_human_message(self, text):
        message = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(self.agent_id).messages[-1]
        self.assertEqual(message.author, self.activity_id)
        self.assertEqual(tuple(chunk.text for chunk in message.chunks), (text,))
        self.assertIs(self.meta(message).get('inference.hide_from'), True)

    async def test_message_reaches_the_agent_through_the_interroom_tool(self):
        result = await self.result_of('send_message', activity=self.agent_id.value,
                                      chunks=[{'kind': 'text', 'text': 'привет от человека'}])
        self.assertEqual((result['status'], result['reason']), ('done', None), result)
        self.assert_human_message('привет от человека')
        self.assertEqual(self.calls()[-1].chunks[0].text.split('\n')[0], 'tool: send_message_interroom')

    async def test_plain_tool_cannot_reach_another_room(self):
        self.state.SETTINGS.actions.send_message = 'plain'
        try:
            other_room, _ = self.room(self.kernel)
            from kernel.entities.activity import AgentActivityParams
            with as_module('tester'):
                stranger = self.kernel.activities.kernel_create_agent_activity_atomic(other_room, AgentActivityParams())
            result = await self.result_of('send_message', activity=self.agent_id.value,
                                          chunks=[{'kind': 'text', 'text': 'по-простому'}])
            self.assertEqual(result['status'], 'done', result)
            self.assertEqual(self.calls()[-1].chunks[0].text.split('\n')[0], 'tool: send_message')
            self.assert_human_message('по-простому')
            self.assertEqual((await self.intent('send_message', activity=stranger.value,
                                                chunks=[{'kind': 'text', 'text': 'x'}]))[:2], ('refused', 'out_of_zone'))
        finally:
            self.state.SETTINGS.actions.send_message = 'interroom'

    async def test_empty_message_and_unknown_upload(self):
        self.assertEqual((await self.intent('send_message', activity=self.agent_id.value, chunks=[]))[:2],
                         ('refused', 'empty_message'))
        self.assertEqual((await self.intent('send_message', activity=self.agent_id.value,
                                            chunks=[{'kind': 'upload', 'upload': 'u1'}]))[:2],
                         ('refused', 'upload_missing'))

    async def test_without_right_the_recognizer_refuses(self):
        for message in self.gui_feed():
            if self.meta(message).get('type') == 'tool':
                with as_module('tester'):
                    self.kernel.activities.kernel_remove_message_atomic(self.activity_id, message.id)
        result = await self.result_of('send_message', activity=self.agent_id.value,
                                      chunks=[{'kind': 'text', 'text': 'нельзя'}])
        self.assertEqual((result['status'], result['reason']), ('refused', 'denied'), result)
        self.assertNotIn('нельзя', self.texts_of(self.agent_id))

    async def test_create_agent_by_own_right(self):
        result = await self.result_of('create_agent', task='что-нибудь')
        self.assertEqual((result['status'], result['reason']), ('done', None),
                         'create_agent — свой тул GUI ([rights].tools, решение архитектора 27.10): право есть')

    async def test_unknown_tool_is_unrecognized(self):
        outcome = await self.server.calls.run('no_such_tool', (('x', '1'),))
        self.assertEqual((outcome.status, outcome.reason), ('refused', 'unrecognized'))


class TailTest(ActionsCase):
    async def test_feed_keeps_only_the_tail_of_pairs(self):
        self.state.SETTINGS.feed.keep_last = 1
        try:
            for index in range(3):
                result = await self.result_of('send_message', activity=self.agent_id.value,
                                              chunks=[{'kind': 'text', 'text': f'n{index}'}])
                self.assertEqual(result['status'], 'done')
        finally:
            self.state.SETTINGS.feed.keep_last = 200
        calls = self.calls()
        self.assertEqual(len(calls), 1, 'одна пара «вызов + ответ» в хвосте')
        self.assertIn('n2', calls[0].chunks[0].text)


class ChainAndMenuTest(ActionsCase):
    async def test_palette_drop_prints_calls_and_stops_on_missing_born(self):
        result = await self.result_of('palette_drop', module=PROBE, palette='probe', item='say',
                                      activity=self.agent_id.value)
        self.assertEqual(result['status'], 'done', result)
        self.assertIn('dropped say', self.bodies(self.kernel, self.agent_id))
        result = await self.result_of('palette_drop', module=PROBE, palette='probe', item='chain',
                                      activity=self.agent_id.value)
        self.assertEqual((result['status'], result['reason'], result['text']), ('refused', 'no_target', '$1'))
        result = await self.result_of('palette_drop', module=PROBE, palette='probe', item='nope',
                                      activity=self.agent_id.value)
        self.assertEqual((result['status'], result['text']), ('refused', 'probe says no'))

    async def test_ask_finish_writes_to_the_agent(self):
        value = await self.done('activity_menu_click', activity=self.agent_id.value, module=MODULE, item='ask_finish')
        self.assertEqual(value, {'error': None})
        self.assertTrue(any('заверши' in text or 'wrap up' in text for text in self.texts_of(self.agent_id)))

    async def test_change_language_answers_and_announces(self):
        result = await self.result_of('change_language', language='en')
        self.assertEqual(result['status'], 'done', result)
        await self.broadcaster.tick()
        ok = await self.wait_for(lambda: any(r.fields[2] == 'system' for r in records(bytes(self.stream.body), NOTICE)))
        self.assertTrue(ok)
        self.assertEqual((await self.intent('change_language', language='xx'))[:2], ('refused', 'language_unsupported'))


class PauseTest(ActionsCase):
    async def test_command_on_pause_is_accepted_and_finishes_after_resume(self):
        self.kernel.globals.kernel_pause_world_atomic()
        resumed = False
        try:
            status, reason, _, _ = await self.intent('send_message', activity=self.agent_id.value,
                                                     chunks=[{'kind': 'text', 'text': 'после паузы'}])
            self.assertEqual(status, 'accepted')
            for _ in range(5):
                await self.broadcaster.tick()
            self.assertNotIn(self.counter, self.results(), 'на паузе тул не исполняется')
            self.kernel.globals.kernel_resume_world_atomic()
            resumed = True
            request = self.counter
            for _ in range(200):
                await self.broadcaster.tick()
                if request in self.results():
                    break
                await self.wait_for(lambda: request in self.results(), 0.02)
            self.assertEqual(self.results()[request]['status'], 'done')
        finally:
            if not resumed:
                self.kernel.globals.kernel_resume_world_atomic()
