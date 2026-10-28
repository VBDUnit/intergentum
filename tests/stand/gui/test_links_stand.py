# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui, этап Э7 (ТЗ gui §12, §17): импульсы и ожидания на настоящих базовых тулах — импульс по адресату
из аргументов (и родителю — `send_message`: тулы «написать родителю» сняты, решение архитектора 27.10), ожидание началось и кончилось, `waits` при подключении,
чужая зона молчит, память заново после обхода живых; адресаты по правам, возможности окна, «права изменились»,
«написать всем»."""
from kernel.entities.activity import AgentActivityParams, ToolLaunchParams
from tests._support.frames import as_activity
from tests.stand.gui._support import as_module
from tests.stand.gui.test_stream_stand import NOTICE, StreamCase, records


class LinksCase(StreamCase):
    GUI_ROOT = True

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.stream = await self.open_stream()
        self.a = self.agent()
        self.b = self.agent()

    def launch(self, emitter_id, name, arguments):
        with as_module('tester'):
            return self.kernel.activities.kernel_create_tool_activity_atomic(emitter_id, ToolLaunchParams(name, arguments))

    def child_of(self, emitter_id):
        with as_activity('tester', emitter_id, self.room_id):
            return self.kernel.activities.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams())

    def notices(self, kind, exchange=None):
        exchange = exchange or self.stream
        return [r.fields[3] for r in records(bytes(exchange.body), NOTICE) if r.fields[2] == kind]

    async def until(self, predicate):
        for _ in range(200):
            await self.broadcaster.tick()
            if predicate():
                return True
            await self.wait_for(predicate, 0.02)
        return False


class PulseTest(LinksCase):
    async def test_message_with_target_pulses_at_birth(self):
        self.launch(self.a, 'send_message', (('target_activity_id', self.b.value), ('text', 'hi')))
        expected = {'from': self.a.value, 'to': self.b.value, 'tool': 'send_message'}
        self.assertTrue(await self.until(lambda: expected in self.notices('pulse')), self.notices('pulse'))

    async def test_message_to_parent_pulses_like_any_message(self):
        child = self.child_of(self.a)
        tool = self.launch(child, 'send_message', (('target_activity_id', self.a.value), ('text', 'report')))
        await self.wait_gone(self.kernel, tool)
        expected = {'from': child.value, 'to': self.a.value, 'tool': 'send_message'}
        self.assertTrue(await self.until(lambda: expected in self.notices('pulse')), self.notices('pulse'))
        count = len(self.notices('pulse'))
        other_room, other_root = self.room(self.kernel)
        refused = self.launch(child, 'send_message', (('target_activity_id', other_root.value), ('text', 'x')))
        await self.wait_gone(self.kernel, refused)
        for _ in range(5):
            await self.broadcaster.tick()
        pulses = [p for p in self.notices('pulse') if p.get('to') == other_root.value]
        self.assertEqual(pulses, [], 'отказ (вне комнаты) — без импульса к адресату')
        self.assertGreaterEqual(len(self.notices('pulse')), count)

    async def test_other_zone_is_silent(self):
        other_room, _ = self.room(self.kernel)
        with as_module('tester'):
            x = self.kernel.activities.kernel_create_agent_activity_atomic(other_room, AgentActivityParams())
            y = self.kernel.activities.kernel_create_agent_activity_atomic(other_room, AgentActivityParams())
        self.launch(x, 'send_message', (('target_activity_id', y.value), ('text', 'hi')))
        self.launch(self.a, 'send_message', (('target_activity_id', self.b.value), ('text', 'marker')))
        self.assertTrue(await self.until(lambda: any(p['from'] == self.a.value for p in self.notices('pulse'))))
        self.assertFalse([p for p in self.notices('pulse') if p['from'] == x.value])

    async def test_non_link_tools_say_nothing(self):
        tool = self.launch(self.a, 'send_to_all', (('text', 'all'),))
        await self.wait_gone(self.kernel, tool)
        for _ in range(5):
            await self.broadcaster.tick()
        self.assertEqual(self.notices('pulse'), [])


class WaitTest(LinksCase):
    async def test_wait_on_off_and_waits_for_a_new_window(self):
        waiter = self.launch(self.a, 'wait_agent', (('target_activity_id', self.b.value),))
        on = {'tool': 'wait_agent', 'from': self.a.value, 'target': self.b.value, 'on': True}
        self.assertTrue(await self.until(lambda: on in self.notices('wait')), self.notices('wait'))
        fresh = await self.open_stream()
        listed = {'tool': 'wait_agent', 'from': self.a.value, 'target': self.b.value}
        self.assertTrue(await self.wait_for(lambda: self.notices('waits', fresh)))
        self.assertEqual(self.notices('waits', fresh)[0], {'list': [listed]})
        with as_module('tester'):
            self.kernel.activities.kernel_delete_activity_atomic(waiter)
        off = dict(on, on=False)
        self.assertTrue(await self.until(lambda: off in self.notices('wait')), self.notices('wait'))
        self.assertEqual(self.state.LINKS.waits_of(self.server), [])

    async def test_memory_is_rebuilt_from_live_tools(self):
        self.launch(self.a, 'wait_agent', (('target_activity_id', self.b.value),))
        self.assertTrue(await self.until(lambda: self.state.LINKS.waits_of(self.server)))
        self.state.LINKS.rebuild()
        self.assertEqual(self.state.LINKS.waits_of(self.server),
                         [{'tool': 'wait_agent', 'from': self.a.value, 'target': self.b.value}])


class ReachCase(LinksCase):
    def grant(self, activity_id, tool, arguments):
        """Сильное право «можно всё» по перечисленным аргументам — сообщением в ленту (автор — не получательница)."""
        from kernel.entities.chunks import TextChunk
        from kernel.entities.message import Message
        from kernel.entities.meta import AREA_GLOBAL
        lines = [f'tool: {tool}', 'arguments:']
        for name in arguments:
            lines += [f'  {name}:', '    constraint: |', '      assert: const.true']
        message = Message((TextChunk('\n'.join(lines) + '\n'),), author=self.activity_id)
        message.meta.set(AREA_GLOBAL, 'type', 'tool')
        with as_module('tester'):
            self.kernel.activities.kernel_add_message_atomic(activity_id, message)

    async def intent(self, name, /, **args):
        from tests.stand.gui.test_commands_stand import command, reply_of
        session = self.hello_of(self.stream)['session']
        self.counter = getattr(self, 'counter', 0) + 1
        response = await self.request('POST', '/api/command', {'X-Token': self.token, 'X-Session': session},
                                      command(self.counter, name, args))
        _, status, reason, text, value = reply_of(response)
        return status, reason, text, value


class TargetsTest(ReachCase):
    async def test_reach_follows_rights_of_the_sender(self):
        self.grant(self.a, 'send_message', ('target_activity_id', 'text', 'chunks'))
        status, reason, _, value = await self.intent('message_reach', **{'from': self.a.value})
        self.assertEqual((status, reason), ('done', None))
        self.assertIn(self.b.value, value['targets'])
        self.assertNotIn(self.a.value, value['targets'], 'себе не пишут')
        _, _, _, value = await self.intent('message_targets', activities=[self.a.value, self.b.value])
        self.assertIn(self.b.value, value['rights'][self.a.value]['targets'])
        self.assertEqual(value['rights'][self.b.value], {'targets': [], 'cross': []}, 'без прав — никому')

    async def test_out_of_zone_is_refused(self):
        other_room, _ = self.room(self.kernel)
        with as_module('tester'):
            x = self.kernel.activities.kernel_create_agent_activity_atomic(other_room, AgentActivityParams())
        self.assertEqual((await self.intent('message_reach', **{'from': x.value}))[:2], ('refused', 'out_of_zone'))


class CapsTest(ReachCase):
    async def test_hello_has_caps_and_changes_come_as_notices(self):
        caps = self.hello_of(self.stream)['caps']
        self.assertEqual(caps, {'cancel_waits': True, 'draw_links': False, 'erase_links': False, 'empty_task': True,
                                'create_agent': True, 'send_message': True,
                                'note_one': False, 'note_two': False})
        for _ in range(self.state.SETTINGS.create_agent.empty_max):
            self.agent()
        self.assertTrue(await self.until(lambda: {'empty_task': False} in self.notices('caps')), self.notices('caps'))

    async def test_rights_are_asked_on_events_not_on_ticks(self):
        asked = []
        original = self.server.reach.recognizer
        self.server.reach.recognizer = lambda name, *args: asked.append(name) or original(name, *args)
        try:
            for _ in range(5):
                await self.broadcaster.tick()
            self.assertEqual(asked, [], 'такт прав не спрашивает')
            from modules.gui.handlers import links
            await links.on_grants_changed(self.activity_id)            # «права изменились» у самой GUI
            # create_agent — свой тул GUI (право с порога), поэтому смены значения нет: проверяется, что событие
            # переспрашивает права, а не такт
            self.assertTrue(await self.until(lambda: bool(asked)), 'событие прав переспрашивает распознаватель')
        finally:
            self.server.reach.recognizer = original

    async def test_grants_changed_reaches_windows_of_the_zone(self):
        has_event = any(info.name == 'subscribe_grants_changed_event_async'
                        for info in self.kernel.modules.kernel_get_module_public_functions_atomic('roles'))
        self.assertEqual(self.state.GRANTS_SUBSCRIPTION is not None, has_event,
                         'подписка — только если у модуля ролей есть событие (обязательная процедура)')
        from modules.gui.handlers import links
        await links.on_grants_changed(self.a)                          # событие модуля ролей — как его зовёт издатель
        self.assertTrue(await self.until(lambda: {'activity': self.a.value} in self.notices('grants_changed')),
                        self.notices('grants_changed'))


class MessageAllTest(ReachCase):
    async def test_each_target_gets_its_own_call(self):
        status, reason, _, _ = await self.intent('message_all', targets=[self.a.value, self.b.value, 'act_nope'],
                                                 chunks=[{'kind': 'text', 'text': 'всем привет'}])
        self.assertEqual((status, reason), ('accepted', None))
        request = self.counter
        results = lambda: {r['request']: r for r in self.notices('command_result')}
        self.assertTrue(await self.until(lambda: request in results()))
        value = results()[request]['value']
        self.assertEqual(sorted(value['sent']), sorted([self.a.value, self.b.value]), results()[request])
        self.assertEqual(value['refused'], {'act_nope': 'activity_gone'})
        for agent in (self.a, self.b):                    # письмо почтового тула: первой строкой — «от:» (27.10)
            self.assertTrue(any(text.endswith('\nвсем привет') for text in self.texts(self.kernel, agent)),
                            self.texts(self.kernel, agent))


class SettingsListTest(ReachCase):
    async def test_kernel_and_loaded_modules_with_access(self):
        status, reason, _, value = await self.intent('settings_list')
        self.assertEqual((status, reason), ('done', None))
        names = [item['name'] for item in value['files']]
        self.assertEqual(names[0], 'kernel')
        self.assertIn('gui', names)
        self.assertIn('basic_tools', names)
        self.assertEqual((value['read'], value['write']), (True, True),
                         'права на тулы настроек — из .gui/rights базовых тулов (решение архитектора 27.10)')
        self.assertEqual({item['pending'] for item in value['files']}, {None}, 'без чтения не известно')
        icons = {item['name']: (item['icon_type'], item['icon']) for item in value['files']}
        self.assertEqual(icons['gui_probe'][0], 'image/svg+xml', 'иконка настроек модуля из его .gui')
        self.assertTrue(icons['gui_probe'][1].startswith(b'<svg'))
        self.assertEqual(icons['basic_tools'], (None, None), 'нет иконки — окно рисует обычную шестерёнку')

    async def test_read_and_write_wait_for_verdicts(self):
        self.assertEqual((await self.intent('read_settings', target='gui'))[:2], ('refused', 'unavailable'))


class BrowserBorderTest(ReachCase):
    async def test_refusals_carry_codes(self):
        from modules.gui.lib.markup import MASK, mask
        from modules.gui.server.commands import Refused
        from tests.stand.gui.test_markup_stand import SAMPLE
        from modules.gui.server.settings_window import mask_for_browser, unmask_from_browser
        self.assertNotIn('sk-real-1', mask_for_browser(SAMPLE))
        with self.assertRaises(Refused) as caught:
            mask_for_browser('a = "open\n')
        self.assertEqual(caught.exception.reason, 'bad_settings')
        with self.assertRaises(Refused) as caught:
            unmask_from_browser(mask(SAMPLE) + f'\n[providers.new]\ntoken = "{MASK}"\n', SAMPLE)
        self.assertEqual(caught.exception.reason, 'secret_missing')
