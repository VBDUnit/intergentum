# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui, этап Э7 (ТЗ gui §12, §17): импульсы и ожидания на настоящих базовых тулах — импульс по адресату
из аргументов (и родителю — `send_message`: тулы «написать родителю» сняты, решение архитектора 27.10), ожидание началось и кончилось, `waits` при подключении,
чужая зона молчит, память заново после обхода живых; адресаты по правам, возможности окна, «права изменились»,
«написать всем»."""
import importlib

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
    async def test_message_with_target_pulses_on_delivery(self):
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

    async def test_nested_room_residents_are_candidates(self):
        """Зона — комната окна и вложенные в неё (решение владельца 04.11): жилец вложенной комнаты — адресат `cross`;
        кеш зоны собирается заново при рождении комнаты, агенты вложенных комнат — в счёте зоны."""
        with as_module('tester'):
            nested = self.kernel.activities.kernel_create_agent_room_atomic(self.a, AgentActivityParams())
            inner = self.kernel.activities.kernel_get_activity_atomic(nested).root_id
        self.grant(self.a, 'send_message_interroom', ('target_activity_id', 'text', 'chunks'))
        server = next(iter(self.state.SERVERS.values_snapshot()))
        self.assertTrue(await self.until(lambda: inner in server.zone.ids()), 'событие «комната родилась» дошло')
        _, _, _, value = await self.intent('message_targets', activities=[self.a.value])
        self.assertIn(inner.value, value['rights'][self.a.value]['cross'], value)
        self.assertEqual(server.agents_in_zone(), 3, 'a, b и агент вложенной комнаты')
        candidates = server.zone.candidates()
        self.assertIs(server.zone.candidates(), candidates, 'набор не менялся — тот же кортеж, без новых выделений')

    async def test_out_of_zone_is_refused(self):
        other_room, _ = self.room(self.kernel)
        with as_module('tester'):
            x = self.kernel.activities.kernel_create_agent_activity_atomic(other_room, AgentActivityParams())
        self.assertEqual((await self.intent('message_reach', **{'from': x.value}))[:2], ('refused', 'out_of_zone'))


class CapsTest(ReachCase):
    async def test_hello_has_caps_and_changes_come_as_notices(self):
        caps = self.hello_of(self.stream)['caps']
        texts = importlib.import_module('modules.gui.texts')
        self.assertEqual(caps, {'cancel_waits': True, 'draw_links': False, 'erase_links': False, 'empty_task': True,
                                'create_agent': True, 'send_message': True,
                                'note_one': texts.LINK_NOTE_ONE, 'note_two': texts.LINK_NOTE_TWO})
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
        for agent in (self.a, self.b):                    # письмо почтового тула без строки «от:» (ТЗ контракта вызова §3.2)
            self.assertTrue(any(text == 'всем привет' for text in self.texts(self.kernel, agent)),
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
        titles = {item['name']: item.get('title') for item in value['files']}
        self.assertEqual(titles['gui'], {'ru': 'Интерфейс', 'en': 'Interface'})
        self.assertEqual(titles['gui_probe'], {'ru': 'Пробник', 'en': 'Probe'})
        self.assertIsNone(titles['basic_tools'])


class LinkIntentsTest(ReachCase):
    """Стрелки окна на настоящем модуле графов (арх gui «Связи»): с кем можно, нарисовать, стереть, письма агентам.
    Права окна на тулы связей — из `.gui/rights` модуля графов."""
    WITH_GRAPHS = True

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.c = self.agent()

    def can_write(self, sender, target):
        verdict = self.server.reach.recognizer('recognizer_check_tool_call', sender, 'send_message',
                                               {'target_activity_id': target.value})
        return bool(verdict and verdict['checked'] and verdict['allowed'])

    async def finished(self, name, /, **args):
        status, reason, text, value = await self.intent(name, **args)
        self.assertEqual((status, reason), ('accepted', None), text)
        request = self.counter
        results = lambda: {r['request']: r for r in self.notices('command_result')}
        self.assertTrue(await self.until(lambda: request in results()), self.notices('command_result'))
        return results()[request]

    async def test_rights_come_from_graphs_gui_folder(self):
        """Права окна на тулы связей — из `.gui/rights` модуля графов (без своих выдач стенда)."""
        caps = self.hello_of(self.stream)['caps']
        self.assertEqual((caps['draw_links'], caps['erase_links']), (True, True), caps)
        _, _, _, value = await self.intent('link_targets', mode='one', **{'from': self.a.value})
        self.assertEqual(set(value['links']['activities']), {self.b.value, self.c.value})

    async def test_targets_of_one_two_and_erase(self):
        status, reason, _, value = await self.intent('link_targets', mode='one', **{'from': self.a.value})
        self.assertEqual((status, reason), ('done', None))
        self.assertIn(self.b.value, value['links']['activities'])
        self.assertNotIn(self.a.value, value['links']['activities'], 'стрелку к себе не рисуют')
        _, _, _, value = await self.intent('link_targets', mode='two')
        self.assertTrue({self.a.value, self.b.value} <= set(value['links']['activities']), value)
        _, _, _, value = await self.intent('link_targets', mode='erase')
        self.assertIn('waits', value)
        self.assertEqual((await self.intent('link_targets', mode='nope'))[:2], ('refused', 'bad_command'))

    async def test_forward_arrow_gives_right_and_letters(self):
        self.assertFalse(self.can_write(self.a, self.b))
        result = await self.finished('link_add', **{'from': self.a.value, 'to': self.b.value})
        self.assertEqual(result['status'], 'done', result)
        self.assertEqual(result['value'], {'added': [f'{self.a.value}>{self.b.value}']})
        self.assertTrue(self.can_write(self.a, self.b))
        self.assertFalse(self.can_write(self.b, self.a))
        self.assertTrue(await self.until(lambda: any('send_message' in t for t in self.texts(self.kernel, self.a))),
                        self.texts(self.kernel, self.a))
        self.assertFalse(self.letters_from_gui(self.a, self.b), 'о новой связи агентам пишет модуль графов, не gui')
        again = await self.finished('link_add', **{'from': self.a.value, 'to': self.b.value})
        self.assertEqual(again['value'], {'added': []}, 'уже можно — тул не зовётся')

    def letters_from_gui(self, *agents):
        """Сообщения GUI-активности в лентах агентов (письма о связях gui больше не шлёт — решения владельца 03.11, 04.11)."""
        return [message for agent in agents
                for message in self.kernel.activities.kernel_get_feed_snapshot_non_atomic(agent).messages
                if message.author == self.activity_id]

    async def test_completing_a_dialog_keeps_the_arrow_start_as_initiator(self):
        """X пишет Y уже есть; X↔Y от X — недостающее Y→X идёт с концами стрелки (`backward`), и инициатор разговора у
        модуля графов — X, начало стрелки (письмо графов 04.11)."""
        first = await self.finished('link_add', **{'from': self.a.value, 'to': self.b.value})
        self.assertEqual(first['status'], 'done', first)
        result = await self.finished('link_add', direction='both', **{'from': self.a.value, 'to': self.b.value})
        self.assertEqual(result['value'], {'added': [f'{self.b.value}>{self.a.value}']}, result)
        self.assertTrue(self.can_write(self.b, self.a))
        start = lambda agent: any('Начни разговор ты' in t or 'You start the conversation' in t
                                  for t in self.texts(self.kernel, agent))
        self.assertTrue(await self.until(lambda: start(self.a)), self.texts(self.kernel, self.a))
        self.assertFalse(start(self.b), self.texts(self.kernel, self.b))

    async def test_dialog_with_note_and_removal(self):
        note = 'сверяйте цифры'
        result = await self.finished('link_add', direction='both', note=note,
                                     **{'from': self.a.value, 'to': self.c.value})
        self.assertEqual(result['status'], 'done', result)
        self.assertEqual(sorted(result['value']['added']),
                         sorted([f'{self.a.value}>{self.c.value}', f'{self.c.value}>{self.a.value}']))
        self.assertTrue(self.can_write(self.a, self.c) and self.can_write(self.c, self.a))
        for agent in (self.a, self.c):                   # одно сообщение — проекция графов с текстом человека
            texts = lambda: self.texts(self.kernel, agent)
            self.assertTrue(await self.until(lambda: any(note in t for t in texts())), texts())
            self.assertEqual(sum(note in t for t in texts()), 1, texts())
        removed = await self.finished('link_remove', **{'from': self.a.value, 'to': self.c.value})
        self.assertEqual(removed['status'], 'done', removed)
        self.assertEqual(len(removed['value']['removed']), 2, removed)
        self.assertFalse(self.can_write(self.a, self.c) or self.can_write(self.c, self.a))
        self.assertFalse(self.letters_from_gui(self.a, self.c), 'о связях агентам пишет модуль графов, не gui')
        nothing = await self.finished('link_remove', **{'from': self.a.value, 'to': self.c.value})
        self.assertEqual(nothing['value'], {'removed': []})

    async def test_same_end_is_refused(self):
        self.assertEqual((await self.intent('link_add', **{'from': self.a.value, 'to': self.a.value}))[:2],
                         ('refused', 'bad_pair'))
