# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui: события вкладки и окна (решения владельца 30.10).

Все вызовы — от gui к модулю: события — служебными `op` `gui.*` функции вкладки; окно ушло (`bye` или нет потока
дольше срока) — `gui.window_gone` модулям, чья вкладка в нём открывалась."""
import importlib

from tests.stand.gui._support import PROBE
from tests.stand.gui.test_actions_stand import ActionsCase
from tests.stand.gui.test_stream_stand import NOTICE, records


class WindowsCase(ActionsCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.windows = self.server.windows

    def calls(self, op):
        return [item for item in self.probe.TAB_CALLS if item[1] == op]


class TabEventsTest(WindowsCase):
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


class OrderTest(WindowsCase):
    """События и итоги приходят в порядке готовности, а не отправки: решают номера (30.10)."""

    async def test_tab_event_older_than_the_last_is_dropped(self):
        # «закрыли» (номер 2) обогнал «открыли» (номер 1): у модуля вкладка закрыта, а не открыта навсегда
        await self.done('custom_tab_event', module=PROBE, tab='counter', event='closed', seq=2)
        await self.done('custom_tab_event', module=PROBE, tab='counter', event='opened', seq=1)
        self.assertTrue(await self.wait_for(lambda: self.calls('gui.closed'), 5))
        await self.done('custom_tab_event', module=PROBE, tab='counter', event='shown', seq=3)
        self.assertTrue(await self.wait_for(lambda: self.calls('gui.shown'), 5))
        self.assertEqual([item[1] for item in self.probe.TAB_CALLS], ['gui.closed', 'gui.shown'])

    async def test_resumed_stream_gets_lost_results(self):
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
