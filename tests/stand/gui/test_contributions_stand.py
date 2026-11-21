# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui, этап Э4 (ТЗ gui §11, §17): скан `.gui` всех модулей (свой вклад и пробника, отклонение битого
файла); вкладки, меню, палитры, рассказы и анонсы — намерениями; обязательная процедура вызова (`no_function`,
`failed`, срок ответа меню); зона и рубильник оператора; своя вкладка «Внешний вид» пишет мету `gui.*`;
«Завершить немедленно» — ручкой ядра."""
import asyncio
import importlib
import os

from kernel.entities.activity import AgentActivityParams
from kernel.entities.meta import AREA_SEMILOCAL
from tests._support.settings import current_settings_path, write_settings_async
from tests.stand.gui._support import MODULE, PROBE, as_module
from tests.stand.gui.test_commands_stand import command, reply_of
from tests.stand.gui.test_stream_stand import NOTICE, StreamCase, records


class ContributionsCase(StreamCase):
    #: GUI — корень своей комнаты: её права сильные, пункты меню печатают вызовы по-настоящему.
    GUI_ROOT = True

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.stream = await self.open_stream()
        self.session = records(bytes(self.stream.body), NOTICE)[0].fields[3]['session']
        self.probe = importlib.import_module(f'modules.{PROBE}.main')
        self.agent_id = self.agent()
        self.counter = 0

    async def intent(self, name, /, **args):
        self.counter += 1
        headers = {'X-Token': self.token, 'X-Session': self.session}
        response = await self.request('POST', '/api/command', headers, command(self.counter, name, args))
        _, status, reason, text, value = reply_of(response)
        return status, reason, text, value

    async def done(self, name, /, **args):
        status, reason, text, value = await self.intent(name, **args)
        self.assertEqual((status, reason), ('done', None), text)
        return value


class ScanTest(ContributionsCase):
    async def test_own_and_probe_contributions_found_broken_refused(self):
        found = self.state.CONTRIBUTIONS
        mine = (MODULE, PROBE)                                         # настоящие модули стенда приносят и свои вклады
        self.assertEqual([(tab.module, tab.tab) for tab in found.tabs if tab.module in mine],
                         [(MODULE, 'info'), (MODULE, 'look'), (PROBE, 'probe')])
        self.assertEqual([(group.module, group.group) for group in found.menus if group.module in mine],
                         [(MODULE, 'finish'), (PROBE, 'probe')])
        self.assertEqual(found.texts, {'gui_probe.hello': {'ru': 'Привет', 'en': 'Hello'}})
        invalid = self.notifications(self.kernel, code='gui.gui_file_invalid')
        self.assertEqual(sorted((n.payload['module'], n.payload['file']) for n in invalid),
                         [(PROBE, 'broken.toml'), (PROBE, 'custom_tabs/no_view'), (PROBE, 'subtitles/lines.toml'),
                          (PROBE, 'tool_views/grabby')])
        bad = next(n for n in invalid if n.payload['file'] == 'subtitles/lines.toml')
        self.assertIn('sunset', bad.payload['reason'], 'строка с незнакомым признаком кадра не берётся, остальные — да')

    async def test_lists_asked_before_the_scan_wait_for_it(self):
        """Окно открывается раньше, чем кончился скан `.gui` (он идёт по «все модули загружены»), и сразу спрашивает
        палитры, вкладки и меню. Ответ — по собранному набору, а не пустой: переспрашивать окну не по чему (найдено
        вживую 30.10: кнопок палитр ролей и скиллов не было до перезагрузки страницы)."""
        found = self.state.CONTRIBUTIONS
        self.state.CONTRIBUTIONS = None
        self.state.SCANNED.clear()
        try:
            asks = [asyncio.ensure_future(self.done(name, language='ru'))
                    for name in ('palette_list', 'activity_tabs', 'activity_menu_groups')]
            await asyncio.sleep(0.3)
            self.assertFalse(any(ask.done() for ask in asks), 'список отдан до конца скана — окно получило бы пустой')
            self.state.CONTRIBUTIONS = found
            self.state.SCANNED.set()
            palettes, tabs, groups = await asyncio.wait_for(asyncio.gather(*asks), 10)
            self.assertTrue(palettes['palettes'] and tabs['tabs'] and groups['groups'], 'после скана — полный набор')
        finally:
            self.state.CONTRIBUTIONS = found
            self.state.SCANNED.set()

    async def test_tabs_menus_palettes_about_announcements(self):
        tabs = (await self.done('activity_tabs', language='ru'))['tabs']
        probe = next(tab for tab in tabs if tab['module'] == PROBE)
        # подпись — на всех языках (окно выбирает по своему языку и не переспрашивает при смене)
        self.assertEqual((probe['title']['ru'], probe['for'], probe['order']), ('Пробник', ['agent'], 50))
        self.assertTrue(probe['title']['en'])
        self.assertIn('level = 1', probe['template'])
        groups = (await self.done('activity_menu_groups'))['groups']
        self.assertEqual([item['id'] for item in groups[1]['items'] if item['kind'] == 'item'], ['poke', 'more'])
        palettes = (await self.done('palette_list', language='en'))['palettes']
        self.assertEqual((palettes[0]['title'], palettes[0]['help'], palettes[0]['color'], palettes[0]['icon_type']),
                         ('Probes', 'Drag onto an agent', '#336699', 'image/svg+xml'))
        self.assertTrue(palettes[0]['icon'].startswith(b'<svg'))
        about = (await self.done('about', language='ru'))['modules']
        # строки субтитров — на всех языках и с условием кадра (канон v26.103); битая строка файла выпала
        self.assertIn({'module': PROBE, 'title': 'Пробник', 'summary': 'Проверяет интерфейс.', 'lines': [
            {'ru': 'Пробник тут.', 'en': 'The probe is here.'},
            {'ru': 'Пробник рядом с агентом.', 'en': 'The probe next to an agent.', 'when': [['agent'], ['tool', 'kin']]}]},
                      about)
        self.assertEqual((await self.done('announcements', language='en'))['lines'], ['Check the interface'])


class SettingsTabTest(ContributionsCase):
    async def test_probe_tab_get_and_set_through_the_procedure(self):
        value = await self.done('activity_settings_get', activity=self.agent_id.value, module=PROBE, tab='probe',
                                language='ru')
        self.assertEqual(value['settings'], {'level': {'value': 3, 'source': 'own', 'base': 1}})
        call = self.probe.CALLS[-1]
        self.assertEqual((call[0], call[1], call[2]), ('get', self.agent_id, 'probe'))
        self.assertEqual((call[3]['gui'], call[3]['session'], call[3]['language'], call[3]['user']),
                         (self.activity_id.value, self.session, 'ru', None))
        value = await self.done('activity_settings_set', activity=self.agent_id.value, module=PROBE, tab='probe',
                                changes={'level': 5}, reset=[])
        self.assertEqual(value['result'], {'level': None})

    async def test_read_one_setting_checks_zone_and_template_before_calling_its_owner(self):
        args = dict(activity=self.agent_id.value, module=PROBE, tab='probe', key='level', language='ru')
        result = await self.done('activity_setting_get', **args)
        self.assertEqual(result, {'setting': {'value': 3, 'viewer_data': {'n': 11}}})
        call = self.probe.CALLS[-1]
        self.assertEqual(call[:4], ('get_one', self.agent_id, 'probe', 'level'))
        self.assertEqual(call[4]['session'], self.session)
        other_room, _ = self.room(self.kernel)
        with as_module('tester'):
            stranger = self.kernel.activities.kernel_create_agent_activity_atomic(other_room, AgentActivityParams())
        for edit, reason in (({'key': 'unknown'}, 'no_field'), ({'tab': 'unknown'}, 'no_tab'),
                             ({'activity': stranger.value}, 'out_of_zone')):
            with self.subTest(edit=edit):
                self.assertEqual((await self.intent('activity_setting_get', **(args | edit)))[:2], ('refused', reason))
        self.assertEqual(self.probe.CALLS[-1], call)

    async def test_template_readonly_refuses_both_changes_and_reset(self):
        args = dict(activity=self.activity_id.value, module=MODULE, tab='info')
        result = await self.done('activity_settings_set', changes={'running': 17}, reset=['caller'], **args)
        self.assertTrue(all(result['result'][key] for key in ('running', 'caller')))

    async def test_zone_tab_and_floor_refusals(self):
        other_room, other_root = self.room(self.kernel)
        with as_module('tester'):
            stranger = self.kernel.activities.kernel_create_agent_activity_atomic(other_room, AgentActivityParams())
        args = dict(module=PROBE, tab='probe', changes={'level': 2}, reset=[])
        self.assertEqual((await self.intent('activity_settings_set', activity=stranger.value, **args))[:2],
                         ('refused', 'out_of_zone'))
        self.assertEqual((await self.intent('activity_settings_get', activity='agent_no_such', module=PROBE,
                                            tab='probe'))[:2], ('refused', 'activity_gone'))
        self.assertEqual((await self.intent('activity_settings_get', activity=self.agent_id.value, module=PROBE,
                                            tab='nope'))[:2], ('refused', 'no_tab'))
        self.state.SETTINGS.operator.allow_meta_edit = False
        try:
            self.assertEqual((await self.intent('activity_settings_set', activity=self.agent_id.value, **args))[:2],
                             ('refused', 'floor_off'))
        finally:
            self.state.SETTINGS.operator.allow_meta_edit = True

    async def test_own_look_tab_writes_gui_meta(self):
        args = dict(activity=self.agent_id.value, module=MODULE, tab='look')
        value = await self.done('activity_settings_set', changes={'color': '#123abc', 'detached': True,
                                                                  'link_to_emitter': 'nowhere'}, reset=[], **args)
        self.assertEqual((value['result']['color'], value['result']['detached']), (None, None))
        self.assertIsNotNone(value['result']['link_to_emitter'], 'вариант не из списка — ошибка поля')
        with as_module(MODULE):
            meta = self.kernel.activities.kernel_get_activity_meta_atomic(self.agent_id)
        self.assertEqual(meta.try_get(AREA_SEMILOCAL, 'gui.color'), (True, '#123abc'))
        got = (await self.done('activity_settings_get', **args))['settings']
        self.assertEqual((got['color']['value'], got['detached']['value'], got['link_to_emitter']['value']),
                         ('#123abc', True, 'attached'))
        await self.done('activity_settings_set', changes={}, reset=['color'], **args)
        self.assertEqual(meta.try_get(AREA_SEMILOCAL, 'gui.color'), (False, None))

    async def test_own_info_tab_is_read_only(self):
        got = (await self.done('activity_settings_get', activity=self.activity_id.value, module=MODULE,
                               tab='info'))['settings']
        emitter = self.kernel.activities.kernel_get_activity_info_atomic(self.activity_id).emitter_id
        self.assertEqual((got['tool']['value'], got['caller']['value'], got['tool']['readonly']),
                         ('launch_gui', emitter.value, True))


class MenuTest(ContributionsCase):
    async def menu_states(self, count):
        ok = await self.wait_for(lambda: len([r for r in records(bytes(self.stream.body), NOTICE)
                                              if r.fields[2] == 'menu_state']) >= count)
        self.assertTrue(ok)
        return [r.fields[3] for r in records(bytes(self.stream.body), NOTICE) if r.fields[2] == 'menu_state']

    async def test_states_come_by_readiness_slow_one_times_out(self):
        self.state.SETTINGS.menu.state_timeout_s = 1
        try:
            value = await self.done('activity_menu_state', activity=self.agent_id.value,
                                    modules=[{'module': MODULE, 'items': ['ask_finish', 'finish_now']},
                                             {'module': PROBE, 'items': ['slow']}])
            self.assertEqual(value, {})
            states = await self.menu_states(2)
        finally:
            self.state.SETTINGS.menu.state_timeout_s = 3
            self.probe.SLOW.set()
        own = next(item for item in states if item['module'] == MODULE)
        self.assertEqual((own['items']['finish_now']['visible'], own['items']['ask_finish']['visible']), (True, True))
        slow = next(item for item in states if item['module'] == PROBE)
        self.assertEqual(slow['error'], 'timeout')

    async def test_gui_activity_itself_has_no_items(self):
        await self.done('activity_menu_state', activity=self.activity_id.value,
                        modules=[{'module': MODULE, 'items': ['finish_now']}])
        states = await self.menu_states(1)
        self.assertFalse(states[0]['items']['finish_now']['visible'])

    async def test_own_room_is_in_zone_but_cannot_be_finished(self):
        """Своя комната окна — в зоне (её рамку окно рисует; настройки и пункты модулей — бюджеты), но «Завершить
        немедленно» у неё нет: снесла бы окно, из которого жмут (решение владельца 02.11)."""
        room = self.server.room_id
        await self.done('activity_menu_state', activity=room.value,
                        modules=[{'module': MODULE, 'items': ['finish_now']}, {'module': PROBE, 'items': ['poke']}])
        states = await self.menu_states(2)
        own = next(item for item in states if item['module'] == MODULE)
        self.assertFalse(own['items']['finish_now']['visible'])
        self.assertEqual(await self.done('activity_menu_click', activity=room.value, module=PROBE, item='poke'),
                         {'error': None}, 'пункты модулей своей комнате доступны')
        value = await self.done('activity_menu_click', activity=room.value, module=MODULE, item='finish_now')
        self.assertIsNotNone(value['error'])
        self.assertTrue(self.kernel.activities.kernel_activity_exists_atomic(room))

    async def test_probe_clicks(self):
        self.assertEqual(await self.done('activity_menu_click', activity=self.agent_id.value, module=PROBE,
                                         item='poke'), {'error': None})
        self.assertEqual(await self.done('activity_menu_click', activity=self.agent_id.value, module=PROBE,
                                         item='refuse'), {'error': 'refused by probe'})
        status, reason, text, _ = await self.intent('activity_menu_click', activity=self.agent_id.value, module=PROBE,
                                                    item='broken')
        self.assertEqual((status, reason), ('refused', 'failed'))
        self.assertIn('probe bug', text)
        self.assertEqual(len(self.notifications(self.kernel, code='gui.menu_click_failed')), 2)
        status, reason, text, value = await self.intent('activity_menu_click', activity=self.agent_id.value,
                                                        module=PROBE, item='printed')
        self.assertEqual((status, value), ('done', {'error': None}), 'модуль печатает вызов через action')
        self.assertIn('printed by probe', self.bodies(self.kernel, self.agent_id))

    async def test_clicks_go_to_the_journal_in_module_state(self):
        """Нажатия пунктов меню — в журнале действий, который модуль отдаёт в своём состоянии для кадров: I — весь,
        P — только новое для этого контекста захвата (письмо сессии модулей 02.11)."""
        main = importlib.import_module('modules.gui.main')
        before = (main.get_i_state(None, None, ()) or {}).get('journal', [])
        await self.done('activity_menu_click', activity=self.agent_id.value, module=PROBE, item='poke')
        await self.done('activity_menu_click', activity=self.agent_id.value, module=PROBE, item='refuse')
        first = main.get_i_state(None, None, ())
        rows = first['journal'][len(before):]
        self.assertEqual([(row['kind'], row['module'], row['item'], row['activity'], row['error']) for row in rows],
                         [('activity_menu', PROBE, 'poke', self.agent_id.value, None),
                          ('activity_menu', PROBE, 'refuse', self.agent_id.value, 'refused by probe')])
        self.assertEqual(rows[0]['gui'], self.activity_id.value)
        self.assertIsNone(main.get_p_state(None, None, (), first, ()), 'нового нет — P пуст')
        await self.done('activity_menu_click', activity=self.agent_id.value, module=PROBE, item='printed')
        delta = main.get_p_state(None, None, (), first, ())
        self.assertEqual([row['item'] for row in delta['journal']], ['printed'], 'P — только новое')
        self.assertIsNone(main.get_p_state(None, None, (), first, (delta,)), 'уже отдано этому контексту')
        other = main.get_p_state(None, None, (), None, ())
        self.assertIn('printed', [row['item'] for row in other['journal']], 'другой контекст получает своё')

    async def test_finish_now_deletes_through_the_kernel_handle(self):
        self.assertEqual(await self.done('activity_menu_click', activity=self.agent_id.value, module=MODULE,
                                         item='finish_now'), {'error': None})
        self.assertFalse(self.kernel.activities.kernel_activity_exists_atomic(self.agent_id))

    async def test_finish_now_on_a_room_root_deletes_the_room(self):
        # Корневая и комната — одно целое: обычная дверь удаления корневую не трогает (RootActivityError), «завершить
        # немедленно» сносит комнату своей операцией ядра (владелец, 30.10)
        with as_module('tester'):
            room = self.kernel.activities.kernel_create_agent_room_atomic(self.agent_id, AgentActivityParams())
            root = self.kernel.activities.kernel_get_activity_info_atomic(room).root_activity_id
        self.assertEqual(await self.done('activity_menu_click', activity=root.value, module=MODULE,
                                         item='finish_now'), {'error': None})
        self.assertFalse(self.kernel.activities.kernel_activity_exists_atomic(root))
        self.assertFalse(self.kernel.activities.kernel_activity_exists_atomic(room))
        self.assertTrue(self.kernel.activities.kernel_activity_exists_atomic(self.agent_id), 'эмиттер комнаты живёт')

    async def test_finish_now_respects_floor_and_spares_the_gui(self):
        value = await self.done('activity_menu_click', activity=self.activity_id.value, module=MODULE,
                                item='finish_now')
        self.assertIsNotNone(value['error'])
        self.assertTrue(self.kernel.activities.kernel_activity_exists_atomic(self.activity_id))
        self.state.SETTINGS.operator.allow_meta_edit = False
        try:
            value = await self.done('activity_menu_click', activity=self.agent_id.value, module=MODULE,
                                    item='finish_now')
        finally:
            self.state.SETTINGS.operator.allow_meta_edit = True
        self.assertIsNotNone(value['error'])
        self.assertTrue(self.kernel.activities.kernel_activity_exists_atomic(self.agent_id))


class PaletteTest(ContributionsCase):
    async def test_items_and_targets_only_in_zone(self):
        items = (await self.done('palette_items', module=PROBE, palette='probe'))['items']
        self.assertEqual(items[0]['id'], 'one')
        other_room, _ = self.room(self.kernel)
        with as_module('tester'):
            stranger = self.kernel.activities.kernel_create_agent_activity_atomic(other_room, AgentActivityParams())
        allow = (await self.done('palette_targets', module=PROBE, palette='probe', item='one',
                                 candidates=[self.agent_id.value, stranger.value]))['allow']
        self.assertEqual(allow, [self.agent_id.value], 'вне зоны — не кандидат; чужие id из ответа — мимо')
        self.assertEqual((await self.intent('palette_items', module=PROBE, palette='nope'))[:2],
                         ('refused', 'no_palette'))


class PaletteEventTest(ContributionsCase):
    async def test_items_changed_reaches_windows_and_unload_unsubscribes(self):
        self.assertEqual(len(self.probe.LISTENERS), 1, 'gui подписался у модуля с палитрой')
        self.probe.fire('probe')
        await self.broadcaster.tick()
        ok = await self.wait_for(lambda: any(r.fields[2] == 'palette_items_changed' and r.fields[1] is not None
                                             for r in records(bytes(self.stream.body), NOTICE)))
        self.assertTrue(ok, 'общее уведомление — через кольцо, всем окнам')
        notice = next(r for r in records(bytes(self.stream.body), NOTICE) if r.fields[2] == 'palette_items_changed')
        self.assertEqual(notice.fields[3], {'module': PROBE, 'palette': 'probe'})
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.probe.LISTENERS, [], 'выгрузка gui отписалась синхронно')


class LiveSettingsTest(ContributionsCase):
    async def change(self, changes):
        await write_settings_async(self.kernel, MODULE, changes)

    async def test_link_distance_applies_to_open_and_new_windows(self):
        path = ('canvas', 'link_len_mul')
        initial = records(bytes(self.stream.body), NOTICE)[0].fields[3]['look']
        self.assertEqual(initial['link_len_mul'], 1.2)
        for saved, expected in ((1.25, 1.25), (None, 1.2)):
            with self.subTest(saved=saved):
                await self.change({path: saved})
                self.assertTrue(await self.wait_for(
                    lambda: self.state.SETTINGS.canvas.link_len_mul == expected, 10))
                await self.broadcaster.tick()
                self.assertTrue(await self.wait_for(lambda: any(
                    r.fields[2] == 'look' and r.fields[3]['link_len_mul'] == expected
                    for r in records(bytes(self.stream.body), NOTICE))))
                fresh = await self.open_stream()
                self.assertEqual(records(bytes(fresh.body), NOTICE)[0].fields[3]['look']['link_len_mul'], expected)

    async def test_node_size_and_tool_defaults_apply_on_the_fly(self):
        try:
            await self.change({('nodes', 'agent_w'): 400, ('server', 'port'): 9090})
            ok = await self.wait_for(lambda: self.state.SETTINGS.nodes.agent_w == 400, 10)
            self.assertTrue(ok, 'настройки приняты на ходу')
            with as_module(MODULE):
                info = self.kernel.tools.kernel_get_tool_info_atomic('launch_gui')
            self.assertEqual({a.name: a.default for a in info.arguments}['port'], '9090')
            await self.broadcaster.tick()
            ok = await self.wait_for(lambda: any(r.fields[2] == 'look' for r in records(bytes(self.stream.body), NOTICE)))
            self.assertTrue(ok, 'размер нод — уведомлением look')
        finally:
            await self.change({('nodes', 'agent_w'): None, ('server', 'port'): None})
            await self.wait_for(lambda: self.state.SETTINGS.nodes.agent_w == 336, 10)

    async def test_out_of_range_is_rejected(self):
        """Дверь записи не пропустит значение вне разметки; вне диапазона оно приходит правкой файла руками — тогда
        его отвергает проверка модуля."""
        path = current_settings_path(self.settings_dir, MODULE)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            with open(path, 'w', encoding='utf-8') as file:
                file.write('[stream]\nfps = 50\n')
            ok = await self.wait_for(lambda: self.notifications(self.kernel, code='gui.settings_rejected'), 10)
            self.assertTrue(ok)
            self.assertEqual(self.state.SETTINGS.stream.fps, 10)
        finally:
            os.remove(path)
